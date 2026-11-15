"""Tests for emergency vehicles and their green corridors.

The world and the protocol logic of both sides are tested directly, without
SPADE. The last test runs the whole system on a small scenario, in a
subprocess, with and without corridors.
"""

import json
import random
from pathlib import Path

import pytest

from traffic.agents.controller import ControllerLogic
from traffic.agents.corridors import CorridorConfig, CorridorManager
from traffic.agents.emergency import EmergencyLogic, RequestConfig
from traffic.mas.messages import (
    CorridorCancel,
    CorridorCancelled,
    CorridorDone,
    CorridorFailed,
    CorridorGranted,
    CorridorRefused,
    CorridorRequest,
    SensorReading,
)
from traffic.mas.views import EmergencyView
from traffic.policies.fixed_plan import FixedPlan
from traffic.sim.demand import (
    EmergencyConfig,
    EmergencyTrip,
    EmergencyVehicle,
    Trip,
    emergency_trips,
)
from traffic.sim.metrics import compute_metrics
from traffic.sim.network import GridConfig, RoadNetwork
from traffic.sim.scenario import load_scenario
from traffic.sim.world import EmergencyCrossing, SignalView, World

from support import SCENARIOS, run_python

WEST_IN = "T_west_0>I_0_0"
NORTH_IN = "T_north_0>I_0_0"
NODE = "I_0_0"
VEHICLE_JID = "amb@localhost"
CONTROLLER_JID = "ctrl@localhost"


def single_intersection() -> RoadNetwork:
    return RoadNetwork(GridConfig(rows=1, cols=1))


def ambulance(network: RoadNetwork, depart_s: int = 0, name: str = "amb") -> EmergencyTrip:
    route = network.route("T_west_0", "T_east_0", random.Random(0))
    return EmergencyTrip(name, depart_s, route)


def run_until(world: World, second: int) -> None:
    while world.time < second:
        world.step()


def finished(events: list[dict]) -> dict:
    [event] = [e for e in events if e["type"] == "emergency_finished"]
    return event


# The world


def test_emergency_vehicle_on_green_travels_at_free_flow():
    network = single_intersection()
    events = []
    world = World(
        network, [], sink=events.append, initial_phase="EW",
        emergencies=(ambulance(network),),
    )
    run_until(world, 80)
    event = finished(events)
    assert (event["travel_s"], event["delay_s"], event["red_crossings"]) == (50, 0, 0)
    assert world.emergency_finished("amb")


def test_emergency_vehicle_crosses_a_red_light_after_waiting():
    network = single_intersection()
    events = []
    world = World(
        network, [], sink=events.append, initial_phase="NS",
        emergencies=(ambulance(network),), red_crossing_s=15,
    )
    run_until(world, 100)
    event = finished(events)
    assert event["delay_s"] == event["red_wait_s"] == 15
    assert event["red_crossings"] == 1
    [crossing] = world.emergency_crossings(NODE, 0)
    assert crossing == EmergencyCrossing(t=40, vehicle="amb", link=WEST_IN)


def test_emergency_vehicle_drives_past_the_queue_and_does_not_count_in_it():
    network = single_intersection()
    route = network.route("T_west_0", "T_east_0", random.Random(0))
    trips = [Trip(i, 0, route) for i in range(30)]
    world = World(
        network, trips, initial_phase="NS",
        emergencies=(ambulance(network, depart_s=60),), red_crossing_s=10**6,
    )
    run_until(world, 70)
    assert world.emergency_link("amb") == WEST_IN
    assert world.emergency_stop_line_at("amb") == 85
    assert world.queue_length(WEST_IN) > 20
    assert world.occupancy(WEST_IN) == 30
    world.request_phase(NODE, "EW")
    run_until(world, 90)
    # Green from second 73: the ambulance crosses as it reaches the stop line,
    # ahead of the vehicles still queued.
    assert world.emergency_crossings(NODE, 0)[0].t == 85
    assert world.queue_length(WEST_IN) > 0


