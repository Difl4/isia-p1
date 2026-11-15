"""Tests for the sensor and controller agents.

The protocol logic is tested directly, without SPADE. The last tests run whole
scenarios with real agents, in a subprocess, because ``spade.run`` can only be
called once per process.
"""

import collections
import json
import random
from pathlib import Path

import pytest

from traffic.agents.controller import (
    ADAPTIVE,
    FALLBACK,
    ControllerConfig,
    ControllerLogic,
)
from traffic.agents.sensor import SensorLogic
from traffic.mas.messages import (
    NeighbourState,
    NotUnderstood,
    ReadingSubscription,
    SensorReading,
    SubscriptionAgreed,
    SubscriptionCancel,
    SubscriptionCancelled,
    SubscriptionRefused,
)
from traffic.mas.views import LinkSensing, SensorConfig
from traffic.policies.fixed_plan import FixedPlan
from traffic.policies.max_pressure import phase_pressure
from traffic.sim.demand import Trip
from traffic.sim.metrics import read_events
from traffic.sim.network import GridConfig, RoadNetwork
from traffic.sim.world import SignalView, World

from support import RUSH_HOUR, run_python

WEST_IN = "T_west_0>I_0_0"
CONTROLLER = "ctrl@localhost"


# Sensor


def world_with_queue(vehicles: int = 5) -> World:
    """One intersection with eastbound vehicles held at a red light."""
    network = RoadNetwork(GridConfig(rows=1, cols=1))
    route = network.route("T_west_0", "T_east_0", random.Random(0))
    world = World(network, [Trip(i, i, route) for i in range(vehicles)])
    for _ in range(40):
        world.step()
    return world


def sensor(world: World, noise_sd: float = 0.0, seed: int = 0) -> SensorLogic:
    config = SensorConfig(noise_sd=noise_sd)
    return SensorLogic(LinkSensing(world, WEST_IN, config, random.Random(seed)))


def subscribe(logic: SensorLogic, now: int, links=(WEST_IN,), period_s=2, thread="c1"):
    request = ReadingSubscription(sim_time=now, links=links, period_s=period_s)
    return logic.handle(request, CONTROLLER, thread, now)


def test_sensor_agrees_and_reports_every_period():
    world = world_with_queue()
    logic = sensor(world)
    [reply] = subscribe(logic, now=40)
    assert isinstance(reply.payload, SubscriptionAgreed)
    assert (reply.to, reply.thread) == (CONTROLLER, "c1")

    [reading] = logic.readings_due(40)
    assert isinstance(reading.payload, SensorReading)
    assert (reading.payload.queue, reading.payload.occupancy) == (5, 5)
    assert reading.payload.confidence == 1
    assert reading.payload.ttl_s == 6
    assert reading.thread == "c1"
    assert logic.readings_due(41) == []
    assert logic.next_wake(41) == 42
    assert len(logic.readings_due(42)) == 1


@pytest.mark.parametrize(
    ("links", "period_s"), [(("T_north_0>I_0_0",), 1), ((WEST_IN,), 0)]
)
def test_sensor_refuses_what_it_cannot_honour(links, period_s):
    logic = sensor(world_with_queue())
    [reply] = subscribe(logic, now=40, links=links, period_s=period_s)
    assert isinstance(reply.payload, SubscriptionRefused)
    assert logic.subscribers == 0


def test_repeated_subscription_does_not_double_the_readings():
    logic = sensor(world_with_queue())
    subscribe(logic, now=40)
    [reply] = subscribe(logic, now=41)
    assert isinstance(reply.payload, SubscriptionAgreed)
    assert logic.subscribers == 1


def test_subscription_in_a_new_conversation_replaces_the_old_one():
    logic = sensor(world_with_queue())
    subscribe(logic, now=40, thread="life-1")
    [reply] = subscribe(logic, now=60, thread="life-2")
    assert isinstance(reply.payload, SubscriptionAgreed)
    assert logic.subscribers == 1
    assert {item.thread for item in logic.readings_due(62)} == {"life-2"}
    request = ReadingSubscription(sim_time=61, links=(WEST_IN,), period_s=2)
    logic.handle(request, "other@localhost", "other-1", 61)
    assert logic.subscribers == 2


def test_cancel_ends_the_readings():
    logic = sensor(world_with_queue())
    subscribe(logic, now=40)
    [reply] = logic.handle(SubscriptionCancel(sim_time=41), CONTROLLER, "c1", 41)
    assert isinstance(reply.payload, SubscriptionCancelled)
    assert logic.readings_due(50) == []
    assert logic.next_wake(50) is None
    assert logic.handle(SubscriptionCancel(sim_time=42), CONTROLLER, "c1", 42) == []


