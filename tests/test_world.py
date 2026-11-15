"""Tests for the network, the demand, the traffic model and the fixed plan."""

import random

import pytest

from traffic.policies.fixed_plan import FixedPlan
from traffic.sim.demand import DemandWindow, Flow, Trip, generate_trips
from traffic.sim.network import GridConfig, RoadNetwork
from traffic.sim.world import SignalConfig, World


def single_intersection(**grid_options) -> RoadNetwork:
    return RoadNetwork(GridConfig(rows=1, cols=1, **grid_options))


def eastbound_trips(network: RoadNetwork, departures: list[int]) -> list[Trip]:
    route = network.route("T_west_0", "T_east_0", random.Random(0))
    return [Trip(i, depart, route) for i, depart in enumerate(departures)]


def run(world: World, steps: int) -> None:
    for _ in range(steps):
        world.step()


def busy_scenario() -> tuple[RoadNetwork, tuple[DemandWindow, ...]]:
    network = RoadNetwork(GridConfig(capacity=8))
    flows = tuple(
        Flow(origin, destination, 800)
        for origin, destination in (("west", "east"), ("north", "south"))
    )
    return network, (DemandWindow(0, 400, flows),)


def test_grid_has_expected_size():
    network = RoadNetwork(GridConfig(rows=4, cols=4))
    assert len(network.intersections) == 16
    # 24 internal roads and 16 terminal roads, each with two directions.
    assert len(network.links) == 80


def test_route_is_connected_and_shortest():
    network = RoadNetwork(GridConfig(rows=4, cols=4))
    route = network.route("T_west_0", "T_east_3", random.Random(1))
    assert network.links[route[0]].source == "T_west_0"
    assert network.links[route[-1]].target == "T_east_3"
    for current, following in zip(route, route[1:]):
        assert network.links[current].target == network.links[following].source
    # Entry, three links east, three links south, exit.
    assert len(route) == 8


def test_vehicle_on_green_travels_at_free_flow():
    network = single_intersection()
    events = []
    world = World(
        network, eastbound_trips(network, [0]), sink=events.append, initial_phase="EW"
    )
    run(world, 60)
    finished = [event for event in events if event["type"] == "vehicle_finished"]
    assert len(finished) == 1
    assert finished[0]["travel_s"] == 50
    assert finished[0]["delay_s"] == 0


def test_world_logs_each_link_a_vehicle_enters():
    network = single_intersection()
    events = []
    world = World(
        network, eastbound_trips(network, [0]), sink=events.append, initial_phase="EW"
    )
    run(world, 60)
    entered = [event for event in events if event["type"] == "vehicle_entered"]
    route = [event for event in events if event["type"] == "vehicle_spawned"][0]["route"]
    assert [event["link"] for event in entered] == route
    assert all(event["vehicle"] == 0 for event in entered)
    # On green, the vehicle leaves each link after its free-flow time.
    free_flow = network.links[route[0]].free_flow_s
    assert entered[1]["t"] - entered[0]["t"] == free_flow


def test_vehicle_waits_on_red():
    network = single_intersection()
    world = World(network, eastbound_trips(network, [0]), initial_phase="NS")
    run(world, 300)
    assert world.finished == 0
    assert world.queue_length("T_west_0>I_0_0") == 1


def test_queue_discharges_at_saturation_flow():
    network = single_intersection(saturation_veh_s=0.5)
    world = World(
        network,
        eastbound_trips(network, [0] * 10),
        SignalConfig(min_green_s=10, clearance_s=3),
        initial_phase="NS",
    )
    run(world, 60)
    entry = "T_west_0>I_0_0"
    assert world.queue_length(entry) == 10

    assert world.request_phase("I_0_0", "EW")
    run(world, 3)
    assert world.queue_length(entry) == 10
    run(world, 6)
    assert world.queue_length(entry) == 7


def test_signal_respects_minimum_green_and_clearance():
    network = single_intersection()
    world = World(network, [], SignalConfig(min_green_s=10, clearance_s=3))
    run(world, 5)
    assert not world.request_phase("I_0_0", "EW")
    assert world.signal("I_0_0").phase == "NS"

    run(world, 5)
    assert world.request_phase("I_0_0", "EW")
    assert not world.request_phase("I_0_0", "NS")
    phases = []
    for _ in range(4):
        world.step()
        phases.append(world.signal("I_0_0").phase)
    assert phases == [None, None, None, "EW"]
    assert world.signal("I_0_0").green_since == 13


def test_full_link_blocks_upstream_intersection():
    network = RoadNetwork(GridConfig(rows=1, cols=2, capacity=3))
    route = network.route("T_west_0", "T_east_0", random.Random(0))
    trips = [Trip(i, 0, route) for i in range(12)]
    world = World(network, trips, initial_phase="EW")
    run(world, 10)
    # The first intersection stays on EW, the second switches away from it.
    assert world.request_phase("I_0_1", "NS")
    run(world, 400)
    middle = "I_0_0>I_0_1"
    assert world.occupancy(middle) == 3
    assert world.occupancy("T_west_0>I_0_0") == 3
    assert world.finished < 12


def test_vehicles_are_conserved_and_capacity_holds():
    network, windows = busy_scenario()
    world = World(network, generate_trips(network, windows, seed=3))
    plan = FixedPlan()
    for _ in range(600):
        plan.act(world)
        world.step()
        occupancies = [world.occupancy(link_id) for link_id in network.links]
        assert all(
            occupancy <= network.links[link_id].capacity
            for link_id, occupancy in zip(network.links, occupancies)
        )
        assert world.active == sum(occupancies) + world.backlog()
    assert world.finished > 0


def run_events(seed: int, plan: FixedPlan) -> list[dict]:
    network, windows = busy_scenario()
    events = []
    world = World(network, generate_trips(network, windows, seed), sink=events.append)
    for _ in range(600):
        plan.act(world)
        world.step()
    return events


def test_same_seed_reproduces_the_run():
    assert run_events(1, FixedPlan()) == run_events(1, FixedPlan())
    assert run_events(1, FixedPlan()) != run_events(2, FixedPlan())


def test_demand_does_not_depend_on_the_policy():
    def spawned(events):
        return [event for event in events if event["type"] == "vehicle_spawned"]

    first = run_events(1, FixedPlan(ns_green_s=27, ew_green_s=27))
    second = run_events(1, FixedPlan(ns_green_s=15, ew_green_s=45))
    assert first != second
    # Backlog never delays the release of a trip, only its entry to the network.
    assert spawned(first) == spawned(second)


def test_arrival_rate_matches_the_flow():
    network = RoadNetwork(GridConfig(rows=1, cols=1))
    window = DemandWindow(0, 36_000, (Flow("west", "east", 360),))
    trips = generate_trips(network, (window,), seed=5)
    assert len(trips) == pytest.approx(3600, rel=0.05)
    assert [trip.depart_s for trip in trips] == sorted(trip.depart_s for trip in trips)