def test_emergency_vehicle_is_not_held_by_a_blockage():
    from traffic.sim.world import Incident

    network = single_intersection()
    events = []
    world = World(
        network, [], sink=events.append, initial_phase="EW",
        incidents=(Incident(WEST_IN, 0),), emergencies=(ambulance(network),),
    )
    run_until(world, 80)
    assert finished(events)["delay_s"] == 0


def test_emergency_trips_are_checked():
    network = single_intersection()
    with pytest.raises(ValueError):
        World(network, [], emergencies=(ambulance(network), ambulance(network)))
    with pytest.raises(KeyError):
        World(network, [], emergencies=(EmergencyTrip("amb", 0, ("nowhere",)),))
    with pytest.raises(ValueError):
        World(network, [], red_crossing_s=-1)


def test_urgency_is_checked_and_reaches_the_trip():
    with pytest.raises(ValueError):
        EmergencyVehicle("a", "T_west_0", "T_east_0", 0, urgency=4)
    with pytest.raises(ValueError):
        EmergencyConfig(priority_credits=-1)
    config = EmergencyConfig(vehicles=(EmergencyVehicle("a", "T_west_0", "T_east_0", 0, 3),))
    [trip] = emergency_trips(single_intersection(), config)
    assert trip.urgency == 3


def test_emergency_routes_depend_only_on_the_name():
    network = RoadNetwork(GridConfig(rows=3, cols=3))
    config = EmergencyConfig(vehicles=(
        EmergencyVehicle("b", "T_north_0", "T_south_2", 50),
        EmergencyVehicle("a", "T_west_0", "T_east_2", 10),
    ))
    trips = emergency_trips(network, config)
    assert [trip.name for trip in trips] == ["a", "b"]
    assert trips == emergency_trips(network, config)
    assert network.links[trips[0].route[0]].source == "T_west_0"
    assert network.links[trips[0].route[-1]].target == "T_east_2"
    with pytest.raises(ValueError):
        emergency_trips(network, EmergencyConfig(vehicles=(
            EmergencyVehicle("c", "I_0_0", "T_east_2", 0),
        )))


def test_scenario_rejects_emergency_vehicles_it_cannot_route(tmp_path):
    data = json.loads((SCENARIOS / "incident.json").read_text(encoding="utf-8"))
    data["emergency_vehicles"]["vehicles"][0]["origin"] = "T_west_9"
    path = tmp_path / "bad.json"
    path.write_text(json.dumps(data), encoding="utf-8")
    with pytest.raises(ValueError):
        load_scenario(path)


# The controller's side: CorridorManager


def request(
    eta_s: int, now: int = 0, link: str = WEST_IN, vehicle: str = "amb", bid: int = 0
):
    return CorridorRequest(
        sim_time=now, vehicle=vehicle, from_link=link, eta_s=eta_s, bid=bid
    )


def manager(log: list | None = None, auction: bool = True) -> CorridorManager:
    def record(kind: str, **fields) -> None:
        if log is not None:
            log.append(kind)

    config = CorridorConfig(lead_s=5, hold_s=15, grace_s=30, auction=auction)
    return CorridorManager(single_intersection(), NODE, config, log=record)


def test_granted_corridor_holds_then_forces_the_phase_until_the_vehicle_crosses():
    log = []
    corridors = manager(log)
    [reply] = corridors.handle(request(eta_s=100), VEHICLE_JID, "c1", 0)
    assert isinstance(reply.payload, CorridorGranted)
    assert (reply.to, reply.thread, reply.payload.green_at) == (VEHICLE_JID, "c1", 100)
    assert corridors.priority(79) is None
    assert corridors.priority(80) == ("EW", False)
    assert corridors.priority(95) == ("EW", True)
    crossing = EmergencyCrossing(t=100, vehicle="amb", link=WEST_IN)
    [done] = corridors.observe([crossing], 101)
    assert isinstance(done.payload, CorridorDone) and done.thread == "c1"
    assert corridors.priority(101) is None
    assert corridors.open_corridors() == ()
    assert log == ["corridor_granted", "corridor_done"]


