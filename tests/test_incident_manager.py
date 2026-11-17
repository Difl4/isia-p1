"""Tests for the city's incident manager and the protocols around it.

The manager's AgentSpeak plans run in the real interpreter, without SPADE, fed
with the messages a controller would send. The controller's side of the new
protocols, the release of a unit and the emergency vehicle's notices are tested
directly too. The last test runs the system with the manager on a small
scenario, in a subprocess.
"""

import json
from pathlib import Path

from support import SCENARIOS, run_python
from traffic.agents.base import ConversationIds
from traffic.agents.contracts import NOTHING_FOUND, ContractConfig, ContractManager
from traffic.agents.controller import ControllerLogic
from traffic.agents.emergency import EmergencyLogic
from traffic.agents.incident_manager import IncidentManagerLogic
from traffic.agents.unit import UnitLogic
from traffic.mas.messages import (
    CALL_NOW,
    DISMISS,
    RELEASE,
    CallForProposals,
    CongestionAlert,
    EmergencyRoute,
    IncidentCleared,
    IncidentReport,
    IncidentStatus,
    InterventionDone,
    InterventionRefused,
    InterventionRequest,
    NeighbourState,
    ObservationRefused,
    ObservationReport,
    ObservationRequest,
    Proposal,
    ProposalAccepted,
    SensorReading,
    TaskCancel,
    TaskCancelled,
    TaskDone,
    TaskFailed,
)
from traffic.mas.views import OnSiteAccess
from traffic.policies.fixed_plan import FixedPlan
from traffic.policies.incidents import UnitConfig
from traffic.sim.metrics import read_events
from traffic.sim.network import GridConfig, RoadNetwork
from traffic.sim.world import World

UNITS = {"tow": "tow@localhost"}
MANAGER = "city@localhost"
CTRL_A = "ctrl_a@localhost"
CTRL_B = "ctrl_b@localhost"


def by_type(messages, kind):
    return [item for item in messages if isinstance(item.payload, kind)]


# Contract Net: release and call at once


def awarded_contract(eta_s=100):
    contracts = ContractManager(ConversationIds("ctrl"), UNITS, ContractConfig())
    thread = contracts.open("inc", "l", 0)[0].thread
    contracts.handle(Proposal(sim_time=1, incident_id="inc", eta_s=eta_s), UNITS["tow"], thread, 1)
    contracts.maintain(4)
    return contracts, thread


def test_states_say_who_is_coming_and_when():
    contracts, _ = awarded_contract(eta_s=100)
    state = contracts.states()["inc"]
    assert (state.status, state.unit, state.arrive_at) == ("awarded", UNITS["tow"], 104)


def test_release_cancels_the_unit_and_holds_the_next_call():
    contracts, thread = awarded_contract()
    messages, reason = contracts.release("inc", now=10, hold_s=60, min_lead_s=5)
    assert reason is None
    [cancel] = by_type(messages, TaskCancel)
    assert (cancel.to, cancel.thread) == (UNITS["tow"], thread)
    assert contracts.states()["inc"].status == "waiting"
    assert contracts.maintain(69) == []
    assert len(by_type(contracts.maintain(70), CallForProposals)) == 1


def test_a_unit_about_to_arrive_is_not_released():
    contracts, _ = awarded_contract(eta_s=100)
    messages, reason = contracts.release("inc", now=100, hold_s=60, min_lead_s=5)
    assert messages == [] and "about to arrive" in reason
    assert contracts.states()["inc"].status == "awarded"


def test_call_now_only_for_a_waiting_contract():
    contracts, _ = awarded_contract()
    assert contracts.call_now("inc", 10)[1] == "not waiting (awarded)"
    contracts.release("inc", now=10, hold_s=60, min_lead_s=5)
    calls, reason = contracts.call_now("inc", 11)
    assert reason is None and len(by_type(calls, CallForProposals)) == 1
    assert contracts.call_now("other", 11)[1] == "no open contract"


def test_a_released_unit_whose_cancel_was_lost_still_ends_the_task():
    contracts, thread = awarded_contract()
    contracts.release("inc", now=10, hold_s=60, min_lead_s=5)
    failed = TaskFailed(sim_time=104, incident_id="inc", reason=NOTHING_FOUND)
    _, outcome = contracts.handle(failed, UNITS["tow"], thread, 104)
    assert outcome is not None and outcome.real is False
    assert "inc" not in contracts.states()


# Response unit cancelled on its way


