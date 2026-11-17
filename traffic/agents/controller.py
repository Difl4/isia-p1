"""Intersection controller agent (role CONTROLO_SINAIS) running max-pressure.

The controller learns the queues on the links entering its intersection from the
sensors of those links, through FIPA-Subscribe, and the queues on the links
leaving it from its neighbours, through the periodic ``NeighbourState``, which
also tells it that each neighbour is alive. With that it applies the max-pressure
rule of ``traffic.policies.max_pressure`` every second.

It never sees the world: it reads and changes only its own signal (rule R4) and
knows its sensors and neighbours from the configuration, not from a directory
(rule R1).

Readings from a sensor that declares a confidence below 1 are noisy, so the
controller weighs the mean of the last few fresh readings of each link instead
of the latest alone. It also passes those means on to its neighbours. Whether
an approach has anyone waiting still comes from the latest reading.

When a reading of some entering link is missing or too old, the rule has nothing
to weigh for that approach, so the controller follows a fixed plan (mode
``fallback``) until fresh readings arrive again. A neighbour that goes silent is
simply left out of the pressure. A subscription with no answer, or whose
readings stop, is sent again in the same conversation and with the same
``msg_id``, a limited number of times. The sensor recognises the repetition, so
it never starts a second stream of readings.

A controller given response units also takes the roles VERIFICAÇÃO_INCIDENTES and
GESTÃO_CONTRATOS for the links entering its intersection. It pools the incident
reports of sensors, connected vehicles and phone calls
(``traffic.agents.verification``). It tells the verifier when a stall is explained
by a blocked or full exit, so that a single persistent sensor does not confirm
an incident that is only congestion spilling back. Once an incident is
confirmed:

* stops counting the blocked link in the pressure, since its vehicles cannot
  leave whatever the signal does;
* tells its neighbours, which treat the link into the blockage as full, so they
  stop sending vehicles into it. The announcement goes at once, and the
  blocked links also ride on every ``NeighbourState``, so that a lost
  announcement, or a lost notice that the link is clear, is put right a second
  later, and a long incident is never forgotten while its controller lives;
* calls the units for a Contract Net (``traffic.agents.contracts``), and only
  then, as rule R5 requires.

When the unit reports back, the controller updates the reputation of the sources
and tells the neighbours that the link is clear.

A controller that starts again after a failure remembers nothing: it subscribes
to its sensors again, in new conversations, and follows the fixed plan until
the readings come in. Its neighbours left it out of the pressure while it was
silent and count it again as soon as its ``NeighbourState`` resumes.

Every controller also takes part in the green corridors of emergency vehicles
(``traffic.agents.corridors``). A corridor it has granted prevails over
max-pressure and over the fixed plan (rule R2). The controller sees the vehicle
cross its intersection, which ends the corridor.

Connected vehicles heading for the intersection tell the controller they are
coming, and it advises them which exits to avoid: those blocked by a confirmed
incident and those nearly full (``traffic.agents.advice``).

A controller given the JID of the city's incident manager
(``traffic.agents.incident_manager``) keeps it informed: how each incident it
confirmed stands (``IncidentStatus``) and which of its exits are nearly full
(``CongestionAlert``). It answers the manager's questions about what its sensor
measures on a link with an incident (FIPA-Query), and does what the manager
asks of its contracts, if it can (FIPA-Request): release the unit on its way,
or call the units at once. The manager asks and the controller decides; nothing
else changes in how the controller works.
"""

import statistics
from collections import deque
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field

from traffic.agents.advice import AdviceConfig, RouteAdvisor
from traffic.agents.base import ConversationIds, Outgoing
from traffic.agents.contracts import ContractConfig, ContractManager, Outcome
from traffic.agents.corridors import CORRIDOR_SCHEMAS, CorridorConfig, CorridorManager
from traffic.agents.verification import Confirmation, VerificationConfig, Verifier
from traffic.mas.lockstep import SimAgent, Simulation, SteppedBehaviour
from traffic.mas.messages import (
    DISMISS,
    RELEASE,
    CongestionAlert,
    IncidentCleared,
    IncidentConfirmed,
    IncidentReport,
    IncidentStatus,
    InterventionDone,
    InterventionRefused,
    InterventionRequest,
    NeighbourState,
    NotUnderstood,
    ObservationRefused,
    ObservationReport,
    ObservationRequest,
    Payload,
    Proposal,
    ProposalDeclined,
    ReadingSubscription,
    SensorReading,
    SubscriptionAgreed,
    SubscriptionCancel,
    SubscriptionCancelled,
    SubscriptionFailed,
    SubscriptionRefused,
    TaskCancelled,
    TaskDone,
    TaskFailed,
    VehicleApproaching,
    decode,
    not_understood,
)
from traffic.mas.views import SignalControl
from traffic.policies.fixed_plan import FixedPlan
from traffic.policies.max_pressure import (
    MaxPressureConfig,
    add_pedestrians,
    choose_phase,
    exits,
    phase_pressure,
)
from traffic.sim.network import Axis, RoadNetwork
from traffic.sim.world import EmergencyCrossing, SignalView