def test_request_for_another_intersection_is_refused():
    corridors = manager()
    [reply] = corridors.handle(request(100, link="I_0_0>T_east_0"), VEHICLE_JID, "c1", 0)
    assert isinstance(reply.payload, CorridorRefused)


def test_without_auction_crossing_corridors_that_overlap_are_refused():
    corridors = manager(auction=False)
    corridors.handle(request(100, bid=1), VEHICLE_JID, "c1", 0)
    [crossing] = corridors.handle(
        request(110, link=NORTH_IN, vehicle="b", bid=3), "b@l", "c2", 0
    )
    assert isinstance(crossing.payload, CorridorRefused)
    assert crossing.payload.reason == "conflicting corridor"
    [same_axis] = corridors.handle(request(110, link="T_east_0>I_0_0", vehicle="c"), "c@l", "c3", 0)
    assert isinstance(same_axis.payload, CorridorGranted)
    [later] = corridors.handle(request(300, link=NORTH_IN, vehicle="d"), "d@l", "c4", 0)
    assert isinstance(later.payload, CorridorGranted)


# The priority auction (lead_s = 5: the second group waits until 5 s after the first)


def auction_log() -> tuple[list, CorridorManager]:
    events = []

    def record(kind: str, **fields) -> None:
        events.append((kind, fields))

    config = CorridorConfig(lead_s=5, hold_s=15, grace_s=30)
    return events, CorridorManager(single_intersection(), NODE, config, log=record)


def auctions(events: list) -> list[dict]:
    return [fields for kind, fields in events if kind == "corridor_auction"]


def test_arrivals_far_enough_apart_keep_their_order_whatever_the_bids():
    events, corridors = auction_log()
    corridors.handle(request(100, bid=1), VEHICLE_JID, "c1", 0)
    [reply] = corridors.handle(request(105, link=NORTH_IN, vehicle="b", bid=3), "b@l", "c2", 0)
    # Nobody is refused: b keeps a corridor and goes second, without delay.
    assert isinstance(reply.payload, CorridorGranted)
    assert corridors.open_corridors() == ("amb", "b")
    [auction] = auctions(events)
    assert auction["order"] == ["amb", "b"]
    assert auction["delays"] == {"b": 0, "amb": 0}
    assert auction["prices"] == {"b": 0, "amb": 0}
    assert corridors.priority(95) == ("EW", True)


def test_more_urgent_vehicle_arriving_together_goes_first_and_pays_the_delay_it_imposes():
    events, corridors = auction_log()
    corridors.handle(request(100, bid=1), VEHICLE_JID, "c1", 0)
    [reply] = corridors.handle(request(101, link=NORTH_IN, vehicle="b", bid=3), "b@l", "c2", 0)
    assert reply.payload.green_at == 101
    [auction] = auctions(events)
    # amb first: b waits 4 s, cost 3 * 4 = 12. b first: amb waits 6 s, cost 1 * 6 = 6.
    assert auction["order"] == ["b", "amb"]
    assert auction["delays"] == {"b": 0, "amb": 6}
    assert auction["prices"] == {"b": 6, "amb": 0}
    # The controller serves b first although amb is expected a second earlier.
    assert corridors.priority(96) == ("NS", True)
    [done] = corridors.observe([EmergencyCrossing(t=101, vehicle="b", link=NORTH_IN)], 102)
    assert done.payload.price == 6
    assert corridors.priority(102) == ("EW", True)
    [done] = corridors.observe([EmergencyCrossing(t=107, vehicle="amb", link=WEST_IN)], 108)
    assert done.payload.price == 0


def test_a_tie_keeps_the_corridor_granted_first():
    events, corridors = auction_log()
    corridors.handle(request(100, bid=2), VEHICLE_JID, "c1", 0)
    [reply] = corridors.handle(request(100, link=NORTH_IN, vehicle="b", bid=2), "b@l", "c2", 0)
    [auction] = auctions(events)
    # Either order delays one of them 5 s, at 2 a second: amb was granted first.
    assert auction["order"] == ["amb", "b"]
    assert reply.payload.green_at == 105
    assert auction["prices"] == {"b": 0, "amb": 10}