def test_sensor_ignores_not_understood_and_rejects_other_messages():
    logic = sensor(world_with_queue())
    assert logic.handle(NotUnderstood(sim_time=1, reason="x"), CONTROLLER, "c1", 1) == []
    state = NeighbourState(sim_time=1, node="I_0_0", phase="NS", mode="x", queues={})
    with pytest.raises(ValueError):
        logic.handle(state, CONTROLLER, None, 1)


def test_noisy_readings_stay_physical_and_reproducible():
    world = world_with_queue()
    values = []
    for seed in (7, 7):
        sensing = LinkSensing(world, WEST_IN, SensorConfig(noise_sd=3), random.Random(seed))
        values.append([sensing.measure() for _ in range(200)])
    assert values[0] == values[1]
    capacity = world.network.links[WEST_IN].capacity
    for measurement in values[0]:
        assert 0 <= measurement.queue <= measurement.occupancy <= capacity
    assert len({m.queue for m in values[0]}) > 1
    assert SensorConfig(noise_sd=3).confidence == pytest.approx(0.25)


def test_negative_noise_is_rejected():
    with pytest.raises(ValueError):
        SensorConfig(noise_sd=-1)


# Pressure with partial information


def test_unknown_exits_are_left_out_of_the_mean():
    network = RoadNetwork(GridConfig(rows=1, cols=2))
    # The exit into I_0_1 is unknown; the two exits into terminals count as 0.
    values = {WEST_IN: 6, "I_0_1>I_0_0": 0}
    pressure = phase_pressure(network, "I_0_0", "EW", values.get)
    assert pressure == pytest.approx(6)


def test_unknown_entering_queue_is_an_error():
    network = RoadNetwork(GridConfig(rows=1, cols=1))
    with pytest.raises(ValueError):
        phase_pressure(network, "I_0_0", "EW", {}.get)


# Controller


TWO_BY_ONE = RoadNetwork(GridConfig(rows=1, cols=2))
NODE = "I_0_0"
ENTERING = [link.id for link in TWO_BY_ONE.in_links[NODE]]
SENSORS = {link: f"sens{i}@localhost" for i, link in enumerate(ENTERING)}
NEIGHBOUR = "ctrl_east@localhost"
FALLBACK_PLAN = FixedPlan(18, 36)


def controller(**config) -> ControllerLogic:
    return ControllerLogic(
        CONTROLLER,
        TWO_BY_ONE,
        NODE,
        SENSORS,
        {"I_0_1": NEIGHBOUR},
        FALLBACK_PLAN,
        ControllerConfig(**config),
    )


def started(logic: ControllerLogic, now: int = 0) -> dict[str, str]:
    """Start the controller and return the conversation of each link."""
    return {item.payload.links[0]: item.thread for item in logic.start(now)}


def feed(logic, threads, queues: dict[str, int], now: int) -> None:
    for link in ENTERING:
        reading = SensorReading(
            sim_time=now, link=link, queue=queues.get(link, 0), occupancy=0,
            confidence=1, ttl_s=3,
        )
        logic.handle(reading, SENSORS[link], threads[link], now)


def neighbour_state(now: int, queue_east: int) -> NeighbourState:
    return NeighbourState(
        sim_time=now, ttl_s=3, node="I_0_1", phase="NS", mode=ADAPTIVE,
        queues={"I_0_0>I_0_1": queue_east},
    )


EW_GREEN = SignalView(phase="EW", green_since=0)
NS_QUEUES = {"T_north_0>I_0_0": 4, "T_south_0>I_0_0": 4, WEST_IN: 3}


def test_controller_subscribes_to_each_sensor_in_its_own_conversation():
    logic = controller(reading_period_s=2)
    messages = logic.start(0)
    assert {item.to for item in messages} == set(SENSORS.values())
    assert len({item.thread for item in messages}) == len(SENSORS)
    for item in messages:
        assert item.payload.period_s == 2
        assert item.payload.reply_by == 3
        assert item.payload.links == (next(k for k, v in SENSORS.items() if v == item.to),)


def test_restarted_controller_subscribes_in_new_conversations():
    first = set(started(controller()).values())
    again = ControllerLogic(
        CONTROLLER, TWO_BY_ONE, NODE, SENSORS, {"I_0_1": NEIGHBOUR},
        FALLBACK_PLAN, incarnation=1,
    )
    assert first.isdisjoint(started(again, now=500).values())


