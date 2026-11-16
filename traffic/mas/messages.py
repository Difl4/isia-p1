"""Message schemas exchanged by the agents, and their conversion to FIPA-ACL.

Each schema is a frozen dataclass that fixes its performative and protocol. The
body travels as JSON. Metadata carries the performative, ontology, language and
schema name, so behaviours can select messages with a template.

The four interaction protocols follow the FIPA specifications:

* ``fipa-query`` carries a ``query-ref`` answered by an ``inform`` or a
  ``refuse``. The participant answers at once, so it needs no ``agree``.
* ``fipa-request``, ``fipa-subscribe`` and ``fipa-contract-net`` include the
  outcomes that each participant owes after agreeing or being accepted, and the
  cancel meta-protocol, in which the initiator sends ``cancel`` and the
  participant answers with an ``inform`` or a ``failure``.
* SPADE's ``thread`` is the FIPA ``conversation-id``. The initiator assigns it
  and every message of the interaction carries it, so ``encode`` refuses a
  protocol message without one. The system's agents draw it from
  ``traffic.agents.base.ConversationIds``, which gives the same identifiers in
  every run with the same seed; :func:`new_conversation_id` is random and only
  suits one-off scripts such as ``traffic.mas.smoke``. A Contract Net uses
  the same identifier for all participants and tells replies apart by sender.
* ``reply-by`` is the FIPA deadline parameter, expressed here in simulated
  seconds rather than as a calendar date, because agents run on simulated time.
* ``not-understood`` can occur at any point, so it takes its protocol and
  conversation from the message it answers. Use :func:`not_understood`.

Messages outside these protocols are single ``inform`` acts. They carry no
``protocol`` parameter, which FIPA-ACL makes optional, and no conversation.
"""

import json
import uuid
from dataclasses import asdict, dataclass, field, fields
from typing import ClassVar

from spade.message import Message
from spade.template import Template

ONTOLOGY = "urban-traffic"
LANGUAGE = "json"

SUBSCRIBE = "fipa-subscribe"
REQUEST = "fipa-request"
CONTRACT_NET = "fipa-contract-net"
QUERY = "fipa-query"

_SCHEMAS: dict[str, type["Payload"]] = {}


@dataclass(frozen=True, kw_only=True)
class Payload:
    """Fields common to all messages.

    Attributes:
        sim_time: Simulated second at which the message was sent.
        ttl_s: Simulated seconds during which the content stays useful.
        msg_id: Identifier of the message, for tracing. A retry keeps it, but
            receivers recognise a repetition by its conversation and the state
            of that conversation, not by this field. It is random, so the
            event log leaves it out.
        reply_by: Simulated second by which the sender wants the next message of
            the protocol, if it set a deadline.
    """

    performative: ClassVar[str]
    protocol: ClassVar[str | None] = None

    sim_time: int
    ttl_s: int = 30
    msg_id: str = field(default_factory=lambda: uuid.uuid4().hex[:12])
    reply_by: int | None = None

    def __init_subclass__(cls, **kwargs) -> None:
        """Register each schema so it can be decoded by name."""
        super().__init_subclass__(**kwargs)
        _SCHEMAS[cls.__name__] = cls

    def is_expired(self, now: int) -> bool:
        """Return whether the content is too old to act on.

        Args:
            now: Current simulated second.

        Returns:
            True if the message has outlived its ``ttl_s``.
        """
        return now - self.sim_time > self.ttl_s


def _check_confidence(value: float) -> None:
    if not 0 <= value <= 1:
        raise ValueError(f"Confidence must be between 0 and 1, got {value}")


# fipa-subscribe: sensor readings


@dataclass(frozen=True, kw_only=True)
class ReadingSubscription(Payload):
    """Asks a sensor to report periodically on the links it covers."""

    performative: ClassVar[str] = "subscribe"
    protocol: ClassVar[str] = SUBSCRIBE

    links: tuple[str, ...]
    period_s: int