def test_the_order_of_arrival_wins_when_the_bids_are_equal():
    events, corridors = auction_log()
    corridors.handle(request(101, bid=2), VEHICLE_JID, "c1", 0)
    corridors.handle(request(100, link=NORTH_IN, vehicle="b", bid=2), "b@l", "c2", 0)
    [auction] = auctions(events)
    # amb first delays b 6 s; b first delays amb only 4 s.
    assert auction["order"] == ["b", "amb"]
    assert auction["prices"] == {"b": 8, "amb": 0}


def test_a_newcomer_must_be_worth_more_than_all_the_corridors_it_would_delay():
    events, corridors = auction_log()
    corridors.handle(request(100, bid=2), VEHICLE_JID, "c1", 0)
    corridors.handle(request(101, link="T_east_0>I_0_0", vehicle="e", bid=2), "e@l", "c2", 0)
    corridors.handle(request(101, link=NORTH_IN, vehicle="b", bid=3), "b@l", "c3", 0)
    [auction] = auctions(events)
    # Defenders first: b waits 5 s, 15. b first: amb waits 6 s and e 5 s, 22.
    assert auction["order"] == ["amb", "e", "b"]
    # Clarke: without amb, b would go first and delay e 5 s (10 instead of 15),
    # so amb pays 5; without e, either order costs 12, so e pays 15 - 12 = 3.
    assert auction["prices"] == {"b": 0, "amb": 5, "e": 3}


def test_vehicle_without_credits_bids_nothing_and_waits():
    events, corridors = auction_log()
    corridors.handle(request(101, bid=0), VEHICLE_JID, "c1", 0)
    corridors.handle(request(100, link=NORTH_IN, vehicle="b", bid=1), "b@l", "c2", 0)
    [auction] = auctions(events)
    assert auction["order"] == ["b", "amb"]
    assert auction["prices"] == {"b": 0, "amb": 0}


def test_repeated_request_gets_the_same_answer_once():
    corridors = manager()
    [first] = corridors.handle(request(100), VEHICLE_JID, "c1", 0)
    [again] = corridors.handle(request(100), VEHICLE_JID, "c1", 3)
    assert again == first
    assert corridors.open_corridors() == ("amb",)
    assert corridors.handle(request(100), "intruder@l", "c1", 3) == []


def test_unused_corridor_is_released_with_a_failure():
    corridors = manager()
    corridors.handle(request(100), VEHICLE_JID, "c1", 0)
    assert corridors.maintain(130) == []
    [failure] = corridors.maintain(131)
    assert isinstance(failure.payload, CorridorFailed)
    assert corridors.priority(131) is None


def test_cancel_releases_the_corridor():
    corridors = manager()
    corridors.handle(request(100), VEHICLE_JID, "c1", 0)
    cancel = CorridorCancel(sim_time=10, vehicle="amb")
    assert corridors.handle(cancel, "intruder@l", "c1", 10) == []
    [reply] = corridors.handle(cancel, VEHICLE_JID, "c1", 10)
    assert isinstance(reply.payload, CorridorCancelled)
    assert corridors.priority(99) is None


# The corridor inside the controller


TWO_BY_ONE = RoadNetwork(GridConfig(rows=1, cols=2))
ENTERING = [link.id for link in TWO_BY_ONE.in_links[NODE]]
SENSORS = {link: f"sens{i}@localhost" for i, link in enumerate(ENTERING)}


def adaptive_controller(queues: dict[str, int], now: int) -> ControllerLogic:
    logic = ControllerLogic(
        CONTROLLER_JID, TWO_BY_ONE, NODE, SENSORS, {"I_0_1": "east@localhost"},
        FixedPlan(18, 36),
    )
    threads = {item.payload.links[0]: item.thread for item in logic.start(0)}
    for link in ENTERING:
        reading = SensorReading(
            sim_time=now, link=link, queue=queues.get(link, 0), occupancy=0,
            confidence=1, ttl_s=3,
        )
        logic.handle(reading, SENSORS[link], threads[link], now)
    return logic


