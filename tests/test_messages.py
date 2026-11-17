"""Tests for the message schemas and their conformance to the FIPA protocols."""

import asyncio
import json

import pytest
import slixmpp
from spade.message import Message

from traffic.mas.messages import (
    CALL_NOW,
    CONTRACT_NET,
    QUERY,
    RELEASE,
    REQUEST,
    SUBSCRIBE,
    CallForProposals,
    CorridorCancel,
    CorridorCancelled,
    CorridorDone,
    CorridorFailed,
    CorridorGranted,
    CorridorRefused,
    CorridorRequest,
    CongestionAlert,
    EmergencyRoute,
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
    Proposal,
    ProposalAccepted,
    ProposalDeclined,
    ProposalRejected,
    ReadingSubscription,
    RouteAdvice,
    SensorReading,
    SubscriptionAgreed,
    SubscriptionCancel,
    SubscriptionCancelled,
    SubscriptionFailed,
    SubscriptionRefused,
    TaskCancel,
    TaskCancelled,
    TaskDone,
    TaskFailed,
    decode,
    encode,
    new_conversation_id,
    not_understood,
    schemas_for,
    template_for,
)

TO = "controller@localhost"
CONVERSATION = "conversation-1"

# Sequences of messages that the FIPA specifications allow.
REQUEST_DONE = [
    CorridorRequest(sim_time=1, vehicle="e1", from_link="a>b", eta_s=20, bid=3),
    CorridorGranted(sim_time=2, vehicle="e1", green_at=21),
    CorridorDone(sim_time=25, vehicle="e1", price=2),
]
REQUEST_FAILED = [
    CorridorRequest(sim_time=1, vehicle="e1", from_link="a>b", eta_s=20),
    CorridorGranted(sim_time=2, vehicle="e1", green_at=21),
    CorridorFailed(sim_time=60, vehicle="e1", reason="expired"),
]
REQUEST_REFUSED = [
    CorridorRequest(sim_time=1, vehicle="e1", from_link="a>b", eta_s=20),
    CorridorRefused(sim_time=2, vehicle="e1", reason="conflicting corridor"),
]
REQUEST_CANCELLED = [
    CorridorRequest(sim_time=1, vehicle="e1", from_link="a>b", eta_s=20),
    CorridorGranted(sim_time=2, vehicle="e1", green_at=21),
    CorridorCancel(sim_time=5, vehicle="e1"),
    CorridorCancelled(sim_time=6, vehicle="e1"),
]
SUBSCRIPTION_CANCELLED = [
    ReadingSubscription(sim_time=1, links=("a>b",), period_s=5),
    SubscriptionAgreed(sim_time=1),
    SensorReading(sim_time=6, link="a>b", queue=3, occupancy=7, confidence=0.8),
    SensorReading(sim_time=11, link="a>b", queue=4, occupancy=8, confidence=0.8),
    SubscriptionCancel(sim_time=12),
    SubscriptionCancelled(sim_time=12),
]
SUBSCRIPTION_FAILED = [
    ReadingSubscription(sim_time=1, links=("a>b",), period_s=5),
    SubscriptionAgreed(sim_time=1),
    SubscriptionFailed(sim_time=30, reason="sensor fault"),
]
SUBSCRIPTION_REFUSED = [
    ReadingSubscription(sim_time=1, links=("x>y",), period_s=5),
    SubscriptionRefused(sim_time=1, reason="link not covered"),
]
CONTRACT_DONE = [
    CallForProposals(
        sim_time=1, reply_by=11, incident_id="i1", link="a>b", capability="tow"
    ),
    Proposal(sim_time=2, incident_id="i1", eta_s=30),
    ProposalDeclined(sim_time=2, incident_id="i1", reason="busy"),
    ProposalAccepted(sim_time=11, incident_id="i1"),
    ProposalRejected(sim_time=11, incident_id="i1", reason="slower bid"),
    TaskDone(sim_time=90, incident_id="i1"),
]
CONTRACT_FAILED = [
    CallForProposals(
        sim_time=1, reply_by=11, incident_id="i1", link="a>b", capability="tow"
    ),
    Proposal(sim_time=2, incident_id="i1", eta_s=30),
    ProposalAccepted(sim_time=11, incident_id="i1"),
    TaskFailed(sim_time=40, incident_id="i1", reason="vehicle broke down"),
]
CONTRACT_CANCELLED = [
    CallForProposals(
        sim_time=1, reply_by=11, incident_id="i1", link="a>b", capability="tow"
    ),
    Proposal(sim_time=2, incident_id="i1", eta_s=30),
    ProposalAccepted(sim_time=11, incident_id="i1"),
    TaskCancel(sim_time=20, incident_id="i1"),
    TaskCancelled(sim_time=21, incident_id="i1"),
]
INTERVENTION_DONE = [
    InterventionRequest(sim_time=1, incident_id="i1", action=RELEASE, hold_s=60),
    InterventionDone(sim_time=2, incident_id="i1", action=RELEASE),
]
INTERVENTION_REFUSED = [
    InterventionRequest(sim_time=1, incident_id="i1", action=CALL_NOW),
    InterventionRefused(
        sim_time=2, incident_id="i1", action=CALL_NOW, reason="already awarded"
    ),
]
OBSERVATION_ANSWERED = [
    ObservationRequest(sim_time=1, incident_id="i1", link="a>b"),
    ObservationReport(
        sim_time=2, incident_id="i1", link="a>b", queue=4.5, min_queue=3.0,
        occupancy=12, capacity=40,
    ),
]
OBSERVATION_REFUSED = [
    ObservationRequest(sim_time=1, incident_id="i1", link="a>b"),
    ObservationRefused(sim_time=2, incident_id="i1", reason="no fresh reading"),
]
CONVERSATIONS = {
    REQUEST: [
        REQUEST_DONE, REQUEST_FAILED, REQUEST_REFUSED, REQUEST_CANCELLED,
        INTERVENTION_DONE, INTERVENTION_REFUSED,
    ],
    QUERY: [OBSERVATION_ANSWERED, OBSERVATION_REFUSED],
    SUBSCRIBE: [SUBSCRIPTION_CANCELLED, SUBSCRIPTION_FAILED, SUBSCRIPTION_REFUSED],
    CONTRACT_NET: [CONTRACT_DONE, CONTRACT_FAILED, CONTRACT_CANCELLED],
}


