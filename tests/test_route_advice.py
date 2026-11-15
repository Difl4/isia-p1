"""Tests for route advice: detours in the world, the advisor and the vehicle.

The logic of both sides is tested directly, without SPADE. The last test runs
the whole system on a small scenario, in a subprocess.
"""

import json
import random

import pytest

from traffic.agents.advice import AdviceConfig, RouteAdvisor
from traffic.agents.controller import ControllerLogic
from traffic.agents.vehicle import VehicleLogic
from traffic.mas.messages import (
    IncidentConfirmed,
    NeighbourState,
    RouteAdvice,
    VehicleApproaching,
)
from traffic.mas.views import ConnectedVehicles, VehicleView
from traffic.policies.fixed_plan import FixedPlan
from traffic.sim.demand import Trip
from traffic.sim.metrics import compute_metrics
from traffic.sim.network import GridConfig, RoadNetwork
from traffic.sim.world import World

from support import SCENARIOS, run_python

GRID = RoadNetwork(GridConfig(rows=3, cols=3))
NODE = "I_1_1"
FROM_WEST = "I_1_0>I_1_1"
EAST_EXIT = "I_1_1>I_1_2"
NORTH_EXIT = "I_1_1>I_0_1"


# Network and world


def test_route_avoiding_takes_the_shortest_detour():
    route = GRID.route_avoiding("I_1_1", "T_east_1", frozenset({EAST_EXIT}), random.Random(0))
    assert EAST_EXIT not in route
    assert GRID.links[route[0]].source == "I_1_1"
    assert GRID.links[route[-1]].target == "T_east_1"
    # Straight on is 2 links; around the block it is 4.
    assert len(route) == 4


def test_route_avoiding_never_leaves_and_reenters_the_network():
    avoid = frozenset({"I_0_0>I_0_1", "I_0_0>I_1_0"})
    assert GRID.route_avoiding("I_0_0", "T_east_0", avoid, random.Random(0)) is None


def eastbound_world(sink=None) -> World:
    route = GRID.route("T_west_1", "T_east_1", random.Random(0))
    return World(GRID, [Trip(0, 0, route)], initial_phase="EW", sink=sink)


def test_vehicle_can_change_the_rest_of_its_route_and_its_delay_counts_the_detour():
    events = []
    world = eastbound_world(events.append)
    for _ in range(30):
        world.step()
    assert world.vehicle_link(0) == "I_1_0>I_1_1"
    detour = GRID.route_avoiding("I_1_1", "T_east_1", frozenset({EAST_EXIT}), random.Random(0))
    world.reroute(0, detour)
    assert world.vehicle_route_ahead(0) == detour
    plan = FixedPlan(27, 27)
    while world.finished == 0 and world.time < 1000:
        plan.act(world)
        world.step()
    [rerouted] = [e for e in events if e["type"] == "vehicle_rerouted"]
    assert rerouted["extra_links"] == 2
    [finished] = [e for e in events if e["type"] == "vehicle_finished"]
    # Two extra links take 50 s more than the route it set out on.
    assert finished["delay_s"] >= 50


@pytest.mark.parametrize(
    "ahead",
    [
        (),
        ("I_0_1>I_0_2",),
        ("I_1_1>I_0_1", "I_0_1>T_north_1"),
    ],
)
def test_impossible_routes_are_refused(ahead):
    world = eastbound_world()
    with pytest.raises(ValueError):
        world.reroute(0, ahead)
    for _ in range(30):
        world.step()
    with pytest.raises(ValueError):
        world.reroute(0, ahead)


# The advisor


def advisor(**config) -> RouteAdvisor:
    return RouteAdvisor(GRID, NODE, AdviceConfig(**config))


def queues(**values):
    return lambda link: values.get(link)


def test_vehicle_approaching_gets_advice_only_when_there_is_something_to_avoid():
    advice = advisor()
    assert advice.approach("v1", FROM_WEST, 10) == []
    [sent] = advice.update({EAST_EXIT}, queues(), 11)
    assert sent.to == "v1"
    assert sent.payload.avoid_links == (EAST_EXIT,)
    assert sent.payload.reason == "incident"
    [late] = advice.approach("v2", "I_0_1>I_1_1", 12)
    assert late.to == "v2"
    assert advice.update({EAST_EXIT}, queues(), 13) == []


