"""Intersection controller agent (role CONTROLO_SINAIS) running max-pressure.

The controller learns the queues on the links entering its intersection from the
sensors of those links, through FIPA-Subscribe, and the queues on the links
leaving it from its neighbours, through the periodic ``NeighbourState``, which
also tells it that each neighbour is alive. With that it applies the max-pressure
rule of ``traffic.max_pressure`` every second.

It never sees the world: it reads and changes only its own signal (rule R4) and
knows its sensors and neighbours from the configuration, not from a directory
(rule R1).

When a reading of some entering link is missing or too old, the rule has nothing
to weigh for that approach, so the controller follows a fixed plan (mode
``fallback``) until fresh readings arrive again. A neighbour that goes silent is
simply left out of the pressure. A subscription with no answer, or whose
readings stop, is sent again in the same conversation and with the same
``msg_id``, a limited number of times. The sensor recognises the repetition, so
it never starts a second stream of readings.
"""

from collections.abc import Mapping
from dataclasses import dataclass, field

from traffic.agents.base import ConversationIds, Outgoing
from traffic.baseline import FixedPlan
from traffic.lockstep import SimAgent, Simulation, SteppedBehaviour
from traffic.max_pressure import MaxPressureConfig, choose_phase, phase_pressure
from traffic.messages import (
    NeighbourState,
    NotUnderstood,
    Payload,
    ReadingSubscription,
    SensorReading,
    SubscriptionAgreed,
    SubscriptionCancel,
    SubscriptionCancelled,
    SubscriptionFailed,
    SubscriptionRefused,
    decode,
    not_understood,
)
from traffic.network import Axis, RoadNetwork
from traffic.views import SignalControl
from traffic.world import SignalView

ADAPTIVE = "adaptive"
FALLBACK = "fallback"
STALE_AFTER_PERIODS = 3


@dataclass(frozen=True)
class ControllerConfig:
    """How the controller gathers its information and decides.

    Attributes:
        rule: Parameters of the max-pressure rule.
        reading_period_s: Period it asks of its sensors.
        state_period_s: Seconds between two ``NeighbourState`` to each neighbour.
        reply_timeout_s: Seconds it waits for a sensor to answer a subscription
            before trying again.
        max_retries: Times it repeats a subscription that gets no answer, or
            whose readings stop, before giving up on that sensor.
    """

    rule: MaxPressureConfig = field(default_factory=MaxPressureConfig)
    reading_period_s: int = 1
    state_period_s: int = 1
    reply_timeout_s: int = 3
    max_retries: int = 3

    def __post_init__(self) -> None:
        """Reject periods and limits that make no sense."""
        if min(self.reading_period_s, self.state_period_s, self.reply_timeout_s) < 1:
            raise ValueError("Periods and timeouts must be at least one second")
        if self.max_retries < 0:
            raise ValueError("The number of retries cannot be negative")


@dataclass
class _Subscription:
    link: str
    sensor: str
    thread: str
    msg_id: str
    status: str
    reply_by: int
    last_heard: int
    retries: int = 0