def test_corridor_prevails_over_max_pressure():
    busy_north = {NORTH_IN: 10, "T_south_0>I_0_0": 10}
    ew_green = SignalView(phase="EW", green_since=0)
    logic = adaptive_controller(busy_north, now=82)
    assert logic.decide(ew_green, 82) == "NS"
    logic.handle(request(eta_s=100), VEHICLE_JID, "c1", 82)
    assert logic.decide(ew_green, 82) is None

    logic = adaptive_controller(busy_north, now=96)
    ns_green = SignalView(phase="NS", green_since=90)
    assert logic.decide(ns_green, 96) is None
    logic.handle(request(eta_s=100), VEHICLE_JID, "c1", 96)
    assert logic.decide(ns_green, 96) == "EW"
    assert logic.decide(SignalView(phase=None, green_since=0), 97) is None


def test_corridor_prevails_over_the_fixed_plan_too():
    logic = ControllerLogic(
        CONTROLLER_JID, TWO_BY_ONE, NODE, SENSORS, {"I_0_1": "east@localhost"},
        FixedPlan(18, 36),
    )
    ns_green = SignalView(phase="NS", green_since=90)
    assert logic.decide(ns_green, 96) is None
    logic.handle(request(eta_s=100), VEHICLE_JID, "c1", 90)
    assert logic.decide(ns_green, 96) == "EW"
    [done] = logic.observe_crossings((EmergencyCrossing(100, "amb", WEST_IN),), 101)
    assert isinstance(done.payload, CorridorDone)


# The vehicle's side: EmergencyLogic


class FakeView:
    def __init__(self) -> None:
        self.vehicle = "amb"
        self.link = None
        self.stop_line_at = None
        self.finished = False


def vehicle(urgency: int = 1, credits: int = 0, **config) -> tuple[EmergencyLogic, FakeView]:
    view = FakeView()
    logic = EmergencyLogic(
        VEHICLE_JID, view, single_intersection(), lambda node: f"ctrl_{node}@l",
        RequestConfig(**config), urgency=urgency, credits=credits,
    )
    return logic, view


def test_vehicle_asks_the_next_intersection_once_per_link():
    logic, view = vehicle()
    assert logic.drive(0) == []
    view.link, view.stop_line_at = WEST_IN, 25
    [sent] = logic.drive(1)
    assert sent.to == "ctrl_I_0_0@l"
    assert (sent.payload.from_link, sent.payload.eta_s, sent.payload.vehicle) == (WEST_IN, 25, "amb")
    assert logic.drive(2) == []
    view.link, view.stop_line_at = "I_0_0>T_east_0", 50
    assert logic.drive(26) == []


def test_unanswered_request_is_repeated_then_given_up():
    logic, view = vehicle(reply_timeout_s=3, max_retries=2)
    view.link, view.stop_line_at = WEST_IN, 25
    [first] = logic.drive(1)
    assert logic.drive(4) == []
    [second] = logic.drive(5)
    [third] = logic.drive(9)
    assert first == second == third
    assert logic.drive(13) == []
    assert logic.status(WEST_IN) == "gave_up"


def test_vehicle_follows_the_answers():
    logic, view = vehicle()
    view.link, view.stop_line_at = WEST_IN, 25
    [sent] = logic.drive(1)
    granted = CorridorGranted(sim_time=2, vehicle="amb", green_at=25)
    assert logic.handle(granted, "stranger@l", sent.thread, 2) == []
    assert logic.status(WEST_IN) == "pending"
    logic.handle(granted, sent.to, sent.thread, 2)
    assert logic.status(WEST_IN) == "granted"
    assert logic.drive(10) == []
    logic.handle(CorridorDone(sim_time=26, vehicle="amb"), sent.to, sent.thread, 26)
    assert logic.status(WEST_IN) == "done"


def test_failed_corridor_is_asked_again_once_while_still_needed():
    logic, view = vehicle(max_requests=2)
    view.link, view.stop_line_at = WEST_IN, 25
    [sent] = logic.drive(1)
    failure = CorridorFailed(sim_time=60, vehicle="amb", reason="late")
    [again] = logic.handle(failure, sent.to, sent.thread, 60)
    assert again.thread != sent.thread
    assert logic.handle(failure, again.to, again.thread, 100) == []


