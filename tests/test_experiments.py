"""Tests for scenario files, metrics and the fixed-plan experiment."""

import json
from pathlib import Path

import pytest

from traffic.metrics import compute_metrics, read_events, summarise
from traffic.run_baseline import run_fixed_plan
from traffic.scenario import load_scenario
from traffic.tune_fixed_plan import sweep_green_split

RUSH_HOUR = Path(__file__).resolve().parent.parent / "scenarios" / "rush_hour.json"


def write_scenario(tmp_path: Path, **changes) -> Path:
    data = json.loads(RUSH_HOUR.read_text(encoding="utf-8"))
    data.update(changes)
    path = tmp_path / "scenario.json"
    path.write_text(json.dumps(data), encoding="utf-8")
    return path


def test_unknown_plan_is_rejected(tmp_path):
    scenario = load_scenario(RUSH_HOUR)
    with pytest.raises(KeyError):
        run_fixed_plan(scenario, "nope", seed=1, events_path=tmp_path / "e.jsonl")


def test_tuning_keeps_the_cycle_and_the_minimum_green():
    scenario = load_scenario(RUSH_HOUR)
    results = sweep_green_split(scenario, "equal", seeds=(101,), step_s=8)
    cycle = 54
    assert results
    for plan, _ in results:
        assert plan.ns_green_s + plan.ew_green_s == cycle
        assert min(plan.ns_green_s, plan.ew_green_s) >= scenario.signals.min_green_s
    delays = [delay for _, delay in results]
    assert delays == sorted(delays)


def test_rush_hour_scenario_loads():
    scenario = load_scenario(RUSH_HOUR)
    assert scenario.name == "rush_hour"
    assert len(scenario.demand) == 3


@pytest.mark.parametrize(
    "changes",
    [
        {"warmup_s": 5000},
        {"duration_s": 1000},
        {"fixed_plans": {"bad": {"ns_green_s": 2, "ew_green_s": 27}}},
        {"grid": {"rows": 0}},
        {"grid": {"lanes": 2}},
        {"network": {"loss": 1.5}},
        {"network": {"bandwidth": 10}},
        {"sensors": {"noise_sd": -1}},
        {"sensors": {"bias": 1}},
        {"demand": [{"start_s": 0, "end_s": 10, "flows": [
            {"origin": "up", "destination": "east", "veh_per_hour": 100}
        ]}]},
    ],
)
def test_inconsistent_scenarios_are_rejected(tmp_path, changes):
    with pytest.raises(ValueError):
        load_scenario(write_scenario(tmp_path, **changes))


def test_metrics_from_known_events():
    events = [
        {"t": 5, "type": "vehicle_spawned", "vehicle": 0, "origin": "T_west_0",
         "depart_s": 5},
        {"t": 100, "type": "vehicle_spawned", "vehicle": 1, "origin": "T_west_0",
         "depart_s": 100},
        {"t": 110, "type": "vehicle_spawned", "vehicle": 2, "origin": "T_north_1",
         "depart_s": 110},
        {"t": 120, "type": "vehicle_spawned", "vehicle": 3, "origin": "T_north_1",
         "depart_s": 120},
        {"t": 150, "type": "vehicle_finished", "vehicle": 0, "depart_s": 5,
         "travel_s": 145, "delay_s": 45},
        {"t": 160, "type": "vehicle_finished", "vehicle": 1, "depart_s": 100,
         "travel_s": 60, "delay_s": 10},
        {"t": 200, "type": "vehicle_finished", "vehicle": 2, "depart_s": 110,
         "travel_s": 90, "delay_s": 40},
        {"t": 50, "type": "snapshot", "queues": {"x": 99}, "backlog": 99, "active": 1},
        {"t": 110, "type": "snapshot", "queues": {"x": 2, "y": 4}, "backlog": 1,
         "active": 1},
        {"t": 120, "type": "snapshot", "queues": {}, "backlog": 0, "active": 1},
        {"t": 400, "type": "run_ended"},
    ]
    metrics = compute_metrics(events, warmup_s=100)
    # Vehicle 0 departed during the warm-up and vehicle 3 never arrived.
    assert metrics["finished"] == 2
    assert metrics["unfinished"] == 1
    assert metrics["mean_travel_s"] == 75
    assert metrics["mean_delay_s"] == 25
    assert metrics["mean_delay_from_west_s"] == 10
    assert metrics["mean_delay_from_north_s"] == 40
    assert metrics["throughput_veh_h"] == pytest.approx(3 * 3600 / 300)
    assert metrics["mean_total_queue"] == 3
    assert metrics["max_total_queue"] == 6
    assert metrics["longest_link_queue"] == 4
    assert metrics["peak_backlog"] == 1
    assert metrics["longest_stall_s"] == 150


def test_messages_are_counted_over_the_whole_run():
    events = [
        {"t": 1, "type": "vehicle_spawned", "vehicle": 0, "origin": "T_west_0",
         "depart_s": 1},
        {"t": 1, "type": "message_sent", "lost": False},
        {"t": 2, "type": "message_sent", "lost": True},
        {"t": 150, "type": "vehicle_spawned", "vehicle": 1, "origin": "T_west_0",
         "depart_s": 150},
        {"t": 160, "type": "message_sent", "lost": False},
        {"t": 170, "type": "snapshot", "queues": {}, "backlog": 0, "active": 1},
        {"t": 200, "type": "vehicle_finished", "vehicle": 1, "depart_s": 150,
         "travel_s": 50, "delay_s": 0},
        {"t": 300, "type": "run_ended", "active": 1},
    ]
    metrics = compute_metrics(events, warmup_s=100)
    assert metrics["messages_sent"] == 3
    assert metrics["messages_lost"] == 1
    assert metrics["messages_per_vehicle"] == 1.5


def test_gridlock_shows_up_as_a_long_stall():
    events = [
        {"t": 10, "type": "vehicle_spawned", "vehicle": 0, "origin": "T_west_0",
         "depart_s": 10},
        {"t": 60, "type": "vehicle_finished", "vehicle": 0, "depart_s": 10,
         "travel_s": 50, "delay_s": 0},
        {"t": 20, "type": "snapshot", "queues": {}, "backlog": 0, "active": 1},
        {"t": 900, "type": "run_ended", "active": 3},
    ]
    assert compute_metrics(events, warmup_s=0)["longest_stall_s"] == 840


def test_metrics_need_a_complete_log():
    with pytest.raises(ValueError, match="run_ended"):
        compute_metrics([], warmup_s=0)


def test_summary_reports_mean_and_deviation():
    summary = summarise([{"a": 1.0, "b": 5.0}, {"a": 3.0}])
    assert summary == {"a": {"mean": 2.0, "stdev": pytest.approx(2**0.5)}}


def test_fixed_plan_run_writes_a_consistent_log(tmp_path):
    scenario = load_scenario(RUSH_HOUR)
    path = tmp_path / "run" / "events.jsonl"
    metrics = run_fixed_plan(scenario, "equal", seed=1, events_path=path)
    events = read_events(path)
    assert events[0]["type"] == "run_started"
    assert events[-1]["type"] == "run_ended"
    assert events[-1]["t"] == scenario.duration_s
    assert (
        events[-1]["spawned"] == events[-1]["finished"] + events[-1]["active"]
    )
    assert metrics["finished"] > 0
    assert metrics["mean_delay_s"] > 0
