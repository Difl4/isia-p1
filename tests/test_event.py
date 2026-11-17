"""Tests for the event scenario: demand to one place, groups, zones and failures."""

import json
from pathlib import Path

import pytest

from traffic.experiments.run_baseline import new_world, run_policy
from traffic.policies.fixed_plan import FixedPlan
from traffic.sim.demand import DemandWindow, Flow, flow_destinations, generate_trips
from traffic.sim.failures import (
    ControllerFailure,
    WithFailures,
    failed_nodes,
    transitions,
)
from traffic.sim.metrics import compute_metrics
from traffic.sim.network import GridConfig, RoadNetwork
from traffic.sim.scenario import load_scenario
from traffic.sim.world import World

from support import SCENARIOS

EVENT = SCENARIOS / "event.json"
EVENT_STRESS = SCENARIOS / "event_stress.json"
GRID = RoadNetwork(GridConfig(rows=3, cols=3))


def write_event(tmp_path: Path, **changes) -> Path:
    data = json.loads(EVENT.read_text(encoding="utf-8"))
    data.update(changes)
    path = tmp_path / "event.json"
    path.write_text(json.dumps(data), encoding="utf-8")
    return path


# Demand


def test_flow_to_a_terminal_ends_there_and_skips_that_terminal_as_origin():
    flow = Flow("east", "T_east_1", 600, group="event")
    trips = generate_trips(GRID, (DemandWindow(0, 600, (flow,)),), seed=1)
    assert trips
    origins = {GRID.links[trip.route[0]].source for trip in trips}
    assert origins == {"T_east_0", "T_east_2"}
    assert {GRID.links[trip.route[-1]].target for trip in trips} == {"T_east_1"}
    assert {trip.group for trip in trips} == {"event"}


def test_a_group_does_not_change_the_trips_drawn():
    def trips(group):
        flows = (Flow("west", "east", 300, group), Flow("north", "T_south_1", 200))
        return generate_trips(GRID, (DemandWindow(0, 900, flows),), seed=3)

    plain, grouped = trips(None), trips("background")
    assert [(t.depart_s, t.route) for t in plain] == [(t.depart_s, t.route) for t in grouped]
    assert {t.group for t in grouped} == {"background", None}


@pytest.mark.parametrize(
    "flow",
    [
        {"origin": "T_west_0", "destination": "east", "veh_per_hour": 10},
        {"origin": "west", "destination": "T-east", "veh_per_hour": 10},
        {"origin": "west", "destination": "east", "veh_per_hour": 10, "group": "a b"},
    ],
)
def test_malformed_flows_are_rejected(flow):
    with pytest.raises(ValueError):
        Flow(**flow)


@pytest.mark.parametrize(
    "origin, destination", [("west", "stadium"), ("stadium", "east"), ("west", "T_east_9")]
)
def test_flows_to_gates_the_network_lacks_are_rejected(origin, destination):
    with pytest.raises(ValueError):
        flow_destinations(GRID, Flow(origin, destination, 10))


def test_spawn_event_carries_the_route_and_the_group():
    events = []
    flow = Flow("west", "T_east_0", 3600, group="event")
    trips = generate_trips(GRID, (DemandWindow(0, 5, (flow,)),), seed=1)
    world = World(GRID, trips, sink=events.append)
    for _ in range(5):
        world.step()
    spawned = [event for event in events if event["type"] == "vehicle_spawned"]
    assert spawned
    for event in spawned:
        assert event["group"] == "event"
        assert event["route"][-1].endswith(">T_east_0")


# Metrics


def spawned(vehicle: int, route: list[str], group: str | None) -> dict:
    event = {"t": 0, "type": "vehicle_spawned", "vehicle": vehicle,
             "origin": route[0].split(">")[0], "depart_s": 0, "route": route}
    if group is not None:
        event["group"] = group
    return event


def finished(vehicle: int, delay_s: int) -> dict:
    return {"t": 100 + vehicle, "type": "vehicle_finished", "vehicle": vehicle,
            "depart_s": 0, "travel_s": 100 + delay_s, "delay_s": delay_s}


THROUGH_ZONE = ["T_west_1>I_1_0", "I_1_0>I_1_1", "I_1_1>I_1_2", "I_1_2>T_east_1"]
CLEAR_OF_ZONE = ["T_west_0>I_0_0", "I_0_0>I_0_1", "I_0_1>I_0_2", "I_0_2>T_east_0"]


def test_delay_is_reported_by_group_and_by_zone():
    events = [
        spawned(0, THROUGH_ZONE, "event"),
        spawned(1, THROUGH_ZONE, "background"),
        spawned(2, CLEAR_OF_ZONE, "background"),
        spawned(3, CLEAR_OF_ZONE, "background"),
        finished(0, 90), finished(1, 60), finished(2, 10), finished(3, 30),
        {"t": 50, "type": "snapshot", "queues": {}, "backlog": 0, "active": 4},
        {"t": 200, "type": "run_ended"},
    ]
    metrics = compute_metrics(events, warmup_s=0, zone={"I_1_1"})
    assert metrics["mean_delay_s"] == 47.5
    assert metrics["mean_delay_event_s"] == 90
    assert metrics["mean_delay_background_s"] == pytest.approx(100 / 3)
    assert metrics["mean_delay_background_in_zone_s"] == 60
    assert metrics["mean_delay_background_off_zone_s"] == 20
    assert metrics["mean_delay_event_in_zone_s"] == 90
    assert "mean_delay_event_off_zone_s" not in metrics

    without_zone = compute_metrics(events, warmup_s=0)
    assert "mean_delay_background_in_zone_s" not in without_zone
    assert without_zone["mean_delay_background_s"] == metrics["mean_delay_background_s"]