@dataclass(frozen=True, kw_only=True)
class SubscriptionAgreed(Payload):
    """Confirms that the sensor will send the readings."""

    performative: ClassVar[str] = "agree"
    protocol: ClassVar[str] = SUBSCRIBE


@dataclass(frozen=True, kw_only=True)
class SubscriptionRefused(Payload):
    """Declines the subscription, for example for a link the sensor does not cover."""

    performative: ClassVar[str] = "refuse"
    protocol: ClassVar[str] = SUBSCRIBE

    reason: str


@dataclass(frozen=True, kw_only=True)
class SensorReading(Payload):
    """One noisy measurement of a link (an ``inform-result`` of the subscription).

    FIPA expects these to arrive in order. When simulated delays can reorder them,
    the receiver must use ``sim_time`` to discard a reading older than the last.
    """

    performative: ClassVar[str] = "inform"
    protocol: ClassVar[str] = SUBSCRIBE

    link: str
    queue: int
    occupancy: int
    confidence: float

    def __post_init__(self) -> None:
        """Validate the confidence."""
        _check_confidence(self.confidence)


@dataclass(frozen=True, kw_only=True)
class SubscriptionFailed(Payload):
    """Ends the subscription because the sensor can no longer honour it."""

    performative: ClassVar[str] = "failure"
    protocol: ClassVar[str] = SUBSCRIBE

    reason: str


@dataclass(frozen=True, kw_only=True)
class SubscriptionCancel(Payload):
    """Tells the sensor that the controller no longer wants the readings."""

    performative: ClassVar[str] = "cancel"
    protocol: ClassVar[str] = SUBSCRIBE


@dataclass(frozen=True, kw_only=True)
class SubscriptionCancelled(Payload):
    """Confirms the end of the subscription (an ``inform-done``)."""

    performative: ClassVar[str] = "inform"
    protocol: ClassVar[str] = SUBSCRIBE


# Single inform acts: coordination between neighbouring controllers


@dataclass(frozen=True, kw_only=True)
class NeighbourState(Payload):
    """Periodic state of a controller, which doubles as its heartbeat.

    Attributes:
        node: Intersection the controller manages.
        phase: Axis on green, or None during clearance.
        mode: ``adaptive`` or ``fallback``.
        queues: Queue on each link entering ``node``, which is what upstream
            neighbours need to compute pressure. With noisy sensors it is the
            mean of the last few readings, so it need not be a whole number.
        blocked: Links entering ``node`` with a confirmed incident still open.
            Sent every period, so that a neighbour that missed the
            announcement, or the notice that the link is clear, catches up.
    """

    performative: ClassVar[str] = "inform"

    node: str
    phase: str | None
    mode: str
    queues: dict[str, float]
    blocked: tuple[str, ...] = ()


# Single inform acts: incident verification


@dataclass(frozen=True, kw_only=True)
class IncidentReport(Payload):
    """An unverified suspicion of an incident on a link."""

    performative: ClassVar[str] = "inform"

    link: str
    kind: str
    confidence: float

    def __post_init__(self) -> None:
        """Validate the confidence."""
        _check_confidence(self.confidence)


@dataclass(frozen=True, kw_only=True)
class IncidentConfirmed(Payload):
    """Announces an incident corroborated by independent sources."""

    performative: ClassVar[str] = "inform"

    incident_id: str
    link: str
    kind: str
    sources: tuple[str, ...]


@dataclass(frozen=True, kw_only=True)
class IncidentCleared(Payload):
    """Announces that a link is back to normal."""

    performative: ClassVar[str] = "inform"

    incident_id: str
    link: str


# fipa-contract-net: allocating specialist units