class ControllerLogic:
    """Protocol logic and decisions of one controller, without SPADE.

    Attributes:
        node: The intersection.
        mode: ``adaptive`` while max-pressure has what it needs, ``fallback``
            while the controller follows the fixed plan.
    """

    def __init__(
        self,
        jid: str,
        network: RoadNetwork,
        node: str,
        sensors: Mapping[str, str],
        neighbours: Mapping[str, str],
        fallback: FixedPlan,
        config: ControllerConfig | None = None,
    ) -> None:
        """Set up a controller that has not yet heard from anyone.

        Args:
            jid: The agent's JID.
            network: Topology of the roads, which every agent may know.
            node: The intersection it controls.
            sensors: JID of the sensor of each link entering ``node``.
            neighbours: JID of the controller of each adjacent intersection.
            fallback: Plan to follow while max-pressure lacks information.
            config: How it gathers information and decides.

        Raises:
            ValueError: If some entering link has no sensor.
        """
        entering = {link.id for link in network.in_links[node]}
        if set(sensors) != entering:
            raise ValueError(f"{node} needs exactly one sensor per entering link")
        self.node = node
        self.mode = FALLBACK
        self.config = config or ControllerConfig()
        self._network = network
        self._sensors = dict(sensors)
        self._neighbours = dict(neighbours)
        self._nodes_by_jid = {jid_: node_ for node_, jid_ in neighbours.items()}
        self._fallback = fallback
        self._ids = ConversationIds(jid)
        self._subscriptions: dict[str, _Subscription] = {}
        self._readings: dict[str, SensorReading] = {}
        self._neighbour_states: dict[str, NeighbourState] = {}
        self._next_state_at = 0

    def subscription_status(self, link: str) -> str | None:
        """Return the state of the subscription for a link, for tests and logs."""
        subscription = self._subscriptions.get(link)
        return subscription.status if subscription else None

    def start(self, now: int) -> list[Outgoing]:
        """Subscribe to the sensor of every entering link.

        Args:
            now: Current simulated second.

        Returns:
            The subscriptions to send.
        """
        messages = []
        for link, sensor in self._sensors.items():
            thread = self._ids.new("sub")
            subscription = _Subscription(
                link=link,
                sensor=sensor,
                thread=thread,
                msg_id=thread,
                status="pending",
                reply_by=0,
                last_heard=now,
            )
            self._subscriptions[link] = subscription
            messages.append(self._request(subscription, now))
        return messages

    def _request(self, subscription: _Subscription, now: int) -> Outgoing:
        subscription.status = "pending"
        subscription.reply_by = now + self.config.reply_timeout_s
        request = ReadingSubscription(
            sim_time=now,
            msg_id=subscription.msg_id,
            links=(subscription.link,),
            period_s=self.config.reading_period_s,
            reply_by=subscription.reply_by,
        )
        return Outgoing(subscription.sensor, request, subscription.thread)

    def _subscription_for(self, thread: str | None) -> _Subscription | None:
        for subscription in self._subscriptions.values():
            if subscription.thread == thread:
                return subscription
        return None

    def handle(
        self, payload: Payload, sender: str, thread: str | None, now: int
    ) -> list[Outgoing]:
        """React to one message.

        Args:
            payload: The decoded message.
            sender: JID of the sender.
            thread: Conversation of the message.
            now: Current simulated second.

        Returns:
            The replies, if any.

        Raises:
            ValueError: If the message is not one the controller understands.
        """
        if isinstance(payload, NeighbourState):
            node = self._nodes_by_jid.get(sender)
            previous = self._neighbour_states.get(node)
            if node == payload.node and (
                previous is None or payload.sim_time > previous.sim_time
            ):
                self._neighbour_states[node] = payload
            return []
        if isinstance(payload, SubscriptionCancelled):
            return []
        if isinstance(
            payload,
            (SensorReading, SubscriptionAgreed, SubscriptionRefused,
             SubscriptionFailed, NotUnderstood),
        ):
            subscription = self._subscription_for(thread)
            if subscription is not None and sender == subscription.sensor:
                self._on_subscription_message(subscription, payload, now)
            return []
        raise ValueError(f"A controller does not handle {type(payload).__name__}")

    def _on_subscription_message(
        self, subscription: _Subscription, payload: Payload, now: int
    ) -> None:
        if isinstance(payload, (SubscriptionRefused, SubscriptionFailed, NotUnderstood)):
            subscription.status = "refused"
            return
        if subscription.status not in ("pending", "active"):
            return
        # A reading also confirms the subscription, in case the agree was lost.
        subscription.status = "active"
        subscription.last_heard = now
        if isinstance(payload, SensorReading):
            subscription.retries = 0
            previous = self._readings.get(subscription.link)
            if payload.link == subscription.link and (
                previous is None or payload.sim_time > previous.sim_time
            ):
                self._readings[subscription.link] = payload

    def maintain(self, now: int) -> list[Outgoing]:
        """Repeat the subscriptions that went unanswered or fell silent.

        After ``max_retries`` repetitions the controller gives up on the sensor
        and cancels the subscription, in case the sensor agreed in a reply that
        was lost.

        Args:
            now: Current simulated second.

        Returns:
            The repeated subscriptions and the cancellations to send.
        """
        silent_after_s = STALE_AFTER_PERIODS * self.config.reading_period_s
        messages = []
        for subscription in self._subscriptions.values():
            unanswered = subscription.status == "pending" and now > subscription.reply_by
            silent = (
                subscription.status == "active"
                and now - subscription.last_heard > silent_after_s
            )
            if not (unanswered or silent):
                continue
            if subscription.retries >= self.config.max_retries:
                subscription.status = "gave_up"
                cancel = SubscriptionCancel(sim_time=now)
                messages.append(Outgoing(subscription.sensor, cancel, subscription.thread))
            else:
                subscription.retries += 1
                messages.append(self._request(subscription, now))
        return messages

    def _fresh_readings(self, now: int) -> dict[str, int]:
        return {
            link: reading.queue
            for link, reading in self._readings.items()
            if not reading.is_expired(now)
        }

    def state_messages(self, signal: SignalView, now: int) -> list[Outgoing]:
        """Tell the neighbours the queues entering this intersection, when due.

        Args:
            signal: Current state of the signal.
            now: Current simulated second.

        Returns:
            One ``NeighbourState`` per neighbour, or nothing if not yet due.
        """
        if now < self._next_state_at:
            return []
        self._next_state_at = now + self.config.state_period_s
        state = NeighbourState(
            sim_time=now,
            ttl_s=STALE_AFTER_PERIODS * self.config.state_period_s,
            node=self.node,
            phase=signal.phase,
            mode=self.mode,
            queues=self._fresh_readings(now),
        )
        return [Outgoing(jid, state) for jid in self._neighbours.values()]

    def _downstream_queue(self, link_id: str, now: int) -> float | None:
        target = self._network.links[link_id].target
        state = self._neighbour_states.get(target)
        if state is None or state.is_expired(now):
            return None
        return state.queues.get(link_id)

    def decide(self, signal: SignalView, now: int) -> Axis | None:
        """Choose whether the signal should switch, and update the mode.

        Args:
            signal: Current state of the signal.
            now: Current simulated second.

        Returns:
            The phase to switch to, or None to keep the current one.
        """
        entering = self._fresh_readings(now)
        if len(entering) < len(self._sensors):
            self.mode = FALLBACK
            return self._fallback.next_phase(signal, now)
        self.mode = ADAPTIVE

        def queue(link_id: str) -> float | None:
            if link_id in entering:
                return entering[link_id]
            return self._downstream_queue(link_id, now)

        phases: tuple[Axis, Axis] = ("NS", "EW")
        pressure = {
            phase: phase_pressure(self._network, self.node, phase, queue)
            for phase in phases
        }
        waiting = {
            phase: any(
                entering[link.id] > 0
                for link in self._network.in_links[self.node]
                if link.axis == phase
            )
            for phase in phases
        }
        return choose_phase(self.config.rule, signal, now, pressure, waiting)