def test_vehicle_bids_its_urgency_while_it_has_credits():
    logic, view = vehicle(urgency=3, credits=10)
    view.link, view.stop_line_at = WEST_IN, 25
    [sent] = logic.drive(1)
    assert sent.payload.bid == 3
    done = CorridorDone(sim_time=26, vehicle="amb", price=12)
    logic.handle(done, sent.to, sent.thread, 26)
    logic.handle(done, sent.to, sent.thread, 27)  # a duplicate is not charged twice
    assert logic.credits == 0
    assert logic.bid() == 0


def test_vehicle_rejects_messages_outside_its_protocol():
    logic, _ = vehicle()
    with pytest.raises(ValueError):
        logic.handle(request(10), "x", "t", 0)


def test_emergency_view_shows_only_the_vehicle_itself():
    network = single_intersection()
    world = World(network, [], initial_phase="EW", emergencies=(ambulance(network, 5),))
    view = EmergencyView(world, "amb")
    assert (view.link, view.stop_line_at, view.finished) == (None, None, False)
    run_until(world, 6)
    assert (view.link, view.stop_line_at) == (WEST_IN, 30)
    run_until(world, 60)
    assert view.finished and view.link is None


# Metrics


def test_emergency_metrics_from_known_events():
    events = [
        {"t": 0, "type": "vehicle_spawned", "vehicle": 0, "origin": "T_west_0", "depart_s": 0},
        {"t": 50, "type": "vehicle_finished", "vehicle": 0, "depart_s": 0,
         "travel_s": 50, "delay_s": 0},
        {"t": 0, "type": "emergency_spawned", "vehicle": "a"},
        {"t": 0, "type": "emergency_spawned", "vehicle": "b"},
        {"t": 0, "type": "emergency_spawned", "vehicle": "c"},
        {"t": 1, "type": "corridor_granted"},
        {"t": 2, "type": "corridor_refused"},
        {"t": 3, "type": "corridor_auction"},
        {"t": 60, "type": "emergency_finished", "vehicle": "a", "travel_s": 60,
         "delay_s": 10, "red_wait_s": 10, "red_crossings": 1, "urgency": 3},
        {"t": 90, "type": "emergency_finished", "vehicle": "b", "travel_s": 80,
         "delay_s": 30, "red_wait_s": 30, "red_crossings": 2, "urgency": 1},
        {"t": 100, "type": "snapshot", "queues": {}, "backlog": 0},
        {"t": 100, "type": "run_ended", "active": 0},
    ]
    metrics = compute_metrics(events, warmup_s=0)
    assert metrics["finished"] == 1
    assert metrics["emergency_unfinished"] == 1
    assert metrics["mean_emergency_delay_s"] == 20
    assert metrics["max_emergency_delay_s"] == 30
    assert metrics["mean_emergency_red_crossings"] == 1.5
    assert (metrics["corridors_granted"], metrics["corridors_refused"]) == (1, 1)
    assert metrics["corridors_failed"] == 0
    assert metrics["corridor_auctions"] == 1
    assert metrics["weighted_emergency_delay_s"] == (3 * 10 + 1 * 30) / 4
    assert (metrics["mean_emergency_delay_u3_s"], metrics["mean_emergency_delay_u1_s"]) == (10, 30)


# Whole runs


def small_emergency_scenario(tmp_path: Path, urgency: dict[str, int] | None = None) -> Path:
    data = json.loads((SCENARIOS / "incident.json").read_text(encoding="utf-8"))
    data["grid"].update(rows=3, cols=3)
    data["duration_s"] = 1200
    data["demand"][0]["end_s"] = 900
    data["incidents"] = [{"link": "I_1_0>I_1_1", "start_s": 400, "work_s": 120}]
    data["units"] = [{"name": "tow_1", "depot": "I_0_0"}]
    data["sensors"]["faulty"] = []
    data["emergency_vehicles"]["vehicles"] = [
        {"name": "a", "origin": "T_west_1", "destination": "T_east_1", "depart_s": 350},
        {"name": "b", "origin": "T_north_1", "destination": "T_south_1", "depart_s": 360},
        {"name": "c", "origin": "T_north_0", "destination": "T_south_2", "depart_s": 600},
    ]
    for item in data["emergency_vehicles"]["vehicles"]:
        item["urgency"] = (urgency or {}).get(item["name"], 1)
    path = tmp_path / "emergency_small.json"
    path.write_text(json.dumps(data), encoding="utf-8")
    return path


