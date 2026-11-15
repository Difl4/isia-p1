"""Tests for incident detection, verification and response by the agents.

The protocol logic of each role is tested directly, without SPADE. The last
tests run the whole system on a small scenario, in a subprocess.
"""

import json
import random
from pathlib import Path

import pytest

from traffic.agents.base import ConversationIds
from traffic.agents.contracts import NOTHING_FOUND, ContractConfig, ContractManager
from traffic.agents.controller import ControllerLogic
from traffic.agents.sensor import SensorLogic
from traffic.agents.unit import UnitLogic
from traffic.agents.vehicle import VehicleLogic
from traffic.agents.verification import VerificationConfig, Verifier
from traffic.mas.messages import (
    CallForProposals,
    NeighbourState,
    IncidentCleared,
    IncidentConfirmed,
    IncidentReport,
    Proposal,
    ProposalAccepted,
    ProposalDeclined,
    ProposalRejected,
    SensorReading,
    TaskCancel,
    TaskCancelled,
    TaskDone,
    TaskFailed,
)
from traffic.mas.views import (
    FaultySensor,
    LinkSensing,
    OnSiteAccess,
    SensorConfig,
    VehicleView,
)
from traffic.policies.fixed_plan import FixedPlan
from traffic.policies.incidents import UnitConfig, travel_time_s
from traffic.sim.demand import Trip
from traffic.sim.metrics import read_events
from traffic.sim.network import GridConfig, RoadNetwork
from traffic.sim.world import Incident, SignalView, World

from support import SCENARIOS, run_python

WEST_IN = "T_west_0>I_0_0"
VERIFIER = "ctrl@localhost"


def eastbound_world(incidents=(), vehicles=60, initial_phase="EW") -> World:
    network = RoadNetwork(GridConfig(rows=1, cols=1))
    route = network.route("T_west_0", "T_east_0", random.Random(0))
    trips = [Trip(i, 2 * i, route) for i in range(vehicles)]
    return World(network, trips, initial_phase=initial_phase, incidents=incidents)


def watching_sensor(world: World, **config) -> SensorLogic:
    sensing = LinkSensing(world, WEST_IN, SensorConfig(**config), random.Random(1))
    return SensorLogic(sensing, verifier=VERIFIER, rng=random.Random(2))


def watch(world: World, sensor: SensorLogic, until_s: int, policy=None) -> list[tuple[int, IncidentReport]]:
    reports = []
    while world.time < until_s:
        if policy is not None:
            policy.act(world)
        reports += [(world.time, item.payload) for item in sensor.observe(world.time)]
        world.step()
    return reports


# Sensor suspicion


def test_sensor_reports_a_stalled_queue_and_repeats_while_it_lasts():
    world = eastbound_world((Incident(WEST_IN, 0),))
    sensor = watching_sensor(world, stall_s=90, min_queue=3, repeat_s=240)
    reports = watch(world, sensor, 400)
    assert len(reports) == 2
    at, report = reports[0]
    assert (report.link, report.kind) == (WEST_IN, "blockage")
    assert 0 < report.confidence < 1
    # The queue reaches 3 vehicles about 30 s in: 25 s on the link, 2 s apart.
    assert 90 + 25 <= at <= 90 + 40
    assert reports[1][0] == at + 240


def test_sensor_reports_again_only_after_traffic_moved():
    world = eastbound_world((Incident(WEST_IN, 0),), vehicles=300)
    sensor = watching_sensor(world, stall_s=60)
    assert len(watch(world, sensor, 200)) == 1
    world.clear_incident(WEST_IN)
    assert watch(world, sensor, 260) == []
    world._blocked[WEST_IN] = Incident(WEST_IN, 0)
    assert len(watch(world, sensor, 500)) == 1


def test_ordinary_red_lights_raise_no_suspicion():
    world = eastbound_world(vehicles=200, initial_phase="NS")
    sensor = watching_sensor(world, stall_s=90)
    assert watch(world, sensor, 600, policy=FixedPlan(27, 27)) == []