def test_advice_ignores_vehicles_on_other_links_and_forgets_old_ones():
    advice = advisor(listen_s=100)
    assert advice.approach("far", "I_0_0>I_0_1", 0) == []
    advice.approach("v1", FROM_WEST, 0)
    assert advice.update({EAST_EXIT}, queues(), 101) == []


def test_congestion_has_hysteresis():
    advice = advisor(congested_share=0.8, relieved_share=0.6)
    advice.approach("v1", FROM_WEST, 0)
    assert advice.update(set(), queues(**{NORTH_EXIT: 31}), 1) == []
    [sent] = advice.update(set(), queues(**{NORTH_EXIT: 32}), 2)
    assert sent.payload.avoid_links == (NORTH_EXIT,)
    assert sent.payload.reason == "congestion"
    assert advice.update(set(), queues(**{NORTH_EXIT: 25}), 3) == []
    assert advice.avoid == {NORTH_EXIT}
    advice.update(set(), queues(**{NORTH_EXIT: 23}), 4)
    assert advice.avoid == frozenset()


def test_bad_thresholds_are_rejected():
    with pytest.raises(ValueError):
        AdviceConfig(congested_share=0.5, relieved_share=0.7)


def test_controller_advises_against_an_exit_its_neighbour_reports_blocked():
    sensors = {link.id: f"s{i}@l" for i, link in enumerate(GRID.in_links[NODE])}
    neighbours = {link.target: f"ctrl_{link.target}@l" for link in GRID.out_links[NODE]}
    logic = ControllerLogic("ctrl@l", GRID, NODE, sensors, neighbours, FixedPlan(18, 36))
    logic.handle(VehicleApproaching(sim_time=5, link=FROM_WEST), "v1", None, 5)
    announcement = IncidentConfirmed(
        sim_time=6, ttl_s=600, incident_id="i", link=EAST_EXIT, kind="blockage",
        sources=("a", "b"),
    )
    logic.handle(announcement, "ctrl_I_1_2@l", None, 6)
    advice = [m for m in logic.maintain(6) if isinstance(m.payload, RouteAdvice)]
    assert [m.to for m in advice] == ["v1"]
    full = NeighbourState(
        sim_time=7, ttl_s=3, node="I_0_1", phase="NS", mode="adaptive",
        queues={NORTH_EXIT: 38},
    )
    logic.handle(full, "ctrl_I_0_1@l", None, 7)
    [update] = [m for m in logic.maintain(7) if isinstance(m.payload, RouteAdvice)]
    assert set(update.payload.avoid_links) == {EAST_EXIT, NORTH_EXIT}


# The vehicle


def vehicle_on_link(follows: bool, max_detour_links: int = 2):
    world = eastbound_world()
    for _ in range(30):
        world.step()
    view = VehicleView(world, 0)
    logic = VehicleLogic(
        view, lambda link: f"ctrl_{GRID.links[link].target}@l", observe_s=10,
        network=GRID, follows_advice=follows, max_detour_links=max_detour_links,
        rng=random.Random(0),
    )
    return world, logic


def advice(*links, now=30):
    return RouteAdvice(sim_time=now, avoid_links=links, reason="incident")


def test_vehicle_announces_itself_once_per_link():
    world, logic = vehicle_on_link(follows=True)
    [notice] = logic.observe(30)
    assert isinstance(notice.payload, VehicleApproaching)
    assert (notice.to, notice.payload.link) == ("ctrl_I_1_1@l", FROM_WEST)
    assert logic.observe(31) == []


def test_driver_who_follows_advice_takes_the_detour():
    world, logic = vehicle_on_link(follows=True)
    logic.handle(advice(EAST_EXIT), "ctrl_I_1_1@l", 30)
    assert EAST_EXIT not in world.vehicle_route_ahead(0)
    assert logic.reroutes == 1