@dataclass(frozen=True, kw_only=True)
class CallForProposals(Payload):
    """Asks units able to handle an incident to bid for it.

    FIPA requires the deadline for bids, so ``reply_by`` is mandatory here.
    """

    performative: ClassVar[str] = "cfp"
    protocol: ClassVar[str] = CONTRACT_NET

    incident_id: str
    link: str
    capability: str

    def __post_init__(self) -> None:
        """Require the deadline for bids."""
        if self.reply_by is None:
            raise ValueError("A call for proposals needs a reply_by deadline")


@dataclass(frozen=True, kw_only=True)
class Proposal(Payload):
    """A binding bid, where the estimated time of arrival is the price."""

    performative: ClassVar[str] = "propose"
    protocol: ClassVar[str] = CONTRACT_NET

    incident_id: str
    eta_s: int


@dataclass(frozen=True, kw_only=True)
class ProposalDeclined(Payload):
    """A unit will not bid, for example because it is busy."""

    performative: ClassVar[str] = "refuse"
    protocol: ClassVar[str] = CONTRACT_NET

    incident_id: str
    reason: str


@dataclass(frozen=True, kw_only=True)
class ProposalAccepted(Payload):
    """Awards the task, which commits the unit to carrying it out."""

    performative: ClassVar[str] = "accept-proposal"
    protocol: ClassVar[str] = CONTRACT_NET

    incident_id: str


@dataclass(frozen=True, kw_only=True)
class ProposalRejected(Payload):
    """Tells a unit that it lost the bid, or that its proposal arrived too late."""

    performative: ClassVar[str] = "reject-proposal"
    protocol: ClassVar[str] = CONTRACT_NET

    incident_id: str
    reason: str


@dataclass(frozen=True, kw_only=True)
class TaskDone(Payload):
    """Reports that the unit has cleared the incident (an ``inform-done``)."""

    performative: ClassVar[str] = "inform"
    protocol: ClassVar[str] = CONTRACT_NET

    incident_id: str


@dataclass(frozen=True, kw_only=True)
class TaskFailed(Payload):
    """Reports that the unit could not finish, so the task must be reissued."""

    performative: ClassVar[str] = "failure"
    protocol: ClassVar[str] = CONTRACT_NET

    incident_id: str
    reason: str


@dataclass(frozen=True, kw_only=True)
class TaskCancel(Payload):
    """Withdraws the task, for example when the incident turns out to be false."""

    performative: ClassVar[str] = "cancel"
    protocol: ClassVar[str] = CONTRACT_NET

    incident_id: str


@dataclass(frozen=True, kw_only=True)
class TaskCancelled(Payload):
    """Confirms that the unit has stopped working on the task (an ``inform-done``).

    It is separate from ``TaskDone`` so that a cancelled task is never mistaken
    for a cleared incident.
    """

    performative: ClassVar[str] = "inform"
    protocol: ClassVar[str] = CONTRACT_NET

    incident_id: str


# fipa-request: green corridor for emergency vehicles
#
# The request carries a sealed bid. The controller only opens it when two
# corridors on crossing axes overlap, and then runs a VCG auction for the order
# in which they cross (``traffic.agents.corridors``). The price is charged when
# the corridor is used, in ``CorridorDone``.


@dataclass(frozen=True, kw_only=True)
class CorridorRequest(Payload):
    """Asks the next controller to hold green until the vehicle has crossed.

    Attributes:
        vehicle: Name of the emergency vehicle.
        from_link: Link on which it approaches the intersection.
        eta_s: Second at which it reaches the stop line.
        bid: What one second of its delay is worth, used only if another
            vehicle wants the intersection at the same time: the urgency of
            the call, or 0 once its priority credits run out. Other vehicles
            never see it.
    """

    performative: ClassVar[str] = "request"
    protocol: ClassVar[str] = REQUEST

    vehicle: str
    from_link: str
    eta_s: int
    bid: int = 0

    def __post_init__(self) -> None:
        """Reject a negative bid."""
        if self.bid < 0:
            raise ValueError("A bid cannot be negative")