def test_a_unit_cancelled_on_its_way_stops_where_it_got_to():
    network = RoadNetwork(GridConfig(rows=3, cols=3))
    world = World(network, [])
    unit = UnitLogic(UnitConfig("tow", "I_0_0"), network, OnSiteAccess(world))
    call = CallForProposals(
        sim_time=0, reply_by=3, incident_id="inc", link="I_2_1>I_2_2", capability="tow"
    )
    unit.handle(call, CTRL_A, "t1", 0)
    unit.handle(ProposalAccepted(sim_time=4, incident_id="inc"), CTRL_A, "t1", 4)
    # Two links of 25 s and a bit: two intersections down the way.
    [reply] = unit.handle(TaskCancel(sim_time=60, incident_id="inc"), CTRL_A, "t1", 60)
    assert isinstance(reply.payload, TaskCancelled)
    assert network.hops("I_0_0", unit.position) == 2
    assert network.hops(unit.position, "I_2_1") == 1


# Controller: keeping the manager informed, answering it


TWO_BY_ONE = RoadNetwork(GridConfig(rows=1, cols=2))
NODE = "I_0_0"
ENTERING = [link.id for link in TWO_BY_ONE.in_links[NODE]]
SENSORS = {link: f"sens{i}@localhost" for i, link in enumerate(ENTERING)}
WEST_IN = "T_west_0>I_0_0"
EXIT = "I_0_0>I_0_1"


def supervised_controller():
    logic = ControllerLogic(
        CTRL_A, TWO_BY_ONE, NODE, SENSORS, {"I_0_1": "east@localhost"}, FixedPlan(18, 36),
        units=UNITS, supervisor=MANAGER,
    )
    threads = {item.payload.links[0]: item.thread for item in logic.start(0)}
    return logic, threads


def feed(logic, threads, queues, now):
    for link in ENTERING:
        reading = SensorReading(
            sim_time=now, link=link, queue=queues.get(link, 0), occupancy=queues.get(link, 0) + 2,
            confidence=1, ttl_s=3,
        )
        logic.handle(reading, SENSORS[link], threads[link], now)


def confirm(logic, now=10):
    report = IncidentReport(sim_time=now, link=WEST_IN, kind="blockage", confidence=0.9)
    logic.handle(report, "veh1@localhost", None, now)
    messages = logic.handle(report, "veh2@localhost", None, now)
    return by_type(messages, CallForProposals)[0].thread


def statuses(messages):
    return [item.payload for item in by_type(messages, IncidentStatus)]


def test_the_manager_hears_each_stage_of_an_incident():
    logic, _ = supervised_controller()
    thread = confirm(logic)
    [bidding] = statuses(logic.maintain(10))
    assert (bidding.stage, bidding.link, bidding.node) == ("bidding", WEST_IN, NODE)
    assert bidding.sources == ("veh1@localhost", "veh2@localhost")
    assert statuses(logic.maintain(11)) == []
    logic.handle(Proposal(sim_time=11, incident_id="x", eta_s=50), UNITS["tow"], thread, 11)
    [awarded] = statuses(logic.maintain(14))
    assert (awarded.stage, awarded.unit, awarded.arrive_at) == ("awarded", "tow", 64)
    logic.handle(TaskDone(sim_time=200, incident_id="x"), UNITS["tow"], thread, 200)
    [resolved] = statuses(logic.maintain(200))
    assert (resolved.stage, resolved.real) == ("resolved", True)


def test_a_controller_without_manager_sends_it_nothing():
    logic = ControllerLogic(
        CTRL_A, TWO_BY_ONE, NODE, SENSORS, {"I_0_1": "east@localhost"}, FixedPlan(18, 36),
        units=UNITS,
    )
    logic.start(0)
    confirm(logic)
    assert all(item.to != MANAGER for item in logic.maintain(10))


def test_observation_reports_the_smallest_recent_queue():
    logic, threads = supervised_controller()
    for second, queue in enumerate([5, 0, 4, 6]):
        feed(logic, threads, {WEST_IN: queue}, second)
        logic.maintain(second)
    request = ObservationRequest(sim_time=3, incident_id="x", link=WEST_IN)
    [reply] = logic.handle(request, MANAGER, "q1", 3)
    report = reply.payload
    assert isinstance(report, ObservationReport) and reply.thread == "q1"
    assert (report.queue, report.min_queue, report.occupancy, report.capacity) == (6, 0, 8, 40)