def test_faulty_sensor_raises_false_alarms_at_random():
    def false_alarms(seed: int) -> list[int]:
        world = eastbound_world(vehicles=0)
        config = SensorConfig(faulty=(FaultySensor(WEST_IN, 100),))
        sensing = LinkSensing(world, WEST_IN, config, random.Random(1))
        sensor = SensorLogic(sensing, verifier=VERIFIER, rng=random.Random(seed))
        return [at for at, _ in watch(world, sensor, 3000)]

    alarms = false_alarms(5)
    assert alarms == false_alarms(5)
    assert 15 <= len(alarms) <= 50


def test_sensor_without_verifier_only_measures():
    world = eastbound_world((Incident(WEST_IN, 0),))
    sensing = LinkSensing(world, WEST_IN, SensorConfig(), random.Random(1))
    sensor = SensorLogic(sensing)
    assert watch(world, sensor, 300) == []
    assert sensor.next_wake(300) is None


# Verifier


def test_one_source_reporting_once_or_in_quick_succession_is_not_enough():
    verifier = Verifier("v")
    assert verifier.report("l", "s1", 1.0, 0) is None
    assert verifier.report("l", "s1", 1.0, 5) is None
    assert verifier.report("l", "s1", 1.0, 100) is None
    assert not verifier.is_confirmed("l")


def test_a_lasting_stall_from_one_reputable_source_confirms():
    verifier = Verifier("v", VerificationConfig(window_s=300, persistence_spacing_s=120))
    assert verifier.report("l", "sensor", 0.6, 0) is None
    confirmation = verifier.report("l", "sensor", 0.6, 240)
    assert confirmation.sources == ("sensor",)
    assert confirmation.persistent


def test_persistence_needs_reports_within_the_window():
    verifier = Verifier("v", VerificationConfig(window_s=300))
    verifier.report("l", "sensor", 0.6, 0)
    assert verifier.report("l", "sensor", 0.6, 400) is None
    assert verifier.report("l", "sensor", 0.6, 640) is not None


def test_explained_or_disreputable_stalls_do_not_confirm_alone():
    verifier = Verifier("v")
    verifier.report("l", "sensor", 0.6, 0, explained=True)
    assert verifier.report("l", "sensor", 0.6, 240, explained=True) is None
    assert verifier.report("l", "sensor", 0.6, 480, explained=False) is not None

    verifier = Verifier("v", VerificationConfig(persistence_min_reputation=0.8))
    verifier.report("l", "sensor", 0.6, 0)
    assert verifier.report("l", "sensor", 0.6, 240) is None


def test_persistence_can_be_turned_off():
    verifier = Verifier("v", VerificationConfig(persistence=0))
    for second in (0, 240, 480):
        assert verifier.report("l", "sensor", 0.6, second) is None


@pytest.mark.parametrize(
    "options",
    [{"persistence": 1}, {"persistence": -1}, {"persistence_spacing_s": 0},
     {"window_s": 100, "persistence_spacing_s": 120}],
)
def test_invalid_persistence_settings_are_rejected(options):
    with pytest.raises(ValueError):
        VerificationConfig(**options)


def test_two_sources_with_enough_weight_confirm():
    verifier = Verifier("v")
    assert verifier.report("l", "sensor", 0.6, 0) is None
    confirmation = verifier.report("l", "vehicle", 0.9, 10)
    assert confirmation.link == "l"
    assert confirmation.sources == ("sensor", "vehicle")
    assert verifier.is_confirmed("l")
    verifier.report("m", "a", 0.9, 20)
    assert verifier.report("m", "b", 0.9, 20).incident_id != confirmation.incident_id


def test_weak_reports_do_not_add_up_to_a_confirmation():
    verifier = Verifier("v", VerificationConfig(min_weight=0.8))
    assert verifier.report("l", "a", 0.3, 0) is None
    assert verifier.report("l", "b", 0.3, 0) is None


def test_reports_outside_the_window_do_not_count():
    verifier = Verifier("v", VerificationConfig(window_s=60, persistence_spacing_s=30))
    verifier.report("l", "a", 0.9, 0)
    verifier.expire(61)
    assert verifier.report("l", "b", 0.9, 61) is None
    assert verifier.reputation("a") < verifier.config.initial_reputation