@dataclass(frozen=True, kw_only=True)
class CorridorGranted(Payload):
    """Confirms that the phase will be green when the vehicle arrives."""

    performative: ClassVar[str] = "agree"
    protocol: ClassVar[str] = REQUEST

    vehicle: str
    green_at: int


@dataclass(frozen=True, kw_only=True)
class CorridorRefused(Payload):
    """Rejects the request, for example when serving a conflicting corridor."""

    performative: ClassVar[str] = "refuse"
    protocol: ClassVar[str] = REQUEST

    vehicle: str
    reason: str


@dataclass(frozen=True, kw_only=True)
class CorridorDone(Payload):
    """Reports that the vehicle has crossed the intersection (an ``inform-done``).

    Attributes:
        vehicle: Name of the emergency vehicle.
        price: Priority credits the vehicle pays for the corridor: the delay
            it imposed on the vehicles it went before, weighted by their bids,
            0 if nobody contested the intersection.
    """

    performative: ClassVar[str] = "inform"
    protocol: ClassVar[str] = REQUEST

    vehicle: str
    price: int = 0


@dataclass(frozen=True, kw_only=True)
class CorridorFailed(Payload):
    """Reports that the agreed corridor could not be kept, or expired unused."""

    performative: ClassVar[str] = "failure"
    protocol: ClassVar[str] = REQUEST

    vehicle: str
    reason: str


@dataclass(frozen=True, kw_only=True)
class CorridorCancel(Payload):
    """Withdraws the request, for example when the vehicle changes its route."""

    performative: ClassVar[str] = "cancel"
    protocol: ClassVar[str] = REQUEST

    vehicle: str


@dataclass(frozen=True, kw_only=True)
class CorridorCancelled(Payload):
    """Confirms that the controller released the corridor (an ``inform-done``)."""

    performative: ClassVar[str] = "inform"
    protocol: ClassVar[str] = REQUEST

    vehicle: str


# Single inform acts: route advice


@dataclass(frozen=True, kw_only=True)
class VehicleApproaching(Payload):
    """Tells the controller ahead that a connected vehicle is coming, on a link.

    It carries no route: the controller only learns who may want its advice.
    """

    performative: ClassVar[str] = "inform"

    link: str


@dataclass(frozen=True, kw_only=True)
class RouteAdvice(Payload):
    """Suggests that vehicles avoid some links. Vehicles are free to ignore it.

    Attributes:
        avoid_links: Links to avoid.
        reason: ``incident`` if one of them is blocked by a confirmed
            incident, ``congestion`` if they are only nearly full.
    """

    performative: ClassVar[str] = "inform"

    avoid_links: tuple[str, ...]
    reason: str


# City-level supervision of incidents (traffic.agents.incident_manager)
#
# The controllers, and the emergency vehicles, keep the city's incident manager
# informed with single ``inform`` acts. The manager asks a controller for
# observations with FIPA-Query and for interventions on its contracts with
# FIPA-Request. The controller does the action at once, so it answers with
# ``inform`` or ``refuse`` and no ``agree``, which FIPA allows.


@dataclass(frozen=True, kw_only=True)
class IncidentStatus(Payload):
    """Tells the incident manager how an incident a controller confirmed stands.

    The controller sends one whenever the stage, or the unit, changes.

    Attributes:
        incident_id: The incident.
        link: Its link.
        node: Intersection at the end of the link, whose controller manages it.
        stage: ``bidding`` while the units bid, ``awarded`` once one is on its
            way or at work, ``waiting`` while no unit bid and the controller
            waits to call again, ``resolved`` once it is over.
        sources: Sources whose reports confirmed it.
        persistent: True if one source confirmed it by repeating its report.
        unit: Name of the unit awarded, if any.
        arrive_at: Second at which the awarded unit should reach the incident.
        real: Once resolved, whether the unit found a blockage.
    """

    performative: ClassVar[str] = "inform"

    incident_id: str
    link: str
    node: str
    stage: str
    sources: tuple[str, ...]
    persistent: bool = False
    unit: str | None = None
    arrive_at: int | None = None
    real: bool | None = None