class MaxPressureController(SimAgent):
    """Agent that runs ``ControllerLogic`` for one intersection.

    Attributes:
        signal: Access to the signal of the agent's intersection.
        logic: Protocol logic and decisions.
    """

    def __init__(
        self,
        jid: str,
        password: str,
        sim: Simulation,
        node: str,
        sensors: Mapping[str, str],
        neighbours: Mapping[str, str],
        fallback: FixedPlan,
        config: ControllerConfig | None = None,
    ) -> None:
        """Create the controller of one intersection.

        Args:
            jid: The agent's JID.
            password: Password for the XMPP server.
            sim: The simulation the agent lives in.
            node: The intersection it controls.
            sensors: JID of the sensor of each link entering ``node``.
            neighbours: JID of the controller of each adjacent intersection.
            fallback: Plan to follow while max-pressure lacks information.
            config: How it gathers information and decides.
        """
        super().__init__(jid, password, sim)
        self.signal = SignalControl(sim.world, node)
        self.logic = ControllerLogic(
            jid, sim.world.network, node, sensors, neighbours, fallback, config
        )

    class Control(SteppedBehaviour):
        """Gathers the information and sets the signal, every second."""

        def __init__(self) -> None:
            """Create the behaviour; it subscribes on its first step."""
            super().__init__()
            self._started = False

        async def step(self, now: int) -> None:
            """Handle the mail, decide, and send what is due.

            Args:
                now: Current simulated second.
            """
            logic = self.agent.logic
            outgoing = []
            if not self._started:
                self._started = True
                outgoing += logic.start(now)
            while (message := await self.receive()) is not None:
                try:
                    payload = decode(message)
                    outgoing += logic.handle(
                        payload, str(message.sender), message.thread, now
                    )
                except ValueError as error:
                    await self.send(not_understood(message, str(error), now))
            outgoing += logic.maintain(now)
            phase = logic.decide(self.agent.signal.state, now)
            if phase is not None:
                self.agent.signal.request(phase)
            outgoing += logic.state_messages(self.agent.signal.state, now)
            for item in outgoing:
                await self.send(item.encode())

    async def setup(self) -> None:
        """Register the behaviour that controls the signal."""
        self.add_behaviour(self.Control())
