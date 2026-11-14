"""Tests for incidents in the world and for the conventional response."""

import json
import random
from pathlib import Path

import pytest

from traffic.demand import Trip
from traffic.incidents import (
    CentralDispatch,
    ConventionalResponse,
    UnitConfig,
    travel_time_s,
)
from traffic.metrics import compute_metrics
from traffic.network import GridConfig, RoadNetwork
from traffic.scenario import load_scenario
from traffic.world import Incident, World

ROOT = Path(__file__).resolve().parent.parent
INCIDENT = ROOT / "scenarios" / "incident.json"
WEST_IN = "T_west_0>I_0_0"


def eastbound_world(incidents=(), vehicles=30, events=None) -> World:
    """One intersection with green for east-west and a steady eastbound flow."""
    network = RoadNetwork(GridConfig(rows=1, cols=1))
    route = network.route("T_west_0", "T_east_0", random.Random(0))
    trips = [Trip(i, i, route) for i in range(vehicles)]
    sink = events.append if events is not None else None
    return World(network, trips, initial_phase="EW", incidents=incidents, sink=sink)


def run(world: World, until_s: int) -> None:
    while world.time < until_s:
        world.step()


def test_blocked_link_stops_discharging_until_cleared():
    events: list[dict] = []
    world = eastbound_world((Incident(WEST_IN, start_s=0),), events=events)
    run(world, 100)
    assert world.finished == 0
    assert world.queue_length(WEST_IN) > 0
    assert world.blockage(WEST_IN).severity == 1
    assert world.clear_incident(WEST_IN)
    assert world.blockage(WEST_IN) is None
    run(world, 200)
    assert world.finished > 0
    kinds = [event["type"] for event in events if event["type"].startswith("incident")]
    assert kinds == ["incident_started", "incident_cleared"]


def test_blockage_on_an_empty_green_link_lets_nobody_through():
    # The link is empty and on green until the incident, so its discharge
    # credit is full when the blockage starts.
    network = RoadNetwork(GridConfig(rows=1, cols=1))
    route = network.route("T_west_0", "T_east_0", random.Random(0))
    trips = [Trip(i, 150 + i, route) for i in range(3)]
    world = World(
        network, trips, initial_phase="EW", incidents=(Incident(WEST_IN, start_s=100),)
    )
    run(world, 600)
    assert world.departures(WEST_IN) == 0
    assert world.finished == 0


def test_metrics_report_how_long_incidents_last():
    events = [
        {"t": 0, "type": "vehicle_spawned", "vehicle": 0, "origin": "T_west_0",
         "depart_s": 0},
        {"t": 100, "type": "incident_started", "link": "a"},
        {"t": 150, "type": "incident_started", "link": "b"},
        {"t": 400, "type": "incident_cleared", "link": "a"},
        {"t": 450, "type": "snapshot", "queues": {}, "backlog": 0, "active": 1},
        {"t": 500, "type": "vehicle_finished", "vehicle": 0, "depart_s": 0,
         "travel_s": 500, "delay_s": 0},
        {"t": 600, "type": "run_ended"},
    ]
    metrics = compute_metrics(events, warmup_s=0)
    assert metrics["mean_incident_s"] == 300
    assert metrics["uncleared_incidents"] == 1


def test_metrics_report_detection_time_and_false_alarms():
    events = [
        {"t": 0, "type": "vehicle_spawned", "vehicle": 0, "origin": "T_west_0",
         "depart_s": 0},
        {"t": 100, "type": "incident_started", "link": "a"},
        {"t": 130, "type": "incident_confirmed", "link": "a"},
        {"t": 140, "type": "incident_confirmed", "link": "z"},
        {"t": 150, "type": "incident_started", "link": "b"},
        {"t": 300, "type": "incident_cleared", "link": "a"},
        {"t": 400, "type": "incident_cleared", "link": "b"},
        {"t": 410, "type": "snapshot", "queues": {}, "backlog": 0, "active": 1},
        {"t": 500, "type": "vehicle_finished", "vehicle": 0, "depart_s": 0,
         "travel_s": 500, "delay_s": 0},
        {"t": 600, "type": "run_ended"},
    ]
    metrics = compute_metrics(events, warmup_s=0)
    assert metrics["mean_detection_s"] == 30
    assert metrics["false_alarms"] == 1
    assert metrics["undetected_incidents"] == 1


def test_runs_without_incidents_have_no_incident_metrics():
    events = [
        {"t": 0, "type": "vehicle_spawned", "vehicle": 0, "origin": "T_west_0",
         "depart_s": 0},
        {"t": 10, "type": "snapshot", "queues": {}, "backlog": 0, "active": 1},
        {"t": 50, "type": "vehicle_finished", "vehicle": 0, "depart_s": 0,
         "travel_s": 50, "delay_s": 0},
        {"t": 60, "type": "run_ended"},
    ]
    assert "mean_incident_s" not in compute_metrics(events, warmup_s=0)


def test_clearing_a_clear_link_does_nothing():
    world = eastbound_world()
    assert not world.clear_incident(WEST_IN)


def test_partial_blockage_reduces_the_flow():
    finished = {}
    for severity in (None, 0.5):
        incidents = () if severity is None else (Incident(WEST_IN, 0, severity),)
        world = eastbound_world(incidents, vehicles=200)
        run(world, 200)
        finished[severity] = world.finished
    assert finished[0.5] == pytest.approx(finished[None] / 2, abs=3)