def test_observation_is_refused_without_readings_or_to_strangers():
    logic, threads = supervised_controller()
    request = ObservationRequest(sim_time=3, incident_id="x", link=WEST_IN)
    assert isinstance(logic.handle(request, MANAGER, "q1", 3)[0].payload, ObservationRefused)
    feed(logic, threads, {WEST_IN: 3}, 4)
    logic.maintain(4)
    assert isinstance(logic.handle(request, "nobody@localhost", "q2", 4)[0].payload, ObservationRefused)


def test_intervention_release_then_call_now():
    logic, _ = supervised_controller()
    thread = confirm(logic)
    [bidding] = statuses(logic.maintain(10))
    incident_id = bidding.incident_id
    logic.handle(Proposal(sim_time=11, incident_id=incident_id, eta_s=50), UNITS["tow"], thread, 11)
    logic.maintain(14)
    release = InterventionRequest(sim_time=20, incident_id=incident_id, action=RELEASE, hold_s=60)
    replies = logic.handle(release, MANAGER, "r1", 20)
    assert by_type(replies, TaskCancel)
    [done] = by_type(replies, InterventionDone)
    assert done.thread == "r1"
    [waiting] = statuses(logic.maintain(20))
    assert waiting.stage == "waiting"
    call_now = InterventionRequest(sim_time=21, incident_id=incident_id, action=CALL_NOW)
    replies = logic.handle(call_now, MANAGER, "r2", 21)
    assert by_type(replies, CallForProposals) and by_type(replies, InterventionDone)


def _incident_id(logic):
    [(incident_id, _)] = logic._contracts.states().items()
    return incident_id


def test_intervention_is_refused_when_it_cannot_be_done():
    logic, _ = supervised_controller()
    confirm(logic)
    request = InterventionRequest(sim_time=12, incident_id=_incident_id(logic), action=RELEASE)
    [reply] = logic.handle(request, MANAGER, "r1", 12)
    assert isinstance(reply.payload, InterventionRefused)
    assert "no unit awarded" in reply.payload.reason
    [reply] = logic.handle(request, "nobody@localhost", "r2", 12)
    assert isinstance(reply.payload, InterventionRefused)


def test_dismiss_closes_a_false_alarm_only_if_the_queue_emptied():
    logic, threads = supervised_controller()
    feed(logic, threads, {WEST_IN: 4}, 9)
    logic.maintain(9)
    thread = confirm(logic)
    [bidding] = statuses(logic.maintain(10))
    incident_id = bidding.incident_id
    logic.handle(Proposal(sim_time=11, incident_id=incident_id, eta_s=50), UNITS["tow"], thread, 11)
    for second in range(11, 15):
        feed(logic, threads, {WEST_IN: 4}, second)
        logic.maintain(second)
    dismiss = InterventionRequest(sim_time=15, incident_id=incident_id, action=DISMISS)
    [refused] = logic.handle(dismiss, MANAGER, "d1", 15)
    assert refused.payload.reason == "the queue does not empty"
    assert logic.blocked_entering() == (WEST_IN,)
    for second in range(15, 18):
        feed(logic, threads, {WEST_IN: 0}, second)
        logic.maintain(second)
    replies = logic.handle(dismiss, MANAGER, "d2", 18)
    assert by_type(replies, TaskCancel) and by_type(replies, InterventionDone)
    assert by_type(replies, IncidentCleared)
    assert logic.blocked_entering() == ()
    [resolved] = statuses(logic.maintain(18))
    assert (resolved.stage, resolved.real) == ("resolved", False)
    assert logic.verifier.reputation("veh1@localhost") < 0.7


def test_a_flowing_link_after_the_unit_arrived_closes_without_judging():
    logic, threads = supervised_controller()
    thread = confirm(logic)
    [bidding] = statuses(logic.maintain(10))
    incident_id = bidding.incident_id
    logic.handle(Proposal(sim_time=11, incident_id=incident_id, eta_s=20), UNITS["tow"], thread, 11)
    for second in range(11, 40):
        feed(logic, threads, {WEST_IN: 0}, second)
        logic.maintain(second)
    before = logic.verifier.reputation("veh1@localhost")
    dismiss = InterventionRequest(sim_time=40, incident_id=incident_id, action=DISMISS)
    replies = logic.handle(dismiss, MANAGER, "d1", 40)
    assert by_type(replies, InterventionDone) and by_type(replies, IncidentCleared)
    assert logic.blocked_entering() == ()
    assert logic.verifier.reputation("veh1@localhost") == before
    assert not logic.verifier.is_confirmed(WEST_IN)
    [resolved] = statuses(logic.maintain(40))
    assert (resolved.stage, resolved.real) == ("resolved", None)


