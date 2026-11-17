"""Networks of real streets: maps read from a file instead of the grid."""

import json
import random

import pytest

from traffic.experiments.run_baseline import reference_policies, run_policy
from traffic.sim.demand import DemandWindow, Flow, generate_trips
from traffic.sim.network import GridConfig, MapConfig, MapLink, MapNode, RoadNetwork
from traffic.sim.scenario import load_scenario
from traffic.sim.world import World

from support import SCENARIOS


def small_map(**overrides) -> MapConfig:
    """Two junctions joined by a short and a long way, and three terminals.

    A>B is short but has one lane; A>C>B is longer. T_out is only an exit.
    """
    nodes = (
        MapNode("A", 0, 0), MapNode("B", 400, 0), MapNode("C", 200, 300),
        MapNode("T_west", -200, 0), MapNode("T_east", 600, 0), MapNode("T_out", 200, 500),
    )
    links = (
        MapLink("T_west", "A", "NS", 200),
        MapLink("A", "T_west", "NS", 200),
        MapLink("A", "B", "NS", 400, lanes=1),
        MapLink("A", "C", "EW", 360, lanes=2),
        MapLink("C", "B", "EW", 360, lanes=2),
        MapLink("B", "A", "NS", 400),
        MapLink("B", "T_east", "NS", 200),
        MapLink("T_east", "B", "NS", 200),
        MapLink("C", "T_out", "NS", 200),
    )
    return MapConfig(
        name="small",
        nodes=nodes,
        links=overrides.get("links", links),
        gates=overrides.get("gates", {"poente": ("T_west",), "nascente": ("T_east", "T_out")}),
    )


def test_link_parameters_come_from_length_lanes_and_speed():
    network = RoadNetwork(small_map())
    link = network.links["A>C"]
    assert link.free_flow_s == 26  # 360 m at 50 km/h
    assert link.capacity == 96  # 360 m x 2 lanes / 7.5 m
    assert link.saturation_veh_s == 1.0


def test_routes_take_the_fastest_way_not_the_one_with_fewest_links():
    slow = small_map(links=small_map().links[:2] + (
        MapLink("A", "B", "NS", 1200),
        MapLink("A", "C", "EW", 300),
        MapLink("C", "B", "EW", 300),
    ) + small_map().links[5:])
    network = RoadNetwork(slow)
    assert network.route("T_west", "T_east", random.Random(0)) == (
        "T_west>A", "A>C", "C>B", "B>T_east",
    )
    assert network.travel_s("A", "B") == network.free_flow_time(("A>C", "C>B"))
    assert network.hops("A", "B") == 1


def test_one_way_streets_leave_some_pairs_without_a_route():
    network = RoadNetwork(small_map())
    assert network.can_reach("T_west", "T_out")
    assert not network.can_reach("T_out", "T_west")


def test_demand_skips_exit_only_terminals_and_unreachable_destinations():
    network = RoadNetwork(small_map())
    window = DemandWindow(0, 600, (
        Flow("nascente", "poente", 600), Flow("poente", "nascente", 600),
    ))
    trips = generate_trips(network, (window,), seed=3)
    origins = {network.links[trip.route[0]].source for trip in trips}
    destinations = {network.links[trip.route[-1]].target for trip in trips}
    assert origins == {"T_west", "T_east"}
    assert destinations == {"T_west", "T_east", "T_out"}


def test_a_junction_with_one_phase_group_still_runs():
    network = RoadNetwork(small_map())
    assert {link.axis for link in network.in_links["C"]} == {"EW"}
    trips = generate_trips(
        network, (DemandWindow(0, 300, (Flow("poente", "nascente", 900),)),), seed=1
    )
    world = World(network, trips)
    for _ in range(300):
        if world.time % 30 == 0:
            for node in network.intersections:
                world.request_phase(node, "EW" if world.time % 60 else "NS")
        world.step()
    assert world.finished > 0


@pytest.mark.parametrize(
    "change, message",
    [
        ({"links": (MapLink("A", "Z", "NS", 10),)}, "unknown node"),
        ({"links": (MapLink("T_west", "T_east", "NS", 10),)}, "two terminals"),
        ({"gates": {"north": ("T_west",)}}, "side of the grid"),
        ({"gates": {"poente": ("A",)}}, "not a terminal"),
    ],
)
def test_inconsistent_maps_are_rejected(change, message):
    with pytest.raises(ValueError, match=message):
        small_map(**change)


def test_a_map_link_needs_a_known_phase_group():
    with pytest.raises(ValueError):
        MapLink("A", "B", "N", 100)


def test_the_grid_gates_are_its_sides():
    grid = RoadNetwork(GridConfig(rows=2, cols=3))
    assert grid.gates == ("north", "south", "west", "east")
    assert not grid.is_map
    assert grid.positions["I_1_2"] == (2, 1)
    assert grid.positions["T_north_0"] == (0, -1)


BOAVISTA = SCENARIOS / "boavista_rush.json"


def test_the_boavista_map_is_consistent():
    data = json.loads((SCENARIOS / "maps" / "boavista.json").read_text(encoding="utf-8"))
    assert "OpenStreetMap" in data["source"]
    network = RoadNetwork(load_scenario(BOAVISTA).grid)
    assert network.is_map
    assert len(network.intersections) >= 16
    # Every entry reaches every exit of the main streets.
    entries = [t for g in network.gates for t in network.terminals(g) if network.out_links[t]]
    exits = [t for g in network.gates if g != "local" for t in network.terminals(g) if network.in_links[t]]
    for entry in entries:
        for exit_ in exits:
            assert entry == exit_ or network.can_reach(entry, exit_)


def test_the_boavista_references_run_to_the_end(tmp_path):
    scenario = load_scenario(BOAVISTA)
    policy = reference_policies(scenario)["max_pressure_perfect"]
    metrics = run_policy(scenario, policy, "max_pressure_perfect", 1, tmp_path / "events.jsonl")
    assert metrics["unfinished"] == 0
    assert metrics["mean_delay_s"] < 120