def test_an_explained_report_that_expires_costs_nothing():
    verifier = Verifier("v", VerificationConfig(window_s=60, persistence_spacing_s=30))
    verifier.report("l", "honest", 0.6, 0, explained=True)
    verifier.report("m", "lone", 0.6, 0)
    verifier.expire(61)
    start = verifier.config.initial_reputation
    assert verifier.reputation("honest") == start
    assert verifier.reputation("lone") < start


def test_reputation_follows_what_the_unit_finds():
    verifier = Verifier("v")
    start = verifier.reputation("a")
    verifier.report("l", "a", 0.9, 0)
    verifier.report("l", "b", 0.9, 0)
    verifier.report("l", "late", 0.9, 5)
    assert verifier.resolve("l", real=True) is not None
    assert verifier.reputation("a") > start
    assert verifier.reputation("late") > start
    verifier.report("m", "a", 0.9, 10)
    verifier.report("m", "c", 0.9, 10)
    verifier.resolve("m", real=False)
    assert verifier.reputation("c") < start
    assert verifier.resolve("m", real=False) is None


def test_a_source_with_a_bad_record_cannot_confirm_with_a_weak_partner():
    verifier = Verifier("v")
    for second in range(0, 20 * 400, 400):
        verifier.report("l", "faulty", 0.6, second)
        verifier.expire(second + 301)
    assert verifier.reputation("faulty") < 0.1
    verifier.report("l", "faulty", 0.6, 9000)
    assert verifier.report("l", "sensor", 0.6, 9000) is None


def test_without_verification_one_report_confirms():
    verifier = Verifier("v", VerificationConfig(min_sources=1, min_weight=0))
    assert verifier.report("l", "a", 0.6, 0) is not None


# Contract Net, initiator


UNITS = {"near": "near@localhost", "far": "far@localhost"}


def manager(**config) -> ContractManager:
    return ContractManager(ConversationIds("ctrl"), UNITS, ContractConfig(**config))


def by_type(messages, kind):
    return [item for item in messages if isinstance(item.payload, kind)]


def test_calls_every_unit_with_a_deadline():
    calls = manager(bid_window_s=3).open("inc", "l", 10)
    assert {item.to for item in calls} == set(UNITS.values())
    assert all(isinstance(item.payload, CallForProposals) for item in calls)
    assert {item.payload.reply_by for item in calls} == {13}
    assert len({item.thread for item in calls}) == 1


def propose(contracts, thread, unit, eta_s, now):
    return contracts.handle(
        Proposal(sim_time=now, incident_id="inc", eta_s=eta_s), UNITS[unit], thread, now
    )


def test_fastest_bid_wins_and_the_others_are_told_why():
    contracts = manager(bid_window_s=3)
    thread = contracts.open("inc", "l", 0)[0].thread
    propose(contracts, thread, "far", 300, 1)
    propose(contracts, thread, "near", 100, 2)
    assert contracts.maintain(3) == []
    messages = contracts.maintain(4)
    [accept] = by_type(messages, ProposalAccepted)
    [reject] = by_type(messages, ProposalRejected)
    assert (accept.to, reject.to) == (UNITS["near"], UNITS["far"])
    assert "100" in reject.payload.reason
    assert contracts.awarded_to("inc") == UNITS["near"]


def test_late_bid_is_rejected_as_late():
    contracts = manager(bid_window_s=3)
    thread = contracts.open("inc", "l", 0)[0].thread
    propose(contracts, thread, "near", 100, 1)
    contracts.maintain(4)
    replies, _ = propose(contracts, thread, "far", 50, 5)
    assert replies[0].payload.reason == "too late"
    assert contracts.awarded_to("inc") == UNITS["near"]


def test_no_bids_means_calling_again_later_in_a_new_conversation():
    contracts = manager(bid_window_s=3, retry_after_s=30)
    first = contracts.open("inc", "l", 0)[0].thread
    for unit in UNITS.values():
        declined = ProposalDeclined(sim_time=1, incident_id="inc", reason="busy")
        contracts.handle(declined, unit, first, 1)
    assert contracts.maintain(4) == []
    assert contracts.maintain(33) == []
    calls = contracts.maintain(34)
    assert len(by_type(calls, CallForProposals)) == 2
    assert calls[0].thread != first