@dataclass(frozen=True, kw_only=True)
class CongestionAlert(Payload):
    """Tells the incident manager which exits of an intersection are nearly full.

    Sent when the set changes; an empty set means the congestion is over.

    Attributes:
        node: The intersection.
        links: Its exits that are nearly full.
    """

    performative: ClassVar[str] = "inform"

    node: str
    links: tuple[str, ...]


@dataclass(frozen=True, kw_only=True)
class EmergencyRoute(Payload):
    """Tells the incident manager where an emergency vehicle is still going.

    Sent on entering each link; an empty route means the trip is over.

    Attributes:
        vehicle: Name of the vehicle.
        links: The links still ahead, the current one first.
        urgency: Triage level of the call.
    """

    performative: ClassVar[str] = "inform"

    vehicle: str
    links: tuple[str, ...]
    urgency: int


@dataclass(frozen=True, kw_only=True)
class ObservationRequest(Payload):
    """Asks a controller what its sensor now measures on a link with an incident."""

    performative: ClassVar[str] = "query-ref"
    protocol: ClassVar[str] = QUERY

    incident_id: str
    link: str


@dataclass(frozen=True, kw_only=True)
class ObservationReport(Payload):
    """What the controller's sensor measures on the link (``inform``).

    Attributes:
        incident_id: The incident.
        link: Its link.
        queue: Queue at the stop line now, smoothed like the readings it weighs.
        min_queue: Smallest smoothed queue over the last seconds. A blockage at
            the end of the link keeps vehicles at the stop line, so it never
            falls to zero.
        occupancy: Vehicles on the link now.
        capacity: Vehicles the link holds.
    """

    performative: ClassVar[str] = "inform"
    protocol: ClassVar[str] = QUERY

    incident_id: str
    link: str
    queue: float
    min_queue: float
    occupancy: int
    capacity: int


@dataclass(frozen=True, kw_only=True)
class ObservationRefused(Payload):
    """The controller cannot observe the link, for example without readings."""

    performative: ClassVar[str] = "refuse"
    protocol: ClassVar[str] = QUERY

    incident_id: str
    reason: str


RELEASE = "release"
CALL_NOW = "call_now"
DISMISS = "dismiss"


@dataclass(frozen=True, kw_only=True)
class InterventionRequest(Payload):
    """Asks the controller of an incident to act on its Contract Net.

    Attributes:
        incident_id: The incident.
        action: ``release`` to withdraw the unit on its way, and not call again
            for ``hold_s`` seconds; ``call_now`` to call the units at once
            instead of waiting for the next round; ``dismiss`` to close the
            incident as a false alarm, which the controller does only if its
            own readings agree.
        hold_s: Seconds the controller waits before calling again after a
            release.
        reason: Why the manager asks, for the log.
    """

    performative: ClassVar[str] = "request"
    protocol: ClassVar[str] = REQUEST

    incident_id: str
    action: str
    hold_s: int = 0
    reason: str = ""

    def __post_init__(self) -> None:
        """Reject an unknown action."""
        if self.action not in (RELEASE, CALL_NOW, DISMISS):
            raise ValueError(f"Unknown intervention {self.action!r}")


@dataclass(frozen=True, kw_only=True)
class InterventionDone(Payload):
    """Reports that the controller did what was asked (an ``inform-done``)."""

    performative: ClassVar[str] = "inform"
    protocol: ClassVar[str] = REQUEST

    incident_id: str
    action: str


@dataclass(frozen=True, kw_only=True)
class InterventionRefused(Payload):
    """Declines the intervention, for example because the unit is already there."""

    performative: ClassVar[str] = "refuse"
    protocol: ClassVar[str] = REQUEST

    incident_id: str
    action: str
    reason: str


# Valid at any point of any protocol


