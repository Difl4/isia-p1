"""Connected vehicle agent (role VIAGEM_LIGADA), and the fleet that runs them.

A connected vehicle reports what its driver sees: queued behind an obstacle on
its link for ``observe_s`` seconds, it sends one ``IncidentReport`` to the
controller at the end of that link, which verifies incidents there. It reports
each link once. It sees nothing of other links, and a plain queue is not an
obstacle, so a vehicle never reports the congestion an incident causes upstream.

Each connected trip gets its own agent, for as long as the trip lasts: the app
switches on when the vehicle departs and off when it arrives. ``ConnectedFleet``
starts and stops them; it is part of the environment, not of the system.
"""

import random
from collections.abc import Callable

from traffic.agents.base import Outgoing
from traffic.lockstep import SimAgent, Simulation, SteppedBehaviour
from traffic.messages import IncidentReport, decode, not_understood
from traffic.views import ConnectedVehicles, VehicleView

SIGHTING_CONFIDENCE = 0.9
REPORT_TTL_S = 120

VerifierFor = Callable[[str], str]


class VehicleLogic:
    """What a connected vehicle reports, without SPADE.

    Attributes:
        view: What the vehicle knows of its situation.
    """

    def __init__(self, view: VehicleView, verifier_for: VerifierFor, observe_s: int) -> None:
        """Create the logic of one vehicle.

        Args:
            view: What the vehicle knows of its situation.
            verifier_for: JID of the agent that verifies incidents on a link.
            observe_s: Seconds behind an obstacle before reporting it.
        """
        self.view = view
        self._verifier_for = verifier_for
        self._observe_s = observe_s
        self._seen: tuple[str, int] | None = None
        self._reported: set[str] = set()

    def observe(self, now: int) -> list[Outgoing]:
        """Look ahead, and report an obstacle seen for long enough.

        Args:
            now: Current simulated second.

        Returns:
            The report to send, if any.
        """
        link = self.view.link
        if link is None or not self.view.obstacle_ahead or link in self._reported:
            self._seen = None
            return []
        if self._seen is None or self._seen[0] != link:
            self._seen = (link, now)
        if now - self._seen[1] < self._observe_s:
            return []
        self._reported.add(link)
        report = IncidentReport(
            sim_time=now,
            ttl_s=REPORT_TTL_S,
            link=link,
            kind="blockage",
            confidence=SIGHTING_CONFIDENCE,
        )
        return [Outgoing(self._verifier_for(link), report)]


class ConnectedVehicle(SimAgent):
    """Agent that runs ``VehicleLogic`` during one trip.

    Attributes:
        logic: What the vehicle reports.
    """

    def __init__(self, jid: str, password: str, sim: Simulation, logic: VehicleLogic) -> None:
        """Create the app of one connected vehicle.

        Args:
            jid: The agent's JID.
            password: Password for the XMPP server.
            sim: The simulation the agent lives in.
            logic: What the vehicle reports.
        """
        super().__init__(jid, password, sim)
        self.logic = logic

    class Drive(SteppedBehaviour):
        """Looks ahead every second."""

        async def step(self, now: int) -> None:
            """Answer stray mail, then report what is ahead.

            Args:
                now: Current simulated second.
            """
            while (message := await self.receive()) is not None:
                try:
                    decode(message)
                except ValueError as error:
                    await self.send(not_understood(message, str(error), now))
            for item in self.agent.logic.observe(now):
                await self.send(item.encode())

    async def setup(self) -> None:
        """Register the behaviour that looks ahead."""
        self.add_behaviour(self.Drive())


class ConnectedFleet:
    """Switches the app of each connected vehicle on and off with its trip.

    Which trips are connected is drawn once per run, from the run's seed.
    """

    def __init__(
        self,
        sim: Simulation,
        config: ConnectedVehicles,
        jid_for: Callable[[int], str],
        password: str,
        verifier_for: VerifierFor,
    ) -> None:
        """Choose the connected trips of the run.

        Args:
            sim: The simulation.
            config: Share of connected vehicles and how they report.
            jid_for: JID of the agent of a vehicle.
            password: Password for the XMPP server.
            verifier_for: JID of the agent that verifies incidents on a link.
        """
        rng: random.Random = sim.rng_for("connected-fleet")
        self._pending = [
            trip for trip in sim.world.trips if rng.random() < config.share
        ]
        self.connected = len(self._pending)
        self._sim = sim
        self._config = config
        self._jid_for = jid_for
        self._password = password
        self._verifier_for = verifier_for
        self._active: list[ConnectedVehicle] = []

    async def update(self) -> None:
        """Start the apps of trips departing now and stop those that arrived.

        Call it at the start of every simulated second.
        """
        now = self._sim.now
        for agent in [a for a in self._active if a.logic.view.finished]:
            self._active.remove(agent)
            self._sim.disable(agent)
            await agent.stop()
        while self._pending and self._pending[0].depart_s <= now:
            trip = self._pending.pop(0)
            view = VehicleView(self._sim.world, trip.vehicle_id)
            logic = VehicleLogic(view, self._verifier_for, self._config.observe_s)
            agent = ConnectedVehicle(
                self._jid_for(trip.vehicle_id), self._password, self._sim, logic
            )
            await agent.start()
            self._active.append(agent)

    async def stop(self) -> None:
        """Stop every app still running."""
        for agent in self._active:
            await agent.stop()
        self._active.clear()