def awarded(contracts, now=4):
    thread = contracts.open("inc", "l", 0)[0].thread
    propose(contracts, thread, "near", 100, 1)
    contracts.maintain(now)
    return thread


def test_done_and_nothing_found_end_the_contract():
    contracts = manager()
    thread = awarded(contracts)
    _, outcome = contracts.handle(TaskDone(sim_time=200, incident_id="inc"), UNITS["near"], thread, 200)
    assert (outcome.link, outcome.real) == ("l", True)
    assert contracts.awarded_to("inc") is None

    contracts = manager()
    thread = awarded(contracts)
    failed = TaskFailed(sim_time=200, incident_id="inc", reason=NOTHING_FOUND)
    _, outcome = contracts.handle(failed, UNITS["near"], thread, 200)
    assert outcome.real is False


def test_other_failures_reopen_the_contract():
    contracts = manager()
    thread = awarded(contracts)
    failed = TaskFailed(sim_time=50, incident_id="inc", reason="broke down")
    calls, outcome = contracts.handle(failed, UNITS["near"], thread, 50)
    assert outcome is None
    assert len(by_type(calls, CallForProposals)) == 2


def test_only_the_awarded_unit_can_end_the_task():
    contracts = manager()
    thread = awarded(contracts)
    _, outcome = contracts.handle(TaskDone(sim_time=60, incident_id="inc"), UNITS["far"], thread, 60)
    assert outcome is None
    assert contracts.awarded_to("inc") == UNITS["near"]


def test_silent_unit_is_cancelled_and_the_task_reissued():
    contracts = manager(task_timeout_s=200)
    thread = awarded(contracts)
    assert contracts.maintain(304) == []
    messages = contracts.maintain(305)
    [cancel] = by_type(messages, TaskCancel)
    assert (cancel.to, cancel.thread) == (UNITS["near"], thread)
    assert len(by_type(messages, CallForProposals)) == 2


# Response unit


GRID = RoadNetwork(GridConfig(rows=3, cols=3))
BLOCKED = "I_1_1>I_1_2"


def unit_world(incidents=(Incident(BLOCKED, 0, work_s=50),)) -> World:
    world = World(GRID, [], incidents=incidents)
    world.step()
    return world


def tow(world: World, depot="I_0_0") -> UnitLogic:
    return UnitLogic(UnitConfig("tow", depot), world.network, OnSiteAccess(world))


def call(now=1, capability="tow") -> CallForProposals:
    return CallForProposals(
        sim_time=now, reply_by=now + 3, incident_id="inc", link=BLOCKED, capability=capability
    )


def test_free_unit_bids_its_travel_time():
    unit = tow(unit_world())
    [reply] = unit.handle(call(), VERIFIER, "t1", 1)
    assert isinstance(reply.payload, Proposal)
    assert reply.payload.eta_s == travel_time_s(GRID, "I_0_0", BLOCKED)


@pytest.mark.parametrize("capability", ["crane"])
def test_unit_declines_what_it_cannot_do(capability):
    unit = tow(unit_world())
    [reply] = unit.handle(call(capability=capability), VERIFIER, "t1", 1)
    assert isinstance(reply.payload, ProposalDeclined)


def test_unit_bids_for_one_call_at_a_time():
    unit = tow(unit_world())
    unit.handle(call(), VERIFIER, "t1", 1)
    [reply] = unit.handle(call(), "other@localhost", "t2", 1)
    assert reply.payload.reason == "busy"