def run_policy(tmp_path: Path, scenario: Path, policy: str) -> tuple[list[dict], dict]:
    result = run_python(
        "-m", "traffic.experiments.run_agents", str(scenario), "--policy", policy,
        "--seeds", "1", "--output", str(tmp_path),
    )
    assert result.returncode == 0, result.stderr
    folder = tmp_path / "incident" / f"agents_{policy.replace(':', '_')}" / "seed_1"
    events = [json.loads(line) for line in (folder / "events.jsonl").open(encoding="utf-8")]
    return events, json.loads((folder / "metrics.json").read_text())


def test_corridors_spare_the_emergency_vehicles_the_red_lights(tmp_path):
    scenario = small_emergency_scenario(tmp_path)
    events, metrics = run_policy(tmp_path, scenario, "system")
    _, without = run_policy(tmp_path, scenario, "system:nocorridor")

    assert metrics["emergency_unfinished"] == without["emergency_unfinished"] == 0
    assert metrics["corridors_granted"] > 0
    assert metrics["corridors_failed"] == 0
    granted = metrics["corridors_granted"]
    done = sum(1 for e in events if e["type"] == "corridor_done")
    assert done == granted
    crossed = [e for e in events if e["type"] == "emergency_crossed"]
    # a and b cross I_1_1 within seconds of each other, on crossing axes, so a
    # priority auction orders them there and one may wait; every other
    # crossing is on green.
    assert (metrics["corridors_refused"], metrics["corridor_auctions"]) == (0, 1)
    assert sum(e["on_red"] for e in crossed) <= 1
    assert metrics["mean_emergency_delay_s"] < without["mean_emergency_delay_s"]
    schemas = {e["schema"] for e in events if e["type"] == "message_sent"}
    assert "NotUnderstood" not in schemas
    assert {"CorridorRequest", "CorridorGranted", "CorridorDone"} <= schemas


def crossed_on_red(events: list[dict], vehicle: str, node: str) -> bool:
    [crossing] = [
        e for e in events
        if e["type"] == "emergency_crossed" and e["vehicle"] == vehicle and e["node"] == node
    ]
    return crossing["on_red"]


def test_priority_auction_orders_the_crossing_and_nobody_is_refused(tmp_path):
    # a and b meet at I_1_1 on crossing axes; b's call is more urgent.
    scenario = small_emergency_scenario(tmp_path, urgency={"a": 1, "b": 3})
    events, metrics = run_policy(tmp_path, scenario, "system")
    _, fcfs = run_policy(tmp_path, scenario, "system:fcfs")

    assert (metrics["corridor_auctions"], metrics["corridors_refused"]) == (1, 0)
    [auction] = [e for e in events if e["type"] == "corridor_auction"]
    assert auction["node"] == "I_1_1" and auction["bids"] == {"b": 3, "a": 1}
    first = auction["order"][0]
    assert not crossed_on_red(events, first, "I_1_1")
    [done] = [
        e for e in events
        if e["type"] == "corridor_done" and e["vehicle"] == first and e["node"] == "I_1_1"
    ]
    assert done["price"] == auction["prices"][first]
    assert metrics["corridors_failed"] == 0
    assert metrics["corridors_granted"] == sum(1 for e in events if e["type"] == "corridor_done")

    assert (fcfs["corridors_refused"], fcfs["corridor_auctions"]) == (1, 0)
    assert metrics["weighted_emergency_delay_s"] <= fcfs["weighted_emergency_delay_s"]