def test_incident_starts_at_its_time():
    world = eastbound_world((Incident(WEST_IN, start_s=50),))
    run(world, 50)
    assert world.blockage(WEST_IN) is None
    world.step()
    assert world.blockage(WEST_IN) is not None


@pytest.mark.parametrize(
    "options",
    [{"severity": 0}, {"severity": 1.5}, {"start_s": -1}, {"work_s": 0}],
)
def test_invalid_incidents_are_rejected(options):
    with pytest.raises(ValueError):
        Incident(**{"link": WEST_IN, "start_s": 0, **options})


def test_world_rejects_unknown_links_and_duplicates():
    with pytest.raises(KeyError):
        eastbound_world((Incident("nowhere", 0),))
    with pytest.raises(ValueError):
        eastbound_world((Incident(WEST_IN, 0), Incident(WEST_IN, 500)))


def test_travel_time_follows_the_shortest_route():
    network = RoadNetwork(GridConfig(rows=3, cols=3))
    # From I_0_0 to the start of I_1_1>I_1_2 is two links, plus the link itself.
    assert travel_time_s(network, "I_0_0", "I_1_1>I_1_2") == 3 * 25
    assert travel_time_s(network, "I_1_1", "I_1_1>I_1_2") == 25


def dispatch_world(incidents, units, report_after_s, events):
    world = eastbound_world(incidents, events=events)
    dispatch = CentralDispatch(
        world.network, incidents, units, ConventionalResponse(report_after_s)
    )
    return world, dispatch


def cleared_at(events: list[dict]) -> dict[str, int]:
    return {e["link"]: e["t"] for e in events if e["type"] == "incident_cleared"}


def test_dispatcher_clears_after_report_travel_and_work():
    events: list[dict] = []
    incident = Incident(WEST_IN, start_s=100, work_s=60)
    world, dispatch = dispatch_world(
        (incident,), (UnitConfig("tow", "I_0_0"),), 50, events
    )
    while world.time < 400:
        dispatch.act(world)
        world.step()
    travel = travel_time_s(world.network, "I_0_0", WEST_IN)
    assert cleared_at(events) == {WEST_IN: 100 + 50 + travel + 60}


def test_dispatcher_sends_the_nearest_free_unit_and_queues_the_rest():
    events: list[dict] = []
    north_in = "T_north_0>I_0_0"
    incidents = (Incident(WEST_IN, 0, work_s=100), Incident(north_in, 0, work_s=100))
    units = (UnitConfig("far", "T_east_0"), UnitConfig("near", "T_west_0"))
    world, dispatch = dispatch_world(incidents, units[1:], 0, events)
    while world.time < 1000:
        dispatch.act(world)
        world.step()
    done = cleared_at(events)
    # With one unit, the second incident waits for the first to be cleared.
    assert done[north_in] > done[WEST_IN]

    events.clear()
    world, dispatch = dispatch_world(incidents, units, 0, events)
    while world.time < 1000:
        dispatch.act(world)
        world.step()
    done_two = cleared_at(events)
    assert done_two[WEST_IN] == travel_time_s(world.network, "T_west_0", WEST_IN) + 100
    assert done_two[north_in] < done[north_in]


def test_dispatcher_needs_units_and_known_depots():
    network = RoadNetwork(GridConfig(rows=1, cols=1))
    incident = (Incident(WEST_IN, 0),)
    with pytest.raises(ValueError):
        CentralDispatch(network, incident, (), ConventionalResponse())
    with pytest.raises(ValueError):
        CentralDispatch(network, incident, (UnitConfig("u", "Nowhere"),), ConventionalResponse())


def test_incident_scenario_loads():
    scenario = load_scenario(INCIDENT)
    assert scenario.incidents[0].link == "I_2_1>I_2_2"
    assert {unit.name for unit in scenario.units} == {"tow_1", "tow_2"}
    assert scenario.conventional_response.report_after_s == 600
    assert scenario.sensors.noise_sd == 1


def test_incident_loss_differs_from_incident_only_in_the_loss():
    base = json.loads(INCIDENT.read_text(encoding="utf-8"))
    lossy = json.loads((ROOT / "scenarios" / "incident_loss.json").read_text(encoding="utf-8"))
    assert lossy["network"]["loss"] == 0.05
    for data in (base, lossy):
        for key in ("name", "description"):
            del data[key]
        data["network"].pop("loss")
    assert lossy == base
    assert load_scenario(ROOT / "scenarios" / "incident_loss.json").network.loss == 0.05


@pytest.mark.parametrize(
    "changes",
    [
        {"incidents": [{"link": "I_2_1>I_2_2", "start_s": 99999}]},
        {"units": []},
        {"units": [{"name": "a", "depot": "I_0_0"}, {"name": "a", "depot": "I_4_4"}]},
        {"conventional_response": {"report_after_s": -5}},
    ],
)
def test_inconsistent_incident_scenarios_are_rejected(tmp_path, changes):
    data = json.loads(INCIDENT.read_text(encoding="utf-8"))
    data.update(changes)
    path = tmp_path / "scenario.json"
    path.write_text(json.dumps(data), encoding="utf-8")
    with pytest.raises(ValueError):
        load_scenario(path)