def test_awarded_unit_travels_works_and_clears():
    world = unit_world()
    unit = tow(world)
    eta = unit.handle(call(), VERIFIER, "t1", 1)[0].payload.eta_s
    assert unit.handle(ProposalAccepted(sim_time=5, incident_id="inc"), VERIFIER, "t1", 5) == []
    assert unit.work(5 + eta - 1) == []
    assert unit.work(5 + eta) == []
    assert world.blockage(BLOCKED) is not None
    [report] = unit.work(5 + eta + 50)
    assert isinstance(report.payload, TaskDone)
    assert (report.to, report.thread) == (VERIFIER, "t1")
    assert world.blockage(BLOCKED) is None
    assert unit.position == "I_1_2"
    assert not unit.busy


def test_unit_reports_a_false_alarm():
    world = unit_world(incidents=())
    unit = tow(world)
    eta = unit.handle(call(), VERIFIER, "t1", 1)[0].payload.eta_s
    unit.handle(ProposalAccepted(sim_time=5, incident_id="inc"), VERIFIER, "t1", 5)
    [report] = unit.work(5 + eta)
    assert isinstance(report.payload, TaskFailed)
    assert report.payload.reason == NOTHING_FOUND


def test_acceptance_without_a_bid_fails_and_a_stale_bid_lapses():
    unit = tow(unit_world())
    [reply] = unit.handle(ProposalAccepted(sim_time=5, incident_id="inc"), VERIFIER, "t9", 5)
    assert isinstance(reply.payload, TaskFailed)
    unit.handle(call(now=1), VERIFIER, "t1", 1)
    unit.work(14)
    assert unit.busy
    unit.work(15)
    assert not unit.busy


def test_cancelled_unit_stops_and_confirms():
    world = unit_world()
    unit = tow(world)
    unit.handle(call(), VERIFIER, "t1", 1)
    unit.handle(ProposalAccepted(sim_time=5, incident_id="inc"), VERIFIER, "t1", 5)
    [reply] = unit.handle(TaskCancel(sim_time=6, incident_id="inc"), VERIFIER, "t1", 6)
    assert isinstance(reply.payload, TaskCancelled)
    assert not unit.busy
    assert unit.work(500) == []
    assert world.blockage(BLOCKED) is not None


# Connected vehicle


def test_vehicle_reports_an_obstacle_seen_long_enough_once():
    world = eastbound_world((Incident(WEST_IN, 0),), vehicles=5)
    logic = VehicleLogic(VehicleView(world, 0), lambda link: f"ctrl-of-{link}", observe_s=10)
    reports = []
    while world.time < 200:
        reports += [(world.time, item) for item in logic.observe(world.time)]
        world.step()
    [(at, item)] = reports
    assert item.to == f"ctrl-of-{WEST_IN}"
    assert item.payload.link == WEST_IN
    # Vehicle 0 enters in second 0 and joins the queue as second 25 is simulated,
    # so it first sees the obstacle in second 26.
    assert at == 26 + 10


def test_vehicle_without_an_obstacle_reports_nothing():
    world = eastbound_world(vehicles=5, initial_phase="NS")
    logic = VehicleLogic(VehicleView(world, 0), lambda link: "c", observe_s=10)
    for _ in range(200):
        assert logic.observe(world.time) == []
        world.step()


def test_vehicle_view_follows_the_trip():
    world = eastbound_world(vehicles=1)
    view = VehicleView(world, 0)
    assert view.link is None and not view.finished
    world.step()
    world.step()
    assert view.link == WEST_IN
    for _ in range(100):
        world.step()
    assert view.finished and view.link is None


# Controller with incidents


TWO_BY_ONE = RoadNetwork(GridConfig(rows=1, cols=2))
NODE = "I_0_0"
ENTERING = [link.id for link in TWO_BY_ONE.in_links[NODE]]
SENSORS = {link: f"sens{i}@localhost" for i, link in enumerate(ENTERING)}
NEIGHBOUR = "east@localhost"


def incident_controller():
    log = []
    logic = ControllerLogic(
        VERIFIER, TWO_BY_ONE, NODE, SENSORS, {"I_0_1": NEIGHBOUR}, FixedPlan(18, 36),
        units=UNITS, log=lambda kind, **fields: log.append((kind, fields)),
    )
    threads = {item.payload.links[0]: item.thread for item in logic.start(0)}
    return logic, threads, log


