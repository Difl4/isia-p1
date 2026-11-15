"""Lockstep execution: SPADE agents and the simulator share one simulated clock.

Each simulated second has three phases:

1. **Deliver.** The simulated network puts the messages due by now in the
   mailboxes of their recipients.
2. **Decide.** Every stepped behaviour that is due, or has mail, runs ``step``
   once, in the order the behaviours were registered.
3. **Advance.** Messages sent during the second get their delivery time, or are
   lost, and the world advances one second.

A message sent in second ``t`` arrives at the earliest in ``t + 1``, so no agent
can react within a second to what another did in it, and the order of the steps
does not change any decision. The fixed order only makes the event log the same
from run to run. With the same seed, a run is exactly reproducible.

The clock belongs to the environment, like the world. It makes no decisions and
passes no information between agents, so it is not a central dispatcher: agents
still decide on their own and talk only to the agents they address.

Agents subclass :class:`SimAgent` and give it only :class:`SteppedBehaviour`
behaviours. A plain SPADE behaviour would run and send outside the clock, so
``SimAgent`` refuses it.
"""

import asyncio
import itertools
import random

from spade.agent import Agent
from spade.behaviour import CyclicBehaviour
from spade.message import Message
from spade.template import Template

from traffic.mas.netsim import EventSink, NetworkConfig, SimulatedNetwork
from traffic.mas.runtime import XMPP_CLIENT_PORT
from traffic.sim.world import World

STEP_TIMEOUT_S = 30.0


class Simulation:
    """The shared clock, and the network between the agents.

    Attributes:
        world: The simulated city.
        seed: Seed of the run. Every source of randomness derives from it.
        network: Carries the messages between agents.
    """

    def __init__(
        self,
        world: World,
        seed: int,
        network: NetworkConfig | None = None,
        sink: EventSink | None = None,
        step_timeout_s: float = STEP_TIMEOUT_S,
    ) -> None:
        """Create the clock for a world.

        Args:
            world: The simulated city.
            seed: Seed of the run.
            network: Latency, jitter and loss of the messages.
            sink: Receives the network events, if given.
            step_timeout_s: Real seconds the behaviours have to finish a
                simulated second before the run fails.
        """
        self.world = world
        self.seed = seed
        self.network = SimulatedNetwork(
            network or NetworkConfig(), self.rng_for("network"), sink
        )
        self._sink = sink
        self._step_timeout_s = step_timeout_s
        self._behaviours: list[SteppedBehaviour] = []
        self._registered: dict[str, int] = {}
        self._pending: set[SteppedBehaviour] = set()
        self._all_finished = asyncio.Event()
        self._failures: list[BaseException] = []

    @property
    def now(self) -> int:
        """Current simulated second."""
        return self.world.time

    def log(self, kind: str, **fields) -> None:
        """Record a decision of an agent in the event log, for the metrics.

        Logging is observation, not communication: no agent reads the log.

        Args:
            kind: Type of the event, such as ``incident_confirmed``.
            **fields: What the event records.
        """
        if self._sink is not None:
            self._sink({"t": self.world.time, "type": kind, **fields})

    def rng_for(self, name: str) -> random.Random:
        """Return a random generator of its own for one part of the system.

        Each agent should draw from its own generator, so that adding an agent,
        or changing how often another one draws, leaves its numbers unchanged.

        Args:
            name: Unique name, such as the agent's JID.

        Returns:
            A generator seeded from the run's seed and the name.
        """
        return random.Random(f"{self.seed}:{name}")

    def register(self, behaviour: "SteppedBehaviour") -> None:
        """Have the clock run a behaviour. ``SimAgent`` calls this.

        Args:
            behaviour: A behaviour already added to its agent.
        """
        jid = str(behaviour.agent.jid)
        index = self._registered.get(jid, 0)
        self._registered[jid] = index + 1
        behaviour.bind(self, (jid, index))
        self._behaviours.append(behaviour)

    def unregister(self, behaviour: "SteppedBehaviour") -> None:
        """Stop running a behaviour, for example because it ended."""
        if behaviour in self._behaviours:
            self._behaviours.remove(behaviour)
        self.finish_turn(behaviour)

    def disable(self, agent: Agent) -> None:
        """Take an agent out of the simulation, as if it had failed.

        Its behaviours no longer run and messages sent to it are lost. Call this
        between seconds, then stop the agent.

        Args:
            agent: The agent that fails.
        """
        self.network.detach(str(agent.jid))
        for behaviour in [b for b in self._behaviours if b.agent is agent]:
            self.unregister(behaviour)

    def finish_turn(self, behaviour: "SteppedBehaviour") -> None:
        """Record that a behaviour has finished its step for this second."""
        self._pending.discard(behaviour)
        if not self._pending:
            self._all_finished.set()

    def record_failure(self, error: BaseException) -> None:
        """Keep an exception raised by a behaviour, to stop the run with it."""
        self._failures.append(error)

    async def step(self) -> None:
        """Run one simulated second: deliver, decide, advance.

        Raises:
            TimeoutError: If a behaviour does not finish its step in time.
            Exception: Whatever a behaviour raised during its step.
        """
        now = self.world.time
        self.network.deliver(now)
        due = [
            behaviour
            for behaviour in self._behaviours
            if behaviour.wake_at <= now or behaviour.mailbox_size() > 0
        ]
        for behaviour in due:
            self._pending = {behaviour}
            self._all_finished.clear()
            behaviour.start_turn()
            try:
                await asyncio.wait_for(
                    self._all_finished.wait(), self._step_timeout_s
                )
            except asyncio.TimeoutError:
                raise TimeoutError(
                    f"Second {now}: {behaviour} of {behaviour.agent.jid} still "
                    f"running after {self._step_timeout_s} s"
                ) from None
            if self._failures:
                raise self._failures[0]
        self.network.flush(now)
        self.world.step()

    async def run(self, until_s: int) -> None:
        """Advance until a given simulated second.

        Args:
            until_s: Second at which to stop.
        """
        while self.world.time < until_s:
            await self.step()