def test_controller_needs_a_sensor_for_every_entering_link():
    with pytest.raises(ValueError):
        ControllerLogic(
            CONTROLLER, TWO_BY_ONE, NODE, {WEST_IN: "s@localhost"}, {},
            FALLBACK_PLAN,
        )


def test_controller_follows_the_fixed_plan_until_every_reading_arrives():
    logic = controller()
    threads = started(logic)
    signal = SignalView(phase="NS", green_since=0)
    assert logic.decide(signal, 18) == "EW"
    assert logic.mode == FALLBACK
    feed(logic, threads, {WEST_IN: 9}, now=18)
    assert logic.decide(signal, 18) == "EW"
    assert logic.mode == ADAPTIVE
    assert logic.decide(signal, 25) == "EW"
    assert logic.mode == FALLBACK


def test_congested_neighbour_holds_back_the_switch():
    logic = controller()
    threads = started(logic)
    feed(logic, threads, NS_QUEUES, now=20)
    # Without news from the east, its link counts as unknown, and the north and
    # south queues win the green.
    assert logic.decide(EW_GREEN, 20) == "NS"
    # A full link into the neighbour makes every movement through it pointless.
    logic.handle(neighbour_state(20, queue_east=30), NEIGHBOUR, None, 20)
    assert logic.decide(EW_GREEN, 20) is None
    # Once the neighbour's news is too old, the controller stops counting on it.
    feed(logic, threads, NS_QUEUES, now=24)
    assert logic.decide(EW_GREEN, 24) == "NS"


def test_state_from_strangers_or_out_of_order_is_ignored():
    logic = controller()
    threads = started(logic)
    feed(logic, threads, NS_QUEUES, now=20)
    logic.handle(neighbour_state(20, queue_east=30), "intruder@localhost", None, 20)
    assert logic.decide(EW_GREEN, 20) == "NS"
    logic.handle(neighbour_state(20, queue_east=30), NEIGHBOUR, None, 20)
    logic.handle(neighbour_state(19, queue_east=0), NEIGHBOUR, None, 20)
    assert logic.decide(EW_GREEN, 20) is None


def test_older_reading_does_not_replace_a_newer_one():
    logic = controller()
    threads = started(logic)
    feed(logic, threads, {WEST_IN: 9}, now=20)
    old = SensorReading(sim_time=19, link=WEST_IN, queue=0, occupancy=0, confidence=1)
    logic.handle(old, SENSORS[WEST_IN], threads[WEST_IN], 20)
    assert logic.decide(SignalView(phase="NS", green_since=0), 20) == "EW"


def test_reading_in_another_conversation_is_ignored():
    logic = controller()
    started(logic)
    reading = SensorReading(sim_time=5, link=WEST_IN, queue=9, occupancy=9, confidence=1)
    logic.handle(reading, SENSORS[WEST_IN], "someone-else", 5)
    assert logic.subscription_status(WEST_IN) == "pending"


def test_reading_confirms_a_subscription_whose_agree_was_lost():
    logic = controller()
    threads = started(logic)
    feed(logic, threads, {}, now=2)
    assert logic.subscription_status(WEST_IN) == "active"


def test_unanswered_subscription_is_repeated_then_given_up():
    logic = controller(reply_timeout_s=3, max_retries=2)
    [original] = [item for item in logic.start(0) if item.to == SENSORS[WEST_IN]]
    assert logic.maintain(3) == []
    [repeat] = [item for item in logic.maintain(4) if item.to == SENSORS[WEST_IN]]
    assert isinstance(repeat.payload, ReadingSubscription)
    assert repeat.thread == original.thread
    assert repeat.payload.msg_id == original.payload.msg_id
    assert repeat.payload.reply_by == 7
    logic.maintain(8)
    final = [item for item in logic.maintain(12) if item.to == SENSORS[WEST_IN]]
    assert [type(item.payload) for item in final] == [SubscriptionCancel]
    assert logic.subscription_status(WEST_IN) == "gave_up"
    assert logic.maintain(100) == []


def test_silent_sensor_is_subscribed_again():
    logic = controller(reading_period_s=1)
    threads = started(logic)
    feed(logic, threads, {}, now=2)
    assert logic.maintain(5) == []
    [repeat] = [item for item in logic.maintain(6) if item.to == SENSORS[WEST_IN]]
    assert isinstance(repeat.payload, ReadingSubscription)
    assert repeat.thread == threads[WEST_IN]
    assert logic.subscription_status(WEST_IN) == "pending"