def feed(logic, threads, queues, now):
    for link in ENTERING:
        reading = SensorReading(
            sim_time=now, link=link, queue=queues.get(link, 0), occupancy=0,
            confidence=1, ttl_s=3,
        )
        logic.handle(reading, SENSORS[link], threads[link], now)


def report(link, now, confidence=0.9):
    return IncidentReport(sim_time=now, link=link, kind="blockage", confidence=confidence)


def test_confirmation_is_announced_and_a_unit_is_called():
    logic, _, log = incident_controller()
    assert logic.handle(report(WEST_IN, 10), "veh1@localhost", None, 10) == []
    messages = logic.handle(report(WEST_IN, 12), "veh2@localhost", None, 12)
    [announcement] = by_type(messages, IncidentConfirmed)
    assert announcement.to == NEIGHBOUR
    assert len(by_type(messages, CallForProposals)) == len(UNITS)
    assert logic.blocked_entering() == (WEST_IN,)
    assert log[0][0] == "incident_confirmed"
    assert log[0][1]["sources"] == ["veh1@localhost", "veh2@localhost"]


def test_reports_about_other_links_are_ignored():
    logic, _, _ = incident_controller()
    for source in ("a", "b", "c"):
        assert logic.handle(report("I_0_0>I_0_1", 10), source, None, 10) == []
    assert logic.blocked_entering() == ()


def test_controller_without_units_ignores_reports():
    logic = ControllerLogic(VERIFIER, TWO_BY_ONE, NODE, SENSORS, {}, FixedPlan(18, 36))
    for source in ("a", "b"):
        assert logic.handle(report(WEST_IN, 10), source, None, 10) == []
    assert logic.verifier is None


def test_blocked_entering_link_gets_no_green():
    logic, threads, _ = incident_controller()
    feed(logic, threads, {WEST_IN: 12}, now=20)
    ns_green = SignalView(phase="NS", green_since=0)
    assert logic.decide(ns_green, 20) == "EW"
    logic.handle(report(WEST_IN, 20), "veh1", None, 20)
    logic.handle(report(WEST_IN, 20), "veh2", None, 20)
    assert logic.decide(ns_green, 20) is None
    # Not even the maximum red gives it the green, since its vehicles cannot go.
    feed(logic, threads, {WEST_IN: 40}, now=100)
    assert logic.decide(ns_green, 100) is None
    assert logic.mode == "adaptive"


def test_outcome_updates_reputation_and_clears_the_neighbours():
    logic, _, log = incident_controller()
    logic.handle(report(WEST_IN, 10), "veh1", None, 10)
    calls = logic.handle(report(WEST_IN, 10), "veh2", None, 10)
    thread = calls[-1].thread
    before = logic.verifier.reputation("veh1")
    logic.handle(Proposal(sim_time=11, incident_id="x", eta_s=50), UNITS["near"], thread, 11)
    logic.maintain(14)
    messages = logic.handle(TaskDone(sim_time=200, incident_id="x"), UNITS["near"], thread, 200)
    [cleared] = by_type(messages, IncidentCleared)
    assert cleared.to == NEIGHBOUR
    assert logic.blocked_entering() == ()
    assert logic.verifier.reputation("veh1") > before
    assert log[-1][0] == "incident_resolved" and log[-1][1]["real"] is True


def test_neighbour_incident_makes_the_exit_count_as_full():
    logic, threads, _ = incident_controller()
    queues = {"T_north_0>I_0_0": 4, "T_south_0>I_0_0": 4, WEST_IN: 3}
    ew_green = SignalView(phase="EW", green_since=0)
    feed(logic, threads, queues, now=20)
    assert logic.decide(ew_green, 20) == "NS"
    announcement = IncidentConfirmed(
        sim_time=20, incident_id="i", link="I_0_0>I_0_1", kind="blockage", sources=("a", "b")
    )
    logic.handle(announcement, NEIGHBOUR, None, 20)
    assert logic.decide(ew_green, 20) is None
    logic.handle(IncidentCleared(sim_time=21, incident_id="i", link="I_0_0>I_0_1"), NEIGHBOUR, None, 21)
    assert logic.decide(ew_green, 21) == "NS"