ADAPTIVE = "adaptive"
FALLBACK = "fallback"
STALE_AFTER_PERIODS = 3
# How long a neighbour that has gone silent is still believed about a blockage.
INCIDENT_TTL_S = 600
# Share of its capacity at which a queue downstream counts as a full link, which
# explains a stall upstream without any incident.
FULL_SHARE = 0.9

Log = Callable[..., None]
CONTRACT_SCHEMAS = (Proposal, ProposalDeclined, TaskDone, TaskFailed, TaskCancelled)


def _no_log(kind: str, **fields) -> None:
    """Discard an event, for logic used outside a simulation."""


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
        verification: When incident reports are enough to confirm one.
        contracts: Deadlines of the Contract Net.
        corridor: When to act on a green corridor it has granted.
        advice: When to advise approaching vehicles against an exit.
        smoothing_readings: Readings of a link averaged for the pressure when
            its sensor declares a confidence below 1. A sensor without noise
            declares 1, and then only the latest reading counts, since
            averaging would only add delay.
        observation_window_s: Seconds of queues over which the controller
            reports the smallest, when the incident manager asks.
        release_min_lead_s: Least time the unit must still be from the incident
            for the controller to release it on the manager's request.
    """

    rule: MaxPressureConfig = field(default_factory=MaxPressureConfig)
    reading_period_s: int = 1
    state_period_s: int = 1
    reply_timeout_s: int = 3
    max_retries: int = 3
    verification: VerificationConfig = field(default_factory=VerificationConfig)
    contracts: ContractConfig = field(default_factory=ContractConfig)
    corridor: CorridorConfig = field(default_factory=CorridorConfig)
    advice: AdviceConfig = field(default_factory=AdviceConfig)
    smoothing_readings: int = 3
    observation_window_s: int = 30
    release_min_lead_s: int = 5

    def __post_init__(self) -> None:
        """Reject periods and limits that make no sense."""
        if min(self.reading_period_s, self.state_period_s, self.reply_timeout_s) < 1:
            raise ValueError("Periods and timeouts must be at least one second")
        if self.max_retries < 0:
            raise ValueError("The number of retries cannot be negative")
        if self.smoothing_readings < 1:
            raise ValueError("At least one reading must count")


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
        units: Mapping[str, str] | None = None,
        log: Log = _no_log,
        incarnation: int = 0,
        supervisor: str | None = None,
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
            units: JID of each response unit, by name. Without units the
                controller ignores incident reports and only sets its signal.
            log: Records the controller's decisions about incidents.
            incarnation: How many times the controller has restarted after a
                failure. It keeps the conversations of each life apart.
            supervisor: JID of the city's incident manager, to keep informed,
                or None if there is none.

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
        self._ids = ConversationIds(jid if incarnation == 0 else f"{jid}#{incarnation}")
        self._subscriptions: dict[str, _Subscription] = {}
        self._readings: dict[str, SensorReading] = {}
        self._history: dict[str, deque[SensorReading]] = {}
        self._neighbour_states: dict[str, NeighbourState] = {}
        self._next_state_at = 0
        self._log = log
        self._verifier = Verifier(jid, self.config.verification) if units else None
        self._contracts = (
            ContractManager(self._ids, units, self.config.contracts) if units else None
        )
        self._blocked_entering: dict[str, str] = {}
        # Exits blocked by an incident a neighbour confirmed, with the second of
        # the latest message that said so.
        self._blocked_exits: dict[str, int] = {}
        self._corridors = CorridorManager(network, node, self.config.corridor, log)
        self._advisor = RouteAdvisor(network, node, self.config.advice)
        self._supervisor = supervisor
        self._unit_names = {jid_: name for name, jid_ in (units or {}).items()}
        # What the incident manager has been told about each incident: the link,
        # sources and whether it was persistent, and the last state sent.
        self._supervised: dict[str, tuple[str, tuple[str, ...], bool]] = {}
        self._told_state: dict[str, tuple] = {}
        self._outcomes: dict[str, bool] = {}
        self._told_congested: frozenset[str] = frozenset()
        self._queue_window: dict[str, deque[tuple[int, float]]] = {}

    @property
    def verifier(self) -> Verifier | None:
        """The incident verifier, if the controller handles incidents."""
        return self._verifier

    @property
    def advisor(self) -> RouteAdvisor:
        """The route advice of this intersection."""
        return self._advisor

    @property
    def corridors(self) -> CorridorManager:
        """The green corridors of emergency vehicles at this intersection."""
        return self._corridors

    def blocked_entering(self) -> tuple[str, ...]:
        """Entering links with a confirmed incident still open."""
        return tuple(sorted(self._blocked_entering))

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
        if isinstance(payload, IncidentReport):
            return self._on_report(payload, sender, now)
        if isinstance(payload, CORRIDOR_SCHEMAS):
            return self._corridors.handle(payload, sender, thread, now)
        if isinstance(payload, VehicleApproaching):
            return self._advisor.approach(sender, payload.link, now)
        if isinstance(payload, IncidentConfirmed):
            if self._is_my_exit(payload.link, sender):
                self._mark_blocked(payload.link, payload.sim_time)
            return []
        if isinstance(payload, IncidentCleared):
            if self._is_my_exit(payload.link, sender):
                self._blocked_exits.pop(payload.link, None)
            return []
        if isinstance(payload, ObservationRequest):
            return [self._observe(payload, sender, thread, now)]
        if isinstance(payload, InterventionRequest):
            return self._intervene(payload, sender, thread, now)
        if isinstance(payload, CONTRACT_SCHEMAS) and self._contracts is not None:
            messages, outcome = self._contracts.handle(payload, sender, thread, now)
            if outcome is not None:
                messages += self._on_outcome(outcome, now)
            return messages
        if isinstance(payload, NeighbourState):
            node = self._nodes_by_jid.get(sender)
            previous = self._neighbour_states.get(node)
            if node == payload.node and (
                previous is None or payload.sim_time > previous.sim_time
            ):
                self._neighbour_states[node] = payload
                self._update_blocked_exits(node, payload)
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

    def _mark_blocked(self, link_id: str, said_at: int) -> None:
        self._blocked_exits[link_id] = max(said_at, self._blocked_exits.get(link_id, said_at))

    def _update_blocked_exits(self, node: str, state: NeighbourState) -> None:
        """Take the blockages a neighbour reports on its entering links as they are now.

        The exits of this intersection into ``node`` are blocked exactly when the
        neighbour lists them. A state older than the latest news about an exit
        does not clear it, since with jitter it may predate the incident.

        Args:
            node: The neighbour.
            state: Its latest state.
        """
        for out in self._network.out_links[self.node]:
            if out.target != node:
                continue
            if out.id in state.blocked:
                self._mark_blocked(out.id, state.sim_time)
            elif state.sim_time >= self._blocked_exits.get(out.id, state.sim_time):
                self._blocked_exits.pop(out.id, None)

    def _is_my_exit(self, link_id: str, sender: str) -> bool:
        link = self._network.links.get(link_id)
        return (
            link is not None
            and link.source == self.node
            and self._nodes_by_jid.get(sender) == link.target
        )

    def _on_report(self, report: IncidentReport, sender: str, now: int) -> list[Outgoing]:
        if self._verifier is None or report.link not in self._sensors:
            return []
        confirmation = self._verifier.report(
            report.link,
            sender,
            report.confidence,
            now,
            explained=self._stall_explained(report.link, now),
        )
        if confirmation is None:
            return []
        return self._on_confirmation(confirmation, now)

    def _stall_explained(self, link_id: str, now: int) -> bool:
        """Whether traffic on an entering link is stopped by something downstream.

        Vehicles on the link leave through the exits of this intersection. If
        one of them is blocked by a confirmed incident, or its queue is close to
        the capacity of the link, the head of the queue cannot move, and a stall
        on the link is no sign of an incident there.

        Args:
            link_id: The entering link.
            now: Current simulated second.
        """
        for out in exits(self._network, self._network.links[link_id]):
            if out.id in self._blocked_exits:
                return True
            queue = None if self._network.is_terminal(out.target) else self._downstream_queue(out.id, now)
            if queue is not None and queue >= FULL_SHARE * out.capacity:
                return True
        return False

    def _on_confirmation(self, confirmation: Confirmation, now: int) -> list[Outgoing]:
        self._blocked_entering[confirmation.link] = confirmation.incident_id
        if self._supervisor is not None:
            self._supervised[confirmation.incident_id] = (
                confirmation.link, confirmation.sources, confirmation.persistent
            )
        self._log(
            "incident_confirmed",
            node=self.node,
            link=confirmation.link,
            incident_id=confirmation.incident_id,
            sources=list(confirmation.sources),
            persistent=confirmation.persistent,
        )
        announcement = IncidentConfirmed(
            sim_time=now,
            ttl_s=INCIDENT_TTL_S,
            incident_id=confirmation.incident_id,
            link=confirmation.link,
            kind="blockage",
            sources=confirmation.sources,
        )
        messages = [Outgoing(jid, announcement) for jid in self._neighbours.values()]
        return messages + self._contracts.open(
            confirmation.incident_id, confirmation.link, now
        )

    def _on_outcome(
        self, outcome: Outcome, now: int, dismissed: bool = False, judge: bool = True
    ) -> list[Outgoing]:
        """Close an incident, and judge its sources if the outcome is known.

        Args:
            outcome: How the incident ended.
            now: Current simulated second.
            dismissed: Whether it was closed on the incident manager's request.
            judge: Whether ``outcome.real`` is known and the reputation of the
                sources should follow it.
        """
        real = outcome.real if judge else None
        if judge:
            self._verifier.resolve(outcome.link, outcome.real)
        else:
            self._verifier.close(outcome.link)
        if outcome.incident_id in self._supervised:
            self._outcomes[outcome.incident_id] = real
        self._blocked_entering.pop(outcome.link, None)
        extra = {"dismissed": True} if dismissed else {}
        self._log(
            "incident_resolved",
            node=self.node,
            link=outcome.link,
            incident_id=outcome.incident_id,
            real=real,
            **extra,
        )
        cleared = IncidentCleared(
            sim_time=now, incident_id=outcome.incident_id, link=outcome.link
        )
        return [Outgoing(jid, cleared) for jid in self._neighbours.values()]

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
                self._history.setdefault(
                    subscription.link, deque(maxlen=self.config.smoothing_readings)
                ).append(payload)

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
        if self._verifier is not None:
            self._verifier.expire(now)
            messages += self._contracts.maintain(now)
        messages += self._corridors.maintain(now)
        messages += self._advisor.update(
            set(self._blocked_exits), lambda link: self._downstream_queue(link, now), now
        )
        for link, said_at in list(self._blocked_exits.items()):
            if now - said_at > INCIDENT_TTL_S:
                del self._blocked_exits[link]
        if self._supervisor is not None:
            messages += self._supervision(now)
        return messages

    def _supervision(self, now: int) -> list[Outgoing]:
        """Tell the incident manager what changed, and keep the recent queues.

        Args:
            now: Current simulated second.

        Returns:
            The ``IncidentStatus`` and ``CongestionAlert`` messages to send.
        """
        window = self.config.observation_window_s
        for link, value in self._smoothed_readings(now).items():
            recent = self._queue_window.setdefault(link, deque())
            recent.append((now, value))
            while recent and recent[0][0] <= now - window:
                recent.popleft()
        messages = []
        states = self._contracts.states() if self._contracts is not None else {}
        for incident_id, (link, sources, persistent) in list(self._supervised.items()):
            state = states.get(incident_id)
            if state is None:
                stage, unit, arrive_at = "resolved", None, None
            else:
                stage, unit, arrive_at = state.status, state.unit, state.arrive_at
            key = (stage, unit, arrive_at)
            if self._told_state.get(incident_id) == key:
                continue
            self._told_state[incident_id] = key
            status = IncidentStatus(
                sim_time=now,
                incident_id=incident_id,
                link=link,
                node=self.node,
                stage=stage,
                sources=sources,
                persistent=persistent,
                unit=self._unit_names.get(unit) if unit else None,
                arrive_at=arrive_at,
                real=self._outcomes.pop(incident_id, None) if stage == "resolved" else None,
            )
            messages.append(Outgoing(self._supervisor, status))
            if stage == "resolved":
                del self._supervised[incident_id]
                del self._told_state[incident_id]
        congested = self._advisor.congested
        if congested != self._told_congested:
            self._told_congested = congested
            alert = CongestionAlert(sim_time=now, node=self.node, links=tuple(sorted(congested)))
            messages.append(Outgoing(self._supervisor, alert))
        return messages

    def _observe(
        self, request: ObservationRequest, sender: str, thread: str | None, now: int
    ) -> Outgoing:
        """Answer the incident manager with what the sensor measures on a link."""
        latest = self._readings.get(request.link)
        recent = self._queue_window.get(request.link)
        if (
            sender != self._supervisor
            or request.link not in self._sensors
            or latest is None
            or latest.is_expired(now)
            or not recent
        ):
            refusal = ObservationRefused(
                sim_time=now, incident_id=request.incident_id, reason="no fresh reading"
            )
            return Outgoing(sender, refusal, thread)
        report = ObservationReport(
            sim_time=now,
            incident_id=request.incident_id,
            link=request.link,
            queue=recent[-1][1],
            min_queue=min(value for _, value in recent),
            occupancy=latest.occupancy,
            capacity=self._network.links[request.link].capacity,
        )
        return Outgoing(sender, report, thread)

    def _dismiss(self, incident_id: str, now: int) -> tuple[list[Outgoing], str | None]:
        """Close an incident whose link flows again, if the readings agree.

        The manager asks when the queue on the link keeps emptying, which a
        blockage at its end would not allow. The controller looks at its own
        recent readings before it agrees: the queue must have fallen to zero in
        the last ``observation_window_s`` seconds.

        If no unit has reached the link yet, nobody removed anything, so the
        incident was a false alarm and its sources lose reputation, as when a
        unit finds nothing. If the unit has already arrived, it cleared the link
        and its report was lost, or found nothing and that report was lost: the
        controller closes the incident without judging the sources.

        Args:
            incident_id: The incident.
            now: Current simulated second.

        Returns:
            The messages to send, and None; or no messages and the reason the
            controller does not close it.
        """
        link = next(
            (link for link, open_id in self._blocked_entering.items() if open_id == incident_id),
            None,
        )
        if link is None:
            return [], "no open incident"
        recent = self._queue_window.get(link)
        if not recent or min(value for _, value in recent) >= 1:
            return [], "the queue does not empty"
        state = self._contracts.states().get(incident_id)
        arrived = (
            state is not None and state.status == "awarded"
            and state.arrive_at is not None and state.arrive_at <= now
        )
        messages = self._contracts.withdraw(incident_id, now) or []
        outcome = Outcome(incident_id, link, real=False)
        return messages + self._on_outcome(
            outcome, now, dismissed=True, judge=not arrived
        ), None

    def _intervene(
        self, request: InterventionRequest, sender: str, thread: str | None, now: int
    ) -> list[Outgoing]:
        """Do what the incident manager asks of a contract, if possible."""
        if sender != self._supervisor or self._contracts is None:
            messages, reason = [], "not the incident manager of this controller"
        elif request.action == RELEASE:
            messages, reason = self._contracts.release(
                request.incident_id, now, request.hold_s, self.config.release_min_lead_s
            )
        elif request.action == DISMISS:
            messages, reason = self._dismiss(request.incident_id, now)
        else:
            messages, reason = self._contracts.call_now(request.incident_id, now)
        self._log(
            "intervention",
            node=self.node,
            incident_id=request.incident_id,
            action=request.action,
            done=reason is None,
            reason=reason or request.reason,
        )
        if reason is not None:
            refusal = InterventionRefused(
                sim_time=now, incident_id=request.incident_id, action=request.action,
                reason=reason,
            )
            return [Outgoing(sender, refusal, thread)]
        done = InterventionDone(
            sim_time=now, incident_id=request.incident_id, action=request.action
        )
        return messages + [Outgoing(sender, done, thread)]

    def _fresh_readings(self, now: int) -> dict[str, int]:
        """The latest queue of each entering link, if still fresh."""
        return {
            link: reading.queue
            for link, reading in self._readings.items()
            if not reading.is_expired(now)
        }

    def _smoothed_readings(self, now: int) -> dict[str, float]:
        """The queue of each entering link to weigh, for links with a fresh reading.

        Noisy readings, with a confidence below 1, are averaged over the fresh
        ones in the history; exact ones count alone.
        """
        smoothed = {}
        for link, latest in self._readings.items():
            if latest.is_expired(now):
                continue
            if latest.confidence >= 1:
                smoothed[link] = latest.queue
                continue
            fresh = [r.queue for r in self._history[link] if not r.is_expired(now)]
            smoothed[link] = statistics.mean(fresh)
        return smoothed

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
            queues=self._smoothed_readings(now),
            blocked=self.blocked_entering(),
        )
        return [Outgoing(jid, state) for jid in self._neighbours.values()]

    def _downstream_queue(self, link_id: str, now: int) -> float | None:
        target = self._network.links[link_id].target
        state = self._neighbour_states.get(target)
        if state is None or state.is_expired(now):
            return None
        return state.queues.get(link_id)

    def observe_crossings(
        self, crossings: tuple[EmergencyCrossing, ...], now: int
    ) -> list[Outgoing]:
        """End the corridors of the emergency vehicles seen crossing.

        Args:
            crossings: Emergency vehicles that crossed the intersection lately.
            now: Current simulated second.

        Returns:
            The ``CorridorDone`` messages to send.
        """
        return self._corridors.observe(crossings, now)

    def decide(self, signal: SignalView, now: int, pedestrians: int = 0) -> Axis | None:
        """Choose whether the signal should switch, and update the mode.

        A green corridor prevails over the rule (R2): close to the vehicle's
        arrival the controller switches to its phase, and shortly before that
        it does not leave it. Pedestrians waiting at a crossing wait for it too.

        Args:
            signal: Current state of the signal.
            now: Current simulated second.
            pedestrians: Pedestrians waiting at the push-button, if the node
                is a crossing. Their phase is ``EW``.

        Returns:
            The phase to switch to, or None to keep the current one.
        """
        decision = self._decide_traffic(signal, now, pedestrians)
        priority = self._corridors.priority(now)
        if priority is None or signal.phase is None:
            return decision
        axis, switch = priority
        if signal.phase == axis:
            return None
        return axis if switch else decision

    def _decide_traffic(self, signal: SignalView, now: int, pedestrians: int = 0) -> Axis | None:
        latest = self._fresh_readings(now)
        if len(latest) < len(self._sensors):
            self.mode = FALLBACK
            return self._fallback.next_phase(signal, now)
        self.mode = ADAPTIVE
        entering = self._smoothed_readings(now)

        def queue(link_id: str) -> float | None:
            if link_id in self._blocked_entering:
                return 0
            if link_id in entering:
                return entering[link_id]
            if link_id in self._blocked_exits:
                return self._network.links[link_id].capacity
            return self._downstream_queue(link_id, now)

        phases: tuple[Axis, Axis] = ("NS", "EW")
        pressure = {
            phase: phase_pressure(self._network, self.node, phase, queue)
            for phase in phases
        }
        waiting = {
            phase: any(
                latest[link.id] > 0
                for link in self._network.in_links[self.node]
                if link.axis == phase and link.id not in self._blocked_entering
            )
            for phase in phases
        }
        add_pedestrians(self.config.rule, pressure, waiting, pedestrians)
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
        units: Mapping[str, str] | None = None,
        incarnation: int = 0,
        supervisor: str | None = None,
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
            units: JID of each response unit, by name, for a controller that
                also handles incidents.
            incarnation: How many times the controller has restarted after a
                failure.
            supervisor: JID of the city's incident manager, if there is one.
        """
        super().__init__(jid, password, sim)
        self.signal = SignalControl(sim.world, node)
        self.logic = ControllerLogic(
            jid, sim.world.network, node, sensors, neighbours, fallback, config,
            units=units, log=sim.log, incarnation=incarnation, supervisor=supervisor,
        )

    class Control(SteppedBehaviour):
        """Gathers the information and sets the signal, every second."""

        def __init__(self) -> None:
            """Create the behaviour; it subscribes on its first step."""
            super().__init__()
            self._started = False
            self._seen_until = 0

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
            outgoing += logic.observe_crossings(
                self.agent.signal.emergency_crossings(self._seen_until), now
            )
            self._seen_until = now
            phase = logic.decide(
                self.agent.signal.state, now, self.agent.signal.pedestrians_waiting
            )
            if phase is not None:
                self.agent.signal.request(phase)
            outgoing += logic.state_messages(self.agent.signal.state, now)
            for item in outgoing:
                await self.send(item.encode())

    async def setup(self) -> None:
        """Register the behaviour that controls the signal."""
        self.add_behaviour(self.Control())