def test_congestion_alerts_follow_the_full_exits():
    logic, threads = supervised_controller()
    for second in range(3):
        state = NeighbourState(
            sim_time=second, node="I_0_1", phase="EW", mode="adaptive",
            queues={EXIT: 35 if second < 2 else 10},
        )
        logic.handle(state, "east@localhost", None, second)
        feed(logic, threads, {}, second)
        alerts = [item.payload for item in by_type(logic.maintain(second), CongestionAlert)]
        expected = {0: [(EXIT,)], 1: [], 2: [()]}[second]
        assert [alert.links for alert in alerts] == expected


# Emergency vehicle


class _View:
    vehicle = "amb"

    def __init__(self):
        self.link = "T_west_0>I_0_0"
        self.stop_line_at = 25
        self.finished = False
        self.route_ahead = ("T_west_0>I_0_0", "I_0_0>I_0_1", "I_0_1>T_east_0")


def test_emergency_vehicle_tells_the_manager_its_route_and_its_arrival():
    view = _View()
    logic = EmergencyLogic(
        "amb@localhost", view, TWO_BY_ONE, controller_for=lambda node: CTRL_A,
        urgency=3, supervisor=MANAGER,
    )
    [route] = by_type(logic.drive(1), EmergencyRoute)
    assert route.payload.links == view.route_ahead and route.payload.urgency == 3
    assert by_type(logic.drive(2), EmergencyRoute) == []
    view.route_ahead = view.route_ahead[1:]
    assert by_type(logic.drive(26), EmergencyRoute)[0].payload.links == view.route_ahead
    assert logic.arrive(80)[0].payload.links == ()
    assert logic.arrive(81) == []


# The manager's reasoning


def status(incident_id, stage, sources=("veh1", "veh2"), persistent=False, unit=None,
           arrive_at=None, real=None, link="a>b", now=0):
    return IncidentStatus(
        sim_time=now, incident_id=incident_id, link=link, node="b", stage=stage,
        sources=sources, persistent=persistent, unit=unit, arrive_at=arrive_at, real=real,
    )


class Manager:
    """The manager's logic, with its log and what it sends, second by second."""

    def __init__(self):
        self.log = []
        self.logic = IncidentManagerLogic(
            MANAGER, log=lambda kind, **fields: self.log.append((kind, fields))
        )
        self.sent = []
        self.now = 0

    def tell(self, payload, sender=CTRL_A, thread=None):
        self.logic.handle(payload, sender, thread, self.now)

    def run(self, until):
        while self.now <= until:
            self.sent += [(self.now, item) for item in self.logic.step(self.now)]
            self.now += 1

    def requests(self, kind):
        return [(t, item) for t, item in self.sent if isinstance(item.payload, kind)]

    def answer_last(self, kind, payload, sender=CTRL_A):
        _, item = self.requests(kind)[-1]
        self.tell(payload, sender, item.thread)

    def reasoning(self, step=None):
        return [
            (fields["step"], fields["what"]) for kind, fields in self.log
            if kind == "manager_reasoning" and (step is None or fields["step"] == step)
        ]


def flowing(incident_id, now):
    return ObservationReport(
        sim_time=now, incident_id=incident_id, link="a>b", queue=1, min_queue=0,
        occupancy=3, capacity=40,
    )


def test_a_well_corroborated_incident_is_not_questioned():
    manager = Manager()
    manager.tell(status("i1", "bidding"))
    manager.run(100)
    assert manager.requests(ObservationRequest) == []
    assert ("believe", "incident") in manager.reasoning()


def test_a_doubtful_incident_is_questioned_and_withdrawn_when_refuted():
    manager = Manager()
    manager.tell(status("i1", "bidding", sources=("sensor",), persistent=True))
    manager.run(1)
    manager.tell(status("i1", "awarded", sources=("sensor",), persistent=True,
                        unit="tow", arrive_at=200))
    manager.run(2)
    [(asked_at, _)] = manager.requests(ObservationRequest)
    manager.answer_last(ObservationRequest, flowing("i1", 2))
    manager.run(asked_at + 31)
    assert [t for t, _ in manager.requests(ObservationRequest)] == [asked_at, asked_at + 31]
    assert manager.requests(InterventionRequest) == []
    manager.answer_last(ObservationRequest, flowing("i1", asked_at + 32))
    manager.run(asked_at + 32)
    [(_, dismiss)] = manager.requests(InterventionRequest)
    assert dismiss.payload.action == DISMISS
    assert ("adopt", "withdraw") in manager.reasoning()