class SteppedBehaviour(CyclicBehaviour):
    """A behaviour that acts at most once per simulated second.

    Subclasses implement :meth:`step`. By default the clock runs it every second.
    A behaviour with nothing to do for a while calls :meth:`sleep_until`, and
    the clock wakes it earlier only if a message arrives.

    Inside ``step``, ``receive()`` without a timeout returns the next message
    delivered so far, or None, and ``send`` hands a message to the simulated
    network.

    Attributes:
        wake_at: Second at which the clock will next run the behaviour.
    """

    def __init__(self) -> None:
        """Create the behaviour. It runs only once its agent registers it."""
        super().__init__()
        self.wake_at = 0
        self._sim: Simulation | None = None
        self._order: tuple[str, int] | None = None
        self._sent = itertools.count()
        self._turn = asyncio.Event()

    @property
    def sim(self) -> Simulation:
        """The simulation the behaviour runs in."""
        if self._sim is None:
            raise RuntimeError(f"{self} is not registered with a simulation")
        return self._sim

    def bind(self, sim: Simulation, order: tuple[str, int]) -> None:
        """Attach to a simulation. ``Simulation.register`` calls this.

        Args:
            sim: The simulation.
            order: Agent JID and position of the behaviour in it, which fixes the
                order of its messages among those sent in the same second.
        """
        self._sim = sim
        self._order = order

    def start_turn(self) -> None:
        """Let the behaviour run its step for the current second."""
        self._turn.set()

    def sleep_until(self, second: int) -> None:
        """Skip the seconds before ``second``, unless a message arrives."""
        self.wake_at = second

    async def step(self, now: int) -> None:
        """Act for one simulated second.

        Args:
            now: Current simulated second.
        """
        raise NotImplementedError

    def kill(self, exit_code: object | None = None) -> None:
        """Stop the behaviour, waking it if it is waiting for the clock.

        Args:
            exit_code: Exit code of the behaviour, if any.
        """
        super().kill(exit_code)
        self._turn.set()

    async def run(self) -> None:
        """Wait for the clock, then run one step."""
        await self._turn.wait()
        self._turn.clear()
        if self.is_killed():
            return
        sim = self.sim
        now = sim.now
        self.wake_at = now + 1
        try:
            await self.step(now)
        except Exception as error:
            sim.record_failure(error)
            raise
        finally:
            sim.finish_turn(self)

    async def send(self, msg: Message) -> None:
        """Hand a message to the simulated network.

        Args:
            msg: The message. Its sender is set to this agent if empty.
        """
        if msg.empty_sender():
            msg.sender = str(self.agent.jid)
        self.sim.network.post(msg, (*self._order, next(self._sent)))

    async def on_end(self) -> None:
        """Stop the clock from waiting for this behaviour."""
        if self._sim is not None:
            self._sim.unregister(self)


class SimAgent(Agent):
    """A SPADE agent that lives in a lockstep simulation.

    Attributes:
        sim: The simulation the agent lives in.
    """

    def __init__(self, jid: str, password: str, sim: Simulation) -> None:
        """Create the agent and make it reachable on the simulated network.

        Args:
            jid: The agent's JID.
            password: Password for the XMPP server.
            sim: The simulation the agent lives in.
        """
        super().__init__(jid, password, port=XMPP_CLIENT_PORT)
        self.sim = sim
        sim.network.attach(self)

    def add_behaviour(
        self, behaviour: SteppedBehaviour, template: Template | None = None
    ) -> None:
        """Add a stepped behaviour and register it with the clock.

        Args:
            behaviour: The behaviour.
            template: Selects the messages the behaviour receives, if given.

        Raises:
            TypeError: If the behaviour is not a ``SteppedBehaviour``.
        """
        if not isinstance(behaviour, SteppedBehaviour):
            raise TypeError(
                f"{type(behaviour).__name__} is not a SteppedBehaviour, so it would "
                "run outside the simulated clock"
            )
        super().add_behaviour(behaviour, template)
        self.sim.register(behaviour)