def test_refusal_ends_the_subscription_and_keeps_the_fixed_plan():
    logic = controller()
    threads = started(logic)
    refusal = SubscriptionRefused(sim_time=1, reason="no")
    logic.handle(refusal, SENSORS[WEST_IN], threads[WEST_IN], 1)
    assert logic.subscription_status(WEST_IN) == "refused"
    # The other sensors answer; the refused one is not asked again.
    feed(logic, {**threads, WEST_IN: "closed"}, {}, now=2)
    assert logic.maintain(2) == []
    logic.decide(EW_GREEN, 2)
    assert logic.mode == FALLBACK


def test_neighbours_get_the_fresh_entering_queues_every_period():
    logic = controller(state_period_s=2)
    threads = started(logic)
    feed(logic, threads, {WEST_IN: 3}, now=0)
    [state] = logic.state_messages(EW_GREEN, 0)
    assert state.to == NEIGHBOUR
    assert state.thread is None
    assert state.payload.queues[WEST_IN] == 3
    assert state.payload.ttl_s == 6
    assert logic.state_messages(EW_GREEN, 1) == []
    [later] = logic.state_messages(EW_GREEN, 10)
    assert later.payload.queues == {}


def feed_one(logic, threads, link, queue, now, confidence):
    reading = SensorReading(
        sim_time=now, link=link, queue=queue, occupancy=queue,
        confidence=confidence, ttl_s=3,
    )
    logic.handle(reading, SENSORS[link], threads[link], now)


def test_noisy_readings_are_averaged_and_exact_ones_are_not():
    for confidence, expected in ((0.5, 4), (1, 6)):
        logic = controller()
        threads = started(logic)
        for now, queue in ((10, 0), (11, 6), (12, 6), (13, 0), (14, 6)):
            feed_one(logic, threads, WEST_IN, queue, now, confidence)
        [state] = logic.state_messages(EW_GREEN, 14)
        # The mean of the last three readings, or the latest alone without noise.
        assert state.payload.queues[WEST_IN] == expected


def test_averaging_uses_only_fresh_readings():
    logic = controller()
    threads = started(logic)
    feed_one(logic, threads, WEST_IN, 9, 10, confidence=0.5)
    feed_one(logic, threads, WEST_IN, 3, 15, confidence=0.5)
    [state] = logic.state_messages(EW_GREEN, 15)
    assert state.payload.queues[WEST_IN] == 3


def test_controller_rejects_messages_outside_its_protocols():
    logic = controller()
    with pytest.raises(ValueError):
        logic.handle(ReadingSubscription(sim_time=0, links=(), period_s=1), "x", "t", 0)


# Whole runs with agents


def small_scenario(tmp_path: Path, **network) -> Path:
    data = json.loads(RUSH_HOUR.read_text(encoding="utf-8"))
    data["grid"].update(rows=2, cols=2)
    data["network"].update(network)
    path = tmp_path / "small.json"
    path.write_text(json.dumps(data), encoding="utf-8")
    return path


def run_max_pressure(tmp_path: Path, scenario: Path, output: str) -> Path:
    result = run_python(
        "-m", "traffic.experiments.run_agents", str(scenario),
        "--policy", "maxpressure", "--seeds", "1", "--output", str(tmp_path / output),
    )
    assert result.returncode == 0, result.stderr
    return tmp_path / output / "rush_hour" / "agents_maxpressure" / "seed_1"


def test_max_pressure_agents_run_cleanly_and_reproducibly(tmp_path):
    scenario = small_scenario(tmp_path)
    first = run_max_pressure(tmp_path, scenario, "a")
    second = run_max_pressure(tmp_path, scenario, "b")

    events = read_events(first / "events.jsonl")
    assert events == read_events(second / "events.jsonl")
    schemas = collections.Counter(
        event["schema"] for event in events if event["type"] == "message_sent"
    )
    assert schemas["ReadingSubscription"] == schemas["SubscriptionAgreed"] == 16
    assert not any(event["type"] == "message_dropped" for event in events)
    assert "NotUnderstood" not in schemas
    metrics = json.loads((first / "metrics.json").read_text())
    assert metrics["unfinished"] == 0


def test_max_pressure_agents_survive_lost_messages(tmp_path):
    scenario = small_scenario(tmp_path, loss=0.2)
    run_folder = run_max_pressure(tmp_path, scenario, "lossy")
    events = read_events(run_folder / "events.jsonl")
    subscriptions = sum(
        1 for event in events
        if event["type"] == "message_sent" and event["schema"] == "ReadingSubscription"
    )
    assert subscriptions > 16
    metrics = json.loads((run_folder / "metrics.json").read_text())
    assert metrics["unfinished"] == 0