def test_evidence_of_a_blockage_ends_the_questions():
    manager = Manager()
    manager.tell(status("i1", "awarded", sources=("sensor",), persistent=True,
                        unit="tow", arrive_at=200))
    manager.run(1)
    blocked = ObservationReport(
        sim_time=1, incident_id="i1", link="a>b", queue=12, min_queue=9,
        occupancy=30, capacity=40,
    )
    manager.answer_last(ObservationRequest, blocked)
    manager.run(100)
    assert len(manager.requests(ObservationRequest)) == 1
    assert ("drop", "observe") in manager.reasoning()


def test_the_link_is_checked_after_the_unit_should_have_arrived():
    manager = Manager()
    manager.tell(status("i1", "awarded", unit="tow", arrive_at=20))
    manager.run(79)
    assert manager.requests(ObservationRequest) == []
    manager.run(81)
    [(checked_at, _)] = manager.requests(ObservationRequest)
    assert checked_at == 81
    manager.answer_last(ObservationRequest, flowing("i1", 82))
    manager.run(112)
    manager.answer_last(ObservationRequest, flowing("i1", 113))
    manager.run(113)
    [(_, close)] = manager.requests(InterventionRequest)
    assert close.payload.action == DISMISS
    manager.answer_last(InterventionRequest, InterventionDone(sim_time=114, incident_id="i1", action=DISMISS))
    manager.tell(status("i1", "resolved", real=None))
    manager.run(115)
    assert manager.logic.mind.beliefs("reliability") == []
    assert manager.logic.mind.beliefs("incident") == []


def reallocation_setup(arrive_at=300):
    """A doubtful incident A has the only unit; a corroborated one, B, waits."""
    manager = Manager()
    manager.tell(status("A", "awarded", sources=("sensor",), persistent=True,
                        unit="tow", arrive_at=arrive_at, link="x>y"))
    manager.run(10)
    manager.tell(status("B", "bidding", link="a>b"), sender=CTRL_B)
    manager.run(11)
    manager.tell(status("B", "waiting", link="a>b"), sender=CTRL_B)
    manager.run(12)
    return manager


def test_the_unit_goes_first_to_the_incident_worth_more():
    manager = reallocation_setup()
    [(_, release)] = manager.requests(InterventionRequest)
    assert release.to == CTRL_A
    assert (release.payload.incident_id, release.payload.action, release.payload.hold_s) == (
        "A", RELEASE, 120,
    )
    manager.answer_last(InterventionRequest, InterventionDone(sim_time=13, incident_id="A", action=RELEASE))
    manager.run(13)
    [_, (_, call)] = manager.requests(InterventionRequest)
    assert call.to == CTRL_B
    assert (call.payload.incident_id, call.payload.action) == ("B", CALL_NOW)
    assert ("adopt", "reallocate") in manager.reasoning()


def test_a_unit_about_to_arrive_is_left_alone():
    manager = reallocation_setup(arrive_at=15)
    assert manager.requests(InterventionRequest) == []


def test_a_refused_reallocation_is_dropped():
    manager = reallocation_setup()
    manager.answer_last(
        InterventionRequest,
        InterventionRefused(sim_time=13, incident_id="A", action=RELEASE, reason="arriving"),
    )
    manager.run(30)
    assert len(manager.requests(InterventionRequest)) == 1
    assert ("drop", "reallocate") in manager.reasoning()


def test_an_unanswered_request_counts_as_refused():
    manager = reallocation_setup()
    manager.run(30)
    assert len(manager.requests(InterventionRequest)) == 1
    assert ("drop", "reallocate") in manager.reasoning()


def test_a_reallocation_overtaken_by_events_is_undone():
    manager = reallocation_setup()
    # Another unit took B before A's controller answered.
    manager.tell(status("B", "awarded", link="a>b", unit="tow_2", arrive_at=90), sender=CTRL_B)
    manager.run(13)
    manager.answer_last(InterventionRequest, InterventionDone(sim_time=14, incident_id="A", action=RELEASE))
    manager.tell(status("A", "waiting", sources=("sensor",), persistent=True, link="x>y"))
    manager.run(14)
    [_, (_, call)] = manager.requests(InterventionRequest)
    assert (call.to, call.payload.incident_id, call.payload.action) == (CTRL_A, "A", CALL_NOW)
    assert ("revise", "reallocate") in manager.reasoning()