@dataclass(frozen=True, kw_only=True)
class NotUnderstood(Payload):
    """Tells the sender that its message could not be interpreted.

    Build it with :func:`not_understood`, which keeps the original conversation.
    """

    performative: ClassVar[str] = "not-understood"

    reason: str


def new_conversation_id() -> str:
    """Return a globally unique identifier for a new protocol interaction.

    The identifier is random, so it changes the event log between runs with the
    same seed. Agents in a simulation use ``traffic.agents.base.ConversationIds``
    instead.
    """
    return uuid.uuid4().hex


def schemas_for(protocol: str | None) -> list[type[Payload]]:
    """List the schemas that belong to a protocol.

    Args:
        protocol: Protocol token, or None for messages outside any protocol.

    Returns:
        The schemas, in the order they are defined.
    """
    return [schema for schema in _SCHEMAS.values() if schema.protocol == protocol]


def encode(payload: Payload, to: str, thread: str | None = None) -> Message:
    """Build the SPADE message for a payload.

    Args:
        payload: Content of the message.
        to: JID of the recipient.
        thread: Conversation the message belongs to. Required for any message
            of an interaction protocol.

    Returns:
        The message, ready to send.

    Raises:
        ValueError: If a protocol message has no conversation.
    """
    if payload.protocol is not None and not thread:
        raise ValueError(
            f"{type(payload).__name__} belongs to {payload.protocol}, "
            "so it needs a conversation (thread)"
        )
    message = Message(to=to, thread=thread, body=json.dumps(asdict(payload)))
    message.set_metadata("performative", payload.performative)
    if payload.protocol is not None:
        message.set_metadata("protocol", payload.protocol)
    message.set_metadata("ontology", ONTOLOGY)
    message.set_metadata("language", LANGUAGE)
    message.set_metadata("schema", type(payload).__name__)
    if payload.reply_by is not None:
        message.set_metadata("reply-by", str(payload.reply_by))
    return message


def decode(message: Message) -> Payload:
    """Rebuild the payload of a received message.

    Args:
        message: Message received by an agent.

    Returns:
        The payload, as an instance of its schema.

    Raises:
        ValueError: If the schema is unknown or the body does not match it. An
            agent should answer with :func:`not_understood`.
    """
    name = message.get_metadata("schema")
    schema = _SCHEMAS.get(name)
    if schema is None:
        raise ValueError(f"Unknown message schema: {name!r}")
    try:
        content = json.loads(message.body)
        if not isinstance(content, dict):
            raise TypeError("the body is not a JSON object")
        # JSON turns tuples into lists; all list fields in the schemas are tuples.
        known = {item.name for item in fields(schema) if item.init}
        unknown = set(content) - known
        if unknown:
            raise TypeError(f"unexpected fields {sorted(unknown)}")
        values = {
            key: tuple(value) if isinstance(value, list) else value
            for key, value in content.items()
        }
        return schema(**values)
    except (TypeError, json.JSONDecodeError) as exc:
        raise ValueError(f"Invalid {name} message: {exc}") from exc


def not_understood(original: Message, reason: str, sim_time: int) -> Message:
    """Answer a message that could not be interpreted.

    Args:
        original: The message received.
        reason: Why it could not be interpreted.
        sim_time: Current simulated second.

    Returns:
        The reply, in the same conversation and protocol as the original.
    """
    reply = encode(
        NotUnderstood(sim_time=sim_time, reason=reason),
        to=str(original.sender),
        thread=original.thread,
    )
    protocol = original.get_metadata("protocol")
    if protocol is not None:
        reply.set_metadata("protocol", protocol)
    return reply


def template_for(schema: type[Payload], thread: str | None = None) -> Template:
    """Build a template that selects the messages of one schema.

    Args:
        schema: Schema to select.
        thread: Restrict the template to one conversation, if given.

    Returns:
        The template.
    """
    return Template(
        thread=thread,
        metadata={
            "performative": schema.performative,
            "ontology": ONTOLOGY,
            "schema": schema.__name__,
        },
    )