def neighbour_state(now, blocked=()):
    return NeighbourState(
        sim_time=now, ttl_s=3, node="I_0_1", phase="NS", mode="adaptive",
        queues={}, blocked=blocked,
    )


EXIT_EAST = "I_0_0>I_0_1"


def test_neighbour_state_clears_an_exit_whose_clearance_was_lost():
    logic, threads, _ = incident_controller()
    queues = {"T_north_0>I_0_0": 4, "T_south_0>I_0_0": 4, WEST_IN: 3}
    ew_green = SignalView(phase="EW", green_since=0)
    announcement = IncidentConfirmed(
        sim_time=20, incident_id="i", link=EXIT_EAST, kind="blockage", sources=("a", "b")
    )
    logic.handle(announcement, NEIGHBOUR, None, 20)
    logic.handle(neighbour_state(20, blocked=(EXIT_EAST,)), NEIGHBOUR, None, 21)
    feed(logic, threads, queues, now=21)
    assert logic.decide(ew_green, 21) is None
    # The IncidentCleared is lost; the next state no longer lists the link.
    logic.handle(neighbour_state(200), NEIGHBOUR, None, 201)
    feed(logic, threads, queues, now=201)
    assert logic.decide(SignalView(phase="EW", green_since=190), 201) == "NS"


def test_a_long_incident_stays_blocked_while_the_neighbour_lists_it():
    logic, threads, _ = incident_controller()
    queues = {"T_north_0>I_0_0": 4, "T_south_0>I_0_0": 4, WEST_IN: 3}
    for second in range(20, 1000, 10):
        logic.handle(neighbour_state(second, blocked=(EXIT_EAST,)), NEIGHBOUR, None, second)
        logic.maintain(second)
    feed(logic, threads, queues, now=1000)
    # A recent green, so that the maximum red does not decide instead.
    assert logic.decide(SignalView(phase="EW", green_since=990), 1000) is None


def test_an_older_state_does_not_clear_a_newer_announcement():
    logic, _, _ = incident_controller()
    announcement = IncidentConfirmed(
        sim_time=20, incident_id="i", link=EXIT_EAST, kind="blockage", sources=("a", "b")
    )
    logic.handle(announcement, NEIGHBOUR, None, 21)
    logic.handle(neighbour_state(19), NEIGHBOUR, None, 22)
    assert persistent_sensor_reports(logic, WEST_IN, start=30) == []


def test_state_carries_the_blocked_entering_links():
    logic, _, _ = incident_controller()
    logic.handle(report(WEST_IN, 10), "veh1", None, 10)
    logic.handle(report(WEST_IN, 10), "veh2", None, 10)
    [state] = logic.state_messages(SignalView(phase="NS", green_since=0), 11)
    assert state.payload.blocked == (WEST_IN,)


def persistent_sensor_reports(logic, link, start=30):
    """Two stall reports from the link's own sensor, far enough apart to persist."""
    sensor = SENSORS[link]
    first = logic.handle(report(link, start, confidence=0.6), sensor, None, start)
    second = logic.handle(report(link, start + 240, confidence=0.6), sensor, None, start + 240)
    return first + second


def test_lasting_stall_with_free_exits_confirms_on_the_sensor_alone():
    logic, _, log = incident_controller()
    messages = persistent_sensor_reports(logic, WEST_IN)
    assert by_type(messages, IncidentConfirmed)
    assert log[0][1]["persistent"] is True


def test_stall_behind_a_blocked_exit_is_explained():
    logic, _, _ = incident_controller()
    announcement = IncidentConfirmed(
        sim_time=10, ttl_s=600, incident_id="i", link="I_0_0>I_0_1", kind="blockage",
        sources=("a", "b"),
    )
    logic.handle(announcement, NEIGHBOUR, None, 10)
    assert persistent_sensor_reports(logic, WEST_IN) == []
    assert logic.blocked_entering() == ()