def test_a_refusal_for_an_incident_already_closed_ends_the_belief():
    manager = Manager()
    manager.tell(status("i1", "awarded", sources=("sensor",), persistent=True,
                        unit="tow", arrive_at=200))
    manager.run(1)
    manager.answer_last(ObservationRequest, flowing("i1", 1))
    manager.run(32)
    manager.answer_last(ObservationRequest, flowing("i1", 33))
    manager.run(33)
    manager.answer_last(
        InterventionRequest,
        InterventionRefused(sim_time=34, incident_id="i1", action=DISMISS,
                            reason="no open incident"),
    )
    manager.run(200)
    assert manager.logic.mind.beliefs("incident") == []
    assert len(manager.requests(InterventionRequest)) == 1


def test_an_incident_on_an_emergency_route_comes_first():
    manager = Manager()
    manager.tell(status("A", "awarded", unit="tow", arrive_at=300, link="x>y"))
    manager.run(10)
    manager.tell(status("B", "waiting", link="a>b"), sender=CTRL_B)
    manager.run(11)
    assert manager.requests(InterventionRequest) == []
    manager.tell(EmergencyRoute(sim_time=12, vehicle="amb", links=("z>a", "a>b"), urgency=3))
    manager.tell(status("B", "bidding", link="a>b"), sender=CTRL_B)
    manager.run(12)
    manager.tell(status("B", "waiting", link="a>b"), sender=CTRL_B)
    manager.run(13)
    [(_, release)] = manager.requests(InterventionRequest)
    assert release.payload.incident_id == "A"


def test_outcomes_teach_the_reliability_of_the_sources_and_resume_what_waited():
    manager = reallocation_setup()
    manager.answer_last(InterventionRequest, InterventionDone(sim_time=13, incident_id="A", action=RELEASE))
    manager.tell(status("A", "waiting", sources=("sensor",), persistent=True, link="x>y"))
    manager.run(20)
    # B is over, and was real: its two sources gain; A was held, and waits.
    manager.tell(status("B", "resolved", link="a>b", real=True), sender=CTRL_B)
    manager.run(21)
    reliability = dict(manager.logic.mind.beliefs("reliability"))
    assert set(reliability) == {"veh1", "veh2"}
    assert all(abs(value - 0.79) < 1e-9 for value in reliability.values())
    assert manager.logic.mind.beliefs("incident") == [("A", "x>y", "b")]
    # A is not credible enough to call again at once.
    assert [item.payload.incident_id for _, item in manager.requests(InterventionRequest)] == ["A", "B"]
    manager.tell(status("A", "resolved", sources=("sensor",), persistent=True, link="x>y", real=False))
    manager.run(22)
    assert abs(dict(manager.logic.mind.beliefs("reliability"))["sensor"] - 0.35) < 1e-9
    assert manager.logic.mind.beliefs("incident") == []


# Whole run


def small_stress_scenario(tmp_path: Path) -> Path:
    data = json.loads((SCENARIOS / "incident.json").read_text(encoding="utf-8"))
    data["grid"].update(rows=3, cols=3)
    data["duration_s"] = 1800
    data["demand"][0]["end_s"] = 1200
    data["incidents"] = [{"link": "I_1_0>I_1_1", "start_s": 400, "work_s": 120}]
    data["units"] = [{"name": "tow_1", "depot": "I_2_2"}]
    data["sensors"]["faulty"] = [{"link": "I_0_2>I_0_1", "false_report_every_s": 120}]
    data["connected_vehicles"]["share"] = 0.2
    data["emergency_vehicles"]["vehicles"] = []
    path = tmp_path / "incident_small.json"
    path.write_text(json.dumps(data), encoding="utf-8")
    return path


def test_the_system_with_the_manager_clears_the_incident(tmp_path):
    scenario = small_stress_scenario(tmp_path)
    result = run_python(
        "-m", "traffic.experiments.run_agents", str(scenario), "--policy", "system:bdi",
        "--seeds", "1", "--output", str(tmp_path),
    )
    assert result.returncode == 0, result.stderr
    folder = tmp_path / "incident" / "agents_system_bdi" / "seed_1"
    events = read_events(folder / "events.jsonl")
    metrics = json.loads((folder / "metrics.json").read_text())
    assert metrics["uncleared_incidents"] == 0
    kinds = {e["type"] for e in events}
    assert {"manager_reasoning", "manager_request"} <= kinds
    requests = [e for e in events if e["type"] == "manager_request"]
    assert any(e["action"] == "observe" for e in requests)