@pytest.mark.parametrize(
    ("protocol", "performatives"),
    [
        (REQUEST, {"request", "refuse", "agree", "failure", "inform", "cancel"}),
        (SUBSCRIBE, {"subscribe", "refuse", "agree", "failure", "inform", "cancel"}),
        (QUERY, {"query-ref", "inform", "refuse"}),
        (
            CONTRACT_NET,
            {
                "cfp",
                "refuse",
                "propose",
                "accept-proposal",
                "reject-proposal",
                "failure",
                "inform",
                "cancel",
            },
        ),
    ],
)
def test_each_protocol_has_the_acts_of_its_fipa_diagram(protocol, performatives):
    assert {schema.performative for schema in schemas_for(protocol)} == performatives


@pytest.mark.parametrize(
    "conversation",
    [
        (protocol, messages)
        for protocol, conversations in CONVERSATIONS.items()
        for messages in conversations
    ],
)
def test_conversation_is_tagged_and_survives_the_round_trip(conversation):
    protocol, messages = conversation
    for payload in messages:
        message = encode(payload, TO, thread=CONVERSATION)
        assert decode(message) == payload
        assert message.thread == CONVERSATION
        assert message.get_metadata("protocol") == protocol


def test_every_protocol_schema_appears_in_an_allowed_conversation():
    for protocol, conversations in CONVERSATIONS.items():
        used = {type(payload) for messages in conversations for payload in messages}
        assert used == set(schemas_for(protocol))


@pytest.mark.parametrize(
    "payload",
    [
        CorridorRequest(sim_time=1, vehicle="e1", from_link="a>b", eta_s=20),
        ReadingSubscription(sim_time=1, links=("a>b",), period_s=5),
        Proposal(sim_time=1, incident_id="i1", eta_s=30),
    ],
)
def test_protocol_messages_need_a_conversation(payload):
    with pytest.raises(ValueError, match="conversation"):
        encode(payload, TO)


def test_conversation_ids_are_unique():
    assert new_conversation_id() != new_conversation_id()


@pytest.mark.parametrize(
    "payload",
    [
        NeighbourState(
            sim_time=5, node="I_0_0", phase=None, mode="adaptive", queues={"a>b": 2}
        ),
        IncidentReport(sim_time=5, link="a>b", kind="blockage", confidence=0.7),
        IncidentConfirmed(
            sim_time=5,
            incident_id="i1",
            link="a>b",
            kind="blockage",
            sources=("s1", "v2"),
        ),
        RouteAdvice(sim_time=5, avoid_links=("a>b",), reason="incident"),
        IncidentStatus(
            sim_time=5, incident_id="i1", link="a>b", node="b", stage="awarded",
            sources=("s1",), persistent=True, unit="tow_1", arrive_at=80,
        ),
        CongestionAlert(sim_time=5, node="b", links=("b>c",)),
        EmergencyRoute(sim_time=5, vehicle="amb_1", links=("a>b", "b>c"), urgency=3),
    ],
)
def test_single_informs_carry_no_protocol(payload):
    message = encode(payload, TO)
    assert decode(message) == payload
    assert message.get_metadata("performative") == "inform"
    assert message.get_metadata("protocol") is None
    assert message.thread is None