@pytest.mark.parametrize(
    "follows, max_detour, sender, links",
    [
        (False, 2, "ctrl_I_1_1@l", (EAST_EXIT,)),
        (True, 1, "ctrl_I_1_1@l", (EAST_EXIT,)),
        (True, 2, "stranger@l", (EAST_EXIT,)),
        (True, 2, "ctrl_I_1_1@l", (NORTH_EXIT,)),
    ],
)
def test_vehicle_keeps_its_route_otherwise(follows, max_detour, sender, links):
    world, logic = vehicle_on_link(follows=follows, max_detour_links=max_detour)
    before = world.vehicle_route_ahead(0)
    logic.handle(advice(*links), sender, 30)
    assert world.vehicle_route_ahead(0) == before
    assert logic.reroutes == 0


def test_expired_advice_is_ignored():
    world, logic = vehicle_on_link(follows=True)
    before = world.vehicle_route_ahead(0)
    logic.handle(advice(EAST_EXIT, now=0), "ctrl_I_1_1@l", 100)
    assert world.vehicle_route_ahead(0) == before


def test_vehicle_rejects_messages_it_does_not_understand():
    _, logic = vehicle_on_link(follows=True)
    with pytest.raises(ValueError):
        logic.handle(VehicleApproaching(sim_time=0, link=FROM_WEST), "x", 0)


def test_compliance_must_be_a_share():
    with pytest.raises(ValueError):
        ConnectedVehicles(compliance=1.5)


# Metrics


def test_reroute_metrics_from_known_events():
    events = [
        {"t": 0, "type": "vehicle_spawned", "vehicle": 0, "origin": "T_west_0", "depart_s": 0},
        {"t": 10, "type": "vehicle_rerouted", "vehicle": 0, "link": "a", "extra_links": 2},
        {"t": 20, "type": "vehicle_rerouted", "vehicle": 0, "link": "b", "extra_links": 0},
        {"t": 90, "type": "vehicle_finished", "vehicle": 0, "depart_s": 0,
         "travel_s": 90, "delay_s": 40},
        {"t": 100, "type": "snapshot", "queues": {}, "backlog": 0},
        {"t": 100, "type": "run_ended", "active": 0},
    ]
    metrics = compute_metrics(events, warmup_s=0)
    assert (metrics["rerouted_vehicles"], metrics["reroutes"]) == (1, 2)
    assert metrics["mean_detour_links"] == 1


# Whole run


def test_connected_vehicles_detour_around_a_confirmed_incident(tmp_path):
    data = json.loads((SCENARIOS / "incident.json").read_text(encoding="utf-8"))
    data["grid"].update(rows=3, cols=3)
    data["duration_s"] = 1500
    data["demand"][0]["end_s"] = 1000
    data["incidents"] = [{"link": "I_1_0>I_1_1", "start_s": 400, "work_s": 300}]
    data["units"] = [{"name": "tow_1", "depot": "I_2_2"}]
    data["sensors"]["faulty"] = []
    data["emergency_vehicles"]["vehicles"] = []
    data["connected_vehicles"].update(share=0.5, compliance=1.0)
    path = tmp_path / "advice_small.json"
    path.write_text(json.dumps(data), encoding="utf-8")
    result = run_python(
        "-m", "traffic.experiments.run_agents", str(path), "--policy", "system",
        "--seeds", "1", "--output", str(tmp_path),
    )
    assert result.returncode == 0, result.stderr
    folder = tmp_path / "incident" / "agents_system" / "seed_1"
    events = [json.loads(line) for line in (folder / "events.jsonl").open(encoding="utf-8")]
    metrics = json.loads((folder / "metrics.json").read_text())

    confirmed = min(e["t"] for e in events if e["type"] == "incident_confirmed")
    cleared = min(e["t"] for e in events if e["type"] == "incident_cleared")
    detours = [e for e in events if e["type"] == "vehicle_rerouted"]
    assert metrics["rerouted_vehicles"] > 0
    assert metrics["unfinished"] == 0
    # While the incident lasts, the controller at I_1_0 advises against the
    # blocked link, so vehicles approaching it leave it.
    around = [e for e in detours if confirmed < e["t"] < cleared and e["link"].endswith(">I_1_0")]
    assert around
    sent = [e for e in events if e["type"] == "message_sent"]
    assert any(e["schema"] == "RouteAdvice" for e in sent)
    assert not any(e["schema"] == "NotUnderstood" for e in sent)