def test_stall_behind_a_full_exit_is_explained():
    logic, _, _ = incident_controller()
    state = NeighbourState(
        sim_time=270, ttl_s=3, node="I_0_1", phase="NS", mode="adaptive",
        queues={"I_0_0>I_0_1": 38},
    )
    logic.handle(state, NEIGHBOUR, None, 270)
    assert persistent_sensor_reports(logic, WEST_IN) == []


def test_announcements_from_strangers_are_ignored():
    logic, threads, _ = incident_controller()
    announcement = IncidentConfirmed(
        sim_time=20, incident_id="i", link="I_0_0>I_0_1", kind="blockage", sources=("a",)
    )
    logic.handle(announcement, "intruder@localhost", None, 20)
    feed(logic, threads, {"T_north_0>I_0_0": 4, "T_south_0>I_0_0": 4, WEST_IN: 3}, now=20)
    assert logic.decide(SignalView(phase="EW", green_since=0), 20) == "NS"


# Whole runs


def small_incident_scenario(tmp_path: Path, **changes) -> Path:
    data = json.loads((SCENARIOS / "incident.json").read_text(encoding="utf-8"))
    data["grid"].update(rows=3, cols=3)
    data["duration_s"] = 1800
    data["demand"][0]["end_s"] = 1200
    data["incidents"] = [{"link": "I_1_0>I_1_1", "start_s": 400, "work_s": 120}]
    data["units"] = [{"name": "tow_1", "depot": "I_0_0"}, {"name": "tow_2", "depot": "I_2_2"}]
    data["sensors"]["faulty"] = [{"link": "I_0_2>I_0_1", "false_report_every_s": 200}]
    data["connected_vehicles"]["share"] = 0.2
    data["emergency_vehicles"]["vehicles"] = []
    data.update(changes)
    path = tmp_path / "incident_small.json"
    path.write_text(json.dumps(data), encoding="utf-8")
    return path


def run_system(tmp_path: Path, scenario: Path, policy: str) -> tuple[list[dict], dict]:
    result = run_python(
        "-m", "traffic.experiments.run_agents", str(scenario), "--policy", policy,
        "--seeds", "1", "--output", str(tmp_path),
    )
    assert result.returncode == 0, result.stderr
    folder = tmp_path / "incident" / f"agents_{policy.replace(':', '_')}" / "seed_1"
    return read_events(folder / "events.jsonl"), json.loads((folder / "metrics.json").read_text())


FAULTY = "I_0_2>I_0_1"
BLOCKED_SMALL = "I_1_0>I_1_1"


def test_system_clears_the_incident_and_the_faulty_sensor_soon_stops_counting(tmp_path):
    events, metrics = run_system(tmp_path, small_incident_scenario(tmp_path), "system")
    confirmed = [e for e in events if e["type"] == "incident_confirmed"]
    real = [e for e in confirmed if e["link"] == BLOCKED_SMALL]
    assert len(real) == 1 and real[0]["t"] > 400
    assert metrics["uncleared_incidents"] == 0
    assert metrics["mean_incident_s"] < 600
    # The faulty sensor gets at most a couple of persistent false alarms: each
    # one the unit finds false halves its reputation, below the threshold.
    false = [e for e in confirmed if e["link"] != BLOCKED_SMALL]
    assert {e["link"] for e in false} <= {FAULTY}
    assert all(e["persistent"] for e in false)
    assert metrics["false_alarms"] == len(false) <= 2
    resolved = {e["link"]: e["real"] for e in events if e["type"] == "incident_resolved"}
    assert resolved[BLOCKED_SMALL] is True
    assert resolved.get(FAULTY, False) is False


def test_strict_verification_raises_no_false_alarm(tmp_path):
    _, metrics = run_system(tmp_path, small_incident_scenario(tmp_path), "system:strict")
    assert metrics["false_alarms"] == 0
    assert metrics["uncleared_incidents"] == 0


def test_without_verification_the_faulty_sensor_sends_units_for_nothing(tmp_path):
    events, metrics = run_system(tmp_path, small_incident_scenario(tmp_path), "system:noverify")
    assert metrics["false_alarms"] > 0
    resolved = [e for e in events if e["type"] == "incident_resolved"]
    assert any(not e["real"] for e in resolved)