def test_metadata_follows_the_schema():
    message = encode(
        Proposal(sim_time=1, incident_id="i1", eta_s=30), TO, thread=CONVERSATION
    )
    assert message.get_metadata("performative") == "propose"
    assert message.get_metadata("protocol") == "fipa-contract-net"
    assert message.get_metadata("ontology") == "urban-traffic"
    assert message.get_metadata("language") == "json"
    assert message.get_metadata("schema") == "Proposal"
    assert message.get_metadata("reply-by") is None


def test_an_intervention_must_be_one_the_controller_knows():
    with pytest.raises(ValueError, match="intervention"):
        InterventionRequest(sim_time=1, incident_id="i1", action="tow it myself")


def test_call_for_proposals_needs_a_deadline():
    with pytest.raises(ValueError, match="reply_by"):
        CallForProposals(sim_time=1, incident_id="i1", link="a>b", capability="tow")


def test_deadline_travels_in_the_reply_by_parameter():
    payload = CallForProposals(
        sim_time=1, reply_by=11, incident_id="i1", link="a>b", capability="tow"
    )
    message = encode(payload, TO, thread=CONVERSATION)
    assert message.get_metadata("reply-by") == "11"
    assert decode(message).reply_by == 11


def test_parameters_survive_the_xmpp_encoding():
    payload = CallForProposals(
        sim_time=1, reply_by=11, incident_id="i1", link="a>b", capability="tow"
    )

    async def through_stanza() -> Message:
        client = slixmpp.ClientXMPP("unit@localhost", "password")
        client.register_plugin("xep_0004")
        stanza = encode(payload, TO, thread=CONVERSATION).prepare(client)
        return Message.from_node(stanza)

    received = asyncio.run(through_stanza())
    assert received.thread == CONVERSATION
    assert received.get_metadata("reply-by") == "11"
    assert received.get_metadata("protocol") == CONTRACT_NET
    assert decode(received) == payload


def test_not_understood_keeps_the_conversation_and_protocol():
    original = encode(
        Proposal(sim_time=1, incident_id="i1", eta_s=30), TO, thread=CONVERSATION
    )
    original.sender = "unit@localhost"
    reply = not_understood(original, "unknown incident", sim_time=2)
    assert str(reply.to) == "unit@localhost"
    assert reply.thread == CONVERSATION
    assert reply.get_metadata("performative") == "not-understood"
    assert reply.get_metadata("protocol") == CONTRACT_NET
    assert decode(reply).reason == "unknown incident"
    assert isinstance(decode(reply), NotUnderstood)


def test_not_understood_works_outside_a_protocol():
    original = Message(to=TO, sender="unit@localhost", body="not json")
    reply = not_understood(original, "bad body", sim_time=2)
    assert reply.thread is None
    assert reply.get_metadata("protocol") is None


def test_template_selects_only_its_schema_and_thread():
    proposal = encode(
        Proposal(sim_time=1, incident_id="i1", eta_s=30), TO, thread=CONVERSATION
    )
    reading = encode(
        SensorReading(sim_time=1, link="a>b", queue=0, occupancy=0, confidence=1),
        TO,
        thread=CONVERSATION,
    )
    assert template_for(Proposal).match(proposal)
    assert not template_for(Proposal).match(reading)
    assert template_for(Proposal, thread=CONVERSATION).match(proposal)
    assert not template_for(Proposal, thread="other").match(proposal)


def test_expiry_uses_simulated_time():
    payload = Proposal(sim_time=10, ttl_s=5, incident_id="i1", eta_s=30)
    assert not payload.is_expired(15)
    assert payload.is_expired(16)


def test_retried_payloads_get_distinct_ids():
    first = Proposal(sim_time=1, incident_id="i1", eta_s=30)
    second = Proposal(sim_time=1, incident_id="i1", eta_s=30)
    assert first.msg_id != second.msg_id


def test_confidence_must_be_a_probability():
    with pytest.raises(ValueError):
        SensorReading(sim_time=1, link="a>b", queue=0, occupancy=0, confidence=1.5)


def test_unknown_schema_is_rejected():
    message = Message(to=TO, body="{}")
    message.set_metadata("schema", "Nonsense")
    with pytest.raises(ValueError, match="Unknown"):
        decode(message)


@pytest.mark.parametrize(
    "body",
    [
        "not json",
        json.dumps({"sim_time": 1}),
        json.dumps({"sim_time": 1, "incident_id": "i1", "eta_s": 3, "extra": 1}),
        json.dumps([1, 2]),
        json.dumps("text"),
    ],
)
def test_malformed_body_is_rejected(body):
    message = Message(to=TO, body=body)
    message.set_metadata("schema", "Proposal")
    with pytest.raises(ValueError, match="Invalid"):
        decode(message)


def test_corridor_bid_cannot_be_negative():
    with pytest.raises(ValueError):
        CorridorRequest(sim_time=1, vehicle="e1", from_link="a>b", eta_s=20, bid=-1)
