"""Tests for the simulated network, without SPADE agents or an XMPP server."""

import asyncio
import json
import random

import pytest

from traffic.mas.messages import IncidentReport, NeighbourState, encode
from traffic.mas.netsim import NetworkConfig, SimulatedNetwork


class FakeBehaviour:
    def __init__(self, accepts=lambda message: True):
        self.accepts = accepts
        self.queue = asyncio.Queue()

    def match(self, message):
        return self.accepts(message)

    def received(self):
        items = []
        while not self.queue.empty():
            items.append(self.queue.get_nowait())
        return items


class FakeAgent:
    def __init__(self, jid, behaviours):
        self.jid = jid
        self.behaviours = behaviours


def message(to, number=0, sender="a@localhost"):
    msg = encode(
        NeighbourState(sim_time=0, node=f"n{number}", phase="NS", mode="x", queues={}),
        to,
    )
    msg.sender = sender
    return msg


def network(config=NetworkConfig(), seed=1, events=None):
    sink = events.append if events is not None else None
    return SimulatedNetwork(config, random.Random(seed), sink)


def test_message_arrives_after_the_latency():
    net = network(NetworkConfig(latency_s=2))
    inbox = FakeBehaviour()
    net.attach(FakeAgent("b@localhost", [inbox]))
    net.post(message("b@localhost"), ("a", 0, 0))
    net.flush(5)
    net.deliver(6)
    assert inbox.received() == []
    net.deliver(7)
    assert len(inbox.received()) == 1
    assert net.in_transit == 0


def test_delivery_order_does_not_depend_on_posting_order():
    def arrival_order(posting_order):
        net = network(NetworkConfig(jitter_s=3), seed=7)
        inbox = FakeBehaviour()
        net.attach(FakeAgent("b@localhost", [inbox]))
        for number in posting_order:
            net.post(message("b@localhost", number), ("a", 0, number))
        net.flush(0)
        arrivals = []
        for second in range(1, 6):
            net.deliver(second)
            arrivals += [
                (second, json.loads(msg.body)["node"]) for msg in inbox.received()
            ]
        return arrivals

    forwards = arrival_order(range(20))
    assert forwards == arrival_order(reversed(range(20)))
    assert len(forwards) == 20
    assert {second for second, _ in forwards} <= {1, 2, 3, 4}


def test_loss_is_reproducible_and_lost_messages_never_arrive():
    def run(seed):
        events = []
        net = network(NetworkConfig(loss=0.3), seed=seed, events=events)
        inbox = FakeBehaviour()
        net.attach(FakeAgent("b@localhost", [inbox]))
        for number in range(200):
            net.post(message("b@localhost", number), ("a", 0, number))
        net.flush(0)
        net.deliver(1)
        lost = [event["lost"] for event in events if event["type"] == "message_sent"]
        return lost, len(inbox.received())

    lost, delivered = run(seed=3)
    assert lost == run(seed=3)[0]
    assert lost != run(seed=4)[0]
    assert 30 < sum(lost) < 90
    assert delivered == 200 - sum(lost)


def test_message_to_an_absent_agent_is_dropped():
    events = []
    net = network(events=events)
    inbox = FakeBehaviour()
    net.attach(FakeAgent("b@localhost", [inbox]))
    net.detach("b@localhost")
    net.post(message("b@localhost"), ("a", 0, 0))
    net.post(message("nobody@localhost"), ("a", 0, 1))
    net.flush(0)
    net.deliver(1)
    assert inbox.received() == []
    dropped = [event for event in events if event["type"] == "message_dropped"]
    assert [event["reason"] for event in dropped] == ["unreachable", "unreachable"]


def test_message_goes_only_to_matching_behaviours():
    events = []
    net = network(events=events)
    takes_all = FakeBehaviour()
    takes_none = FakeBehaviour(accepts=lambda message: False)
    net.attach(FakeAgent("b@localhost", [takes_all, takes_none]))
    net.attach(FakeAgent("c@localhost", [FakeBehaviour(lambda message: False)]))
    net.post(message("b@localhost"), ("a", 0, 0))
    net.post(message("c@localhost"), ("a", 0, 1))
    net.flush(0)
    net.deliver(1)
    assert len(takes_all.received()) == 1
    assert takes_none.received() == []
    dropped = [event for event in events if event["type"] == "message_dropped"]
    assert [event["reason"] for event in dropped] == ["unmatched"]


def test_sent_event_describes_the_message():
    events = []
    net = network(NetworkConfig(latency_s=3), events=events)
    net.post(message("b@localhost"), ("a", 0, 0))
    net.flush(10)
    (event,) = events
    assert event["type"] == "message_sent"
    assert event["t"] == 10
    assert event["deliver_at"] == 13
    assert event["sender"] == "a@localhost"
    assert event["to"] == "b@localhost"
    assert event["performative"] == "inform"
    assert event["schema"] == "NeighbourState"
    assert event["lost"] is False


def test_sent_event_keeps_the_content_of_occasional_messages_only():
    events = []
    net = network(events=events)
    report = encode(IncidentReport(sim_time=3, link="A>B", kind="stopped", confidence=0.8), "c@localhost")
    report.sender = "s@localhost"
    net.post(report, ("s", 0, 0))
    net.post(message("c@localhost"), ("a", 0, 1))
    net.flush(4)
    by_schema = {event["schema"]: event for event in events}
    content = by_schema["IncidentReport"]["content"]
    assert (content["link"], content["kind"], content["confidence"]) == ("A>B", "stopped", 0.8)
    assert "msg_id" not in content
    assert "content" not in by_schema["NeighbourState"]


@pytest.mark.parametrize(
    "settings",
    [{"latency_s": 0}, {"jitter_s": -1}, {"loss": 1.0}, {"loss": -0.1}],
)
def test_invalid_network_settings_are_rejected(settings):
    with pytest.raises(ValueError):
        NetworkConfig(**settings)


def test_an_isolated_agent_leaves_the_losses_of_the_others_unchanged():
    def losses(with_extra):
        events = []
        net = network(NetworkConfig(loss=0.3), seed=5, events=events)
        net.attach(FakeAgent("b@localhost", [FakeBehaviour()]))
        net.attach(FakeAgent("m@localhost", [FakeBehaviour()]))
        net.isolate("m@localhost", random.Random(99))
        for number in range(100):
            net.post(message("b@localhost", number), ("a", 0, 2 * number))
            if with_extra:
                net.post(message("m@localhost", number), ("a", 0, 2 * number + 1))
        net.flush(0)
        return [
            event["lost"] for event in events
            if event["type"] == "message_sent" and event["to"] == "b@localhost"
        ]

    assert losses(with_extra=True) == losses(with_extra=False)
