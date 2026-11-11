"""Tests for the max-pressure rule and its perfect-information reference."""

import random
from pathlib import Path

import pytest

from traffic.demand import Trip
from traffic.max_pressure import (
    MaxPressureConfig,
    PerfectInformationMaxPressure,
    choose_phase,
    exits,
    phase_pressure,
)
from traffic.network import GridConfig, RoadNetwork
from traffic.run_baseline import reference_policies, run_policy
from traffic.scenario import load_scenario
from traffic.tune_max_pressure import sweep_max_pressure
from traffic.world import SignalView, World

RUSH_HOUR = Path(__file__).resolve().parent.parent / "scenarios" / "rush_hour.json"


def queues(values: dict[str, float]):
    def lookup(link_id: str) -> float:
        return values.get(link_id, 0)

    return lookup


def test_isolated_intersection_pressure_is_the_sum_of_its_queues():
    network = RoadNetwork(GridConfig(rows=1, cols=1))
    lookup = queues({"T_north_0>I_0_0": 4, "T_south_0>I_0_0": 3, "T_west_0>I_0_0": 9})
    assert phase_pressure(network, "I_0_0", "NS", lookup) == 7
    assert phase_pressure(network, "I_0_0", "EW", lookup) == 9


def test_exits_leave_out_the_u_turn():
    network = RoadNetwork(GridConfig(rows=1, cols=2))
    link = network.links["T_west_0>I_0_0"]
    assert sorted(out.id for out in exits(network, link)) == [
        "I_0_0>I_0_1",
        "I_0_0>T_north_0",
        "I_0_0>T_south_0",
    ]


def test_downstream_queue_is_averaged_over_the_exits():
    network = RoadNetwork(GridConfig(rows=1, cols=2))
    # Of the three exits from the west approach, only the one to I_0_1 can hold
    # a queue; the other two end at terminals and count as empty.
    lookup = queues({"T_west_0>I_0_0": 6, "I_0_0>I_0_1": 9})
    assert phase_pressure(network, "I_0_0", "EW", lookup) == pytest.approx(3)


def test_congested_exits_make_the_pressure_negative():
    network = RoadNetwork(GridConfig(rows=1, cols=2))
    lookup = queues({"T_west_0>I_0_0": 1, "I_0_0>I_0_1": 30})
    assert phase_pressure(network, "I_0_0", "EW", lookup) < 0


def test_terminal_exits_are_never_looked_up():
    network = RoadNetwork(GridConfig(rows=1, cols=1))
    asked = []

    def lookup(link_id: str) -> float:
        asked.append(link_id)
        return 0

    phase_pressure(network, "I_0_0", "NS", lookup)
    assert asked == ["T_north_0>I_0_0", "T_south_0>I_0_0"]


CONFIG = MaxPressureConfig(switch_margin=2, max_red_s=60)
GREEN_NS = SignalView(phase="NS", green_since=100)


@pytest.mark.parametrize(
    ("ew_pressure", "expected"), [(5.0, None), (5.5, "EW"), (-3.0, None)]
)
def test_switch_needs_more_than_the_margin(ew_pressure, expected):
    pressure = {"NS": 3.0, "EW": ew_pressure}
    waiting = {"NS": True, "EW": True}
    assert choose_phase(CONFIG, GREEN_NS, 120, pressure, waiting) == expected


def test_long_red_with_vehicles_waiting_forces_the_switch():
    pressure = {"NS": 20.0, "EW": 1.0}
    assert choose_phase(CONFIG, GREEN_NS, 159, pressure, {"NS": True, "EW": True}) is None
    assert choose_phase(CONFIG, GREEN_NS, 160, pressure, {"NS": True, "EW": True}) == "EW"


def test_long_red_without_vehicles_waiting_keeps_the_phase():
    pressure = {"NS": 20.0, "EW": 0.0}
    waiting = {"NS": True, "EW": False}
    assert choose_phase(CONFIG, GREEN_NS, 500, pressure, waiting) is None


def test_no_decision_during_the_clearance():
    clearance = SignalView(phase=None, green_since=100)
    pressure = {"NS": 0.0, "EW": 50.0}
    waiting = {"NS": False, "EW": True}
    assert choose_phase(CONFIG, clearance, 500, pressure, waiting) is None


@pytest.mark.parametrize("options", [{"switch_margin": -1}, {"max_red_s": 0}])
def test_invalid_configuration_is_rejected(options):
    with pytest.raises(ValueError):
        MaxPressureConfig(**options)


def busy_main_road_with_one_side_vehicle(events: list[dict]) -> World:
    """One intersection: an eastbound queue that never empties, one southbound car."""
    network = RoadNetwork(GridConfig(rows=1, cols=1))
    rng = random.Random(0)
    southbound = network.route("T_north_0", "T_south_0", rng)
    eastbound = network.route("T_west_0", "T_east_0", rng)
    trips = [Trip(0, 0, southbound)] + [
        Trip(index, index, eastbound) for index in range(1, 400)
    ]
    return World(network, trips, sink=events.append, initial_phase="EW")


@pytest.mark.parametrize(("max_red_s", "served"), [(60, True), (10**6, False)])
def test_maximum_red_stops_a_quiet_approach_waiting_for_ever(max_red_s, served):
    events: list[dict] = []
    world = busy_main_road_with_one_side_vehicle(events)
    # The margin is so large that pressure alone never moves the green away
    # from the busy road; only the maximum red can.
    policy = PerfectInformationMaxPressure(
        MaxPressureConfig(switch_margin=1000, max_red_s=max_red_s)
    )
    for _ in range(300):
        policy.act(world)
        world.step()
    southbound_done = any(
        event["type"] == "vehicle_finished" and event["vehicle"] == 0
        for event in events
    )
    assert southbound_done is served


def test_max_pressure_is_one_of_the_references():
    scenario = load_scenario(RUSH_HOUR)
    policies = reference_policies(scenario)
    assert isinstance(policies["max_pressure_perfect"], PerfectInformationMaxPressure)
    assert {"fixed_plan_equal", "fixed_plan_tuned"} <= set(policies)


def test_perfect_information_run_clears_the_rush_hour(tmp_path):
    scenario = load_scenario(RUSH_HOUR)
    metrics = run_policy(
        scenario,
        PerfectInformationMaxPressure(),
        "max_pressure_perfect",
        seed=1,
        events_path=tmp_path / "events.jsonl",
    )
    assert metrics["unfinished"] == 0
    assert metrics["finished"] > 0


def test_sweep_ranks_configurations_that_leave_vehicles_behind_last():
    scenario = load_scenario(RUSH_HOUR)
    results = sweep_max_pressure(
        scenario, seeds=(101,), margins=(0.0, 2.0), max_reds_s=(60, 10**6)
    )
    assert len(results) == 4
    complete = [delay for _, delay, unfinished in results if unfinished == 0]
    flags = [unfinished > 0 for _, _, unfinished in results]
    assert flags == sorted(flags)
    assert complete == sorted(complete)