def test_vehicles_without_a_group_add_no_group_metrics():
    events = [
        spawned(0, THROUGH_ZONE, None), finished(0, 10),
        {"t": 50, "type": "snapshot", "queues": {}, "backlog": 0, "active": 1},
        {"t": 200, "type": "run_ended"},
    ]
    metrics = compute_metrics(events, warmup_s=0, zone={"I_1_1"})
    assert not [name for name in metrics if "zone" in name or "group" in name]


# Failures


def test_failure_is_down_from_its_start_until_its_end():
    failure = ControllerFailure("I_0_0", start_s=10, end_s=20)
    assert [failure.is_down(t) for t in (9, 10, 19, 20)] == [False, True, True, False]
    assert ControllerFailure("I_0_0", start_s=10).is_down(10**6)
    assert failed_nodes((failure,), 15) == {"I_0_0"}
    assert transitions((failure,), 10) == [("controller_failed", "I_0_0")]
    assert transitions((failure,), 20) == [("controller_recovered", "I_0_0")]
    assert transitions((failure,), 15) == []


@pytest.mark.parametrize("start_s, end_s", [(-1, None), (10, 10), (10, 5)])
def test_invalid_failures_are_rejected(start_s, end_s):
    with pytest.raises(ValueError):
        ControllerFailure("I_0_0", start_s, end_s)


class Recorder:
    """A policy that only records which intersections it was asked to control."""

    def __init__(self) -> None:
        self.calls: list[list[str]] = []

    def act(self, world, nodes=None) -> None:
        self.calls.append(list(nodes))


def test_reference_leaves_a_failed_intersection_to_the_fixed_plan():
    events = []
    world = World(GRID, [], sink=events.append)
    plan = FixedPlan(ns_green_s=10, ew_green_s=10)
    policy = Recorder()
    wrapped = WithFailures(
        policy, (ControllerFailure("I_1_1", 5, 30),), plan, sink=events.append
    )
    for _ in range(40):
        wrapped.act(world)
        world.step()
    assert "I_1_1" in policy.calls[4]
    assert "I_1_1" not in policy.calls[5]
    assert "I_1_1" in policy.calls[30]
    # Only the cabinet switched I_1_1, every 10 s of green plus the clearance.
    switches = [e["t"] for e in events if e["type"] == "phase_changed"
                and e["node"] == "I_1_1" and e["phase"] is None]
    assert switches == [10, 23]
    kinds = [e["type"] for e in events if e["type"].startswith("controller_")]
    assert kinds == ["controller_failed", "controller_recovered"]


def test_failure_changes_nothing_under_the_plan_it_falls_back_on(tmp_path):
    failing = load_scenario(write_event(
        tmp_path, controller_failures=[{"node": "I_2_4", "start_s": 700, "end_s": 1300}]
    ))
    plan = failing.fixed_plans["tuned"]
    with_failure = run_policy(failing, plan, "tuned", 1, tmp_path / "a.jsonl")
    without = run_policy(load_scenario(EVENT), plan, "tuned", 1, tmp_path / "b.jsonl")
    assert with_failure == without


# Scenarios


def test_event_scenarios_load_with_their_zone_and_failure():
    event = load_scenario(EVENT)
    stress = load_scenario(EVENT_STRESS)
    assert "I_2_4" in event.event_zone
    assert not event.controller_failures
    assert stress.controller_failures == (ControllerFailure("I_2_3", 700, 1300),)
    assert stress.network.loss > 0
    assert stress.demand == event.demand
    # Tuned for the event's own demand with tune_fixed_plan, as every scenario's
    # reference plan must be, not borrowed from the rush hour.
    assert event.fixed_plans["tuned"] == FixedPlan(22, 32)
    assert stress.fixed_plans == event.fixed_plans
    trips = new_world(event, 1, lambda event: None).trips
    groups = {trip.group for trip in trips}
    assert groups == {"event", "background"}
    assert all(
        trip.route[-1] == "I_2_4>T_east_2" for trip in trips if trip.group == "event"
    )


@pytest.mark.parametrize(
    "changes",
    [
        {"event_zone": ["T_east_2"]},
        {"controller_failures": [{"node": "I_9_9", "start_s": 10}]},
        {"controller_failures": [{"node": "I_0_0", "start_s": 5000}]},
        {"controller_failures": [
            {"node": "I_0_0", "start_s": 10, "end_s": 100},
            {"node": "I_0_0", "start_s": 50},
        ]},
        {"controller_failures": [{"node": "I_0_0", "start_s": 10}],
         "fixed_plans": {"equal": {"ns_green_s": 27, "ew_green_s": 27}}},
        {"controller_failures": [{"node": "I_0_0", "start": 10}]},
        {"demand": [{"start_s": 0, "end_s": 10, "flows": [
            {"origin": "west", "destination": "T_east_9", "veh_per_hour": 100}
        ]}]},
    ],
)
def test_inconsistent_event_scenarios_are_rejected(tmp_path, changes):
    with pytest.raises(ValueError):
        load_scenario(write_event(tmp_path, **changes))
