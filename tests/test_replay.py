"""Tests for the replay page: what it keeps from the event logs and how it names runs."""

import json
from pathlib import Path

import pytest

from traffic.experiments.run_baseline import run_fixed_plan
from traffic.replay.page import (
    DATA_MARKER,
    DELIVERED,
    UNREACHABLE,
    _regular_runs,
    build_replay,
    extract_run,
    policy_label,
    render,
)
from traffic.sim.network import RoadNetwork
from traffic.sim.scenario import load_scenario

from support import SCENARIOS

INCIDENT = load_scenario(SCENARIOS / "incident.json")


@pytest.fixture(scope="module")
def baseline_run(tmp_path_factory) -> Path:
    folder = tmp_path_factory.mktemp("results") / "incident" / "fixed_plan_tuned" / "seed_1"
    path = folder / "events.jsonl"
    metrics = run_fixed_plan(INCIDENT, "tuned", 1, path)
    (folder / "metrics.json").write_text(json.dumps(metrics), encoding="utf-8")
    return folder


def write_log(path: Path, events: list[dict]) -> Path:
    path.write_text("".join(json.dumps(event) + "\n" for event in events), encoding="utf-8")
    return path


def test_frames_follow_the_snapshots_link_by_link(baseline_run):
    replay = build_replay([baseline_run])
    run = replay["runs"][0]
    links = replay["network"]["links"]
    frames = run["frames"]

    assert frames["t"][0] == 0
    assert frames["t"][1] - frames["t"][0] == INCIDENT.snapshot_every_s
    assert all(len(values) == len(links) for values in frames["occupancy"] + frames["queue"])
    assert all(q <= o for qs, os_ in zip(frames["queue"], frames["occupancy"]) for q, o in zip(qs, os_))
    assert frames["finished"] == sorted(frames["finished"])
    assert run["label"] == "Plano afinado"
    assert run["metrics"]["mean_delay_s"] > 0


def test_reference_runs_learn_of_incidents_by_phone_and_send_the_nearest_unit(baseline_run):
    run = build_replay([baseline_run])["runs"][0]
    incident = run["incidents"][0]
    report_after = INCIDENT.conventional_response.report_after_s

    assert run["calls"] == [{"t": incident["start"] + report_after, "link": incident["link"]}]
    (trip,) = run["units"]
    assert trip["arrive"] == incident["cleared"] - incident["work_s"]
    assert trip["depart"] == incident["start"] + report_after
    assert trip["route"][-1] == incident["link"]


def test_agent_events_are_kept_for_the_page(tmp_path):
    network = RoadNetwork(INCIDENT.grid)
    log = write_log(
        tmp_path / "events.jsonl",
        [
            {"t": 0, "type": "run_started", "scenario": "incident", "policy": "agents_system", "seed": 3},
            {"t": 0, "type": "snapshot", "queues": {}, "occupancy": {"I_0_0>I_0_1": 2}, "backlog": 0, "active": 2},
            {"t": 5, "type": "message_sent", "sender": "s3_sens_i_2_1_i_2_2@localhost", "to": "s3_ctrl_i_2_2@localhost",
             "performative": "inform", "protocol": None, "schema": "IncidentReport", "thread": None, "lost": False, "deliver_at": 6},
            {"t": 7, "type": "message_sent", "sender": "s3_veh_9@localhost", "to": "s3_ctrl_i_2_2@localhost",
             "performative": "inform", "protocol": None, "schema": "IncidentReport", "thread": None, "lost": True, "deliver_at": 8},
            {"t": 12, "type": "message_sent", "sender": "s3_ctrl_i_2_2@localhost", "to": "s3_unit_tow_1@localhost",
             "performative": "accept-proposal", "protocol": "fipa-contract-net", "schema": "ProposalAccepted", "thread": "x", "lost": False, "deliver_at": 13},
            {"t": 15, "type": "message_dropped", "sender": "a", "to": "b", "performative": "inform", "protocol": None,
             "schema": "RouteAdvice", "thread": None, "reason": "unreachable"},
            {"t": 20, "type": "emergency_spawned", "vehicle": "amb_1", "origin": "T_west_2", "destination": "T_east_2", "depart_s": 20, "free_flow_s": 150},
            {"t": 30, "type": "corridor_granted", "node": "I_2_0", "vehicle": "amb_1", "link": "T_west_2>I_2_0", "eta_s": 45},
            {"t": 45, "type": "emergency_crossed", "vehicle": "amb_1", "node": "I_2_0", "link": "T_west_2>I_2_0", "waited_s": 0, "on_red": False},
            {"t": 46, "type": "corridor_done", "node": "I_2_0", "vehicle": "amb_1", "late_s": 0},
            {"t": 50, "type": "vehicle_rerouted", "vehicle": 4, "link": "I_2_2>I_2_3", "extra_links": 2},
            {"t": 60, "type": "controller_failed", "node": "I_2_3"},
            {"t": 90, "type": "controller_recovered", "node": "I_2_3"},
            {"t": 100, "type": "run_ended", "spawned": 2, "finished": 2, "active": 0},
        ],
    )

    run = extract_run(log, INCIDENT, network)

    sensor, vehicle = run["reports"]
    assert sensor == {"t": 5, "source": "sensor", "sender": "sens_i_2_1_i_2_2", "node": "I_2_2", "link": "I_2_1>I_2_2", "lost": False}
    assert vehicle["source"] == "vehicle" and vehicle["lost"] and vehicle["link"] is None
    assert run["dispatches"] == [{"t": 12, "unit": "tow_1"}]
    assert run["messages"]["lost"][0] == 1 and run["messages"]["lost"][1] == 1
    assert run["messages"]["groups"]["incidents"] == [2, 1]
    (ambulance,) = run["emergencies"]
    assert ambulance["crossings"] == [[45, "I_2_0", 0, False]]
    assert [c["kind"] for c in run["corridors"]] == ["granted", "done"]
    assert run["reroutes"] == [[50, "I_2_2>I_2_3", 2, 4]]
    assert run["failures"] == [[60, "I_2_3", True], [90, "I_2_3", False]]
    assert "calls" not in run


def test_vehicles_keep_the_links_they_entered_and_when(tmp_path):
    network = RoadNetwork(INCIDENT.grid)
    links = list(network.links)
    route = ["T_west_2>I_2_0", "I_2_0>I_2_1"]
    log = write_log(
        tmp_path / "events.jsonl",
        [
            {"t": 0, "type": "run_started", "scenario": "incident", "policy": "x", "seed": 1},
            {"t": 1, "type": "vehicle_spawned", "vehicle": 7, "origin": "T_west_2", "destination": "T_east_2",
             "depart_s": 1, "free_flow_s": 150, "route": route, "group": "event"},
            {"t": 1, "type": "vehicle_entered", "vehicle": 7, "link": route[0]},
            {"t": 40, "type": "vehicle_entered", "vehicle": 7, "link": route[1]},
            {"t": 2, "type": "vehicle_spawned", "vehicle": 8, "origin": "T_west_2", "destination": "T_east_2",
             "depart_s": 2, "free_flow_s": 150, "route": route},
            {"t": 160, "type": "vehicle_finished", "vehicle": 7, "depart_s": 1, "travel_s": 159, "delay_s": 9},
        ],
    )

    vehicles = extract_run(log, INCIDENT, network)["vehicles"]

    # Vehicle 8 never entered the network, so there is nothing to draw.
    (vehicle,) = vehicles["list"]
    assert vehicle == [7, vehicles["groups"].index("event"), 160, [links.index(route[0]), links.index(route[1])], [1, 40]]


def test_messages_keep_their_content_and_what_happened_to_them(tmp_path):
    network = RoadNetwork(INCIDENT.grid)

    def sent(t, sender, to, schema, **fields):
        return {"t": t, "type": "message_sent", "sender": f"s1_{sender}@localhost", "to": f"s1_{to}@localhost",
                "performative": "inform", "protocol": None, "schema": schema, "thread": None,
                "lost": False, "deliver_at": t + 1, **fields}

    log = write_log(
        tmp_path / "events.jsonl",
        [
            {"t": 0, "type": "run_started", "scenario": "incident", "policy": "agents_system", "seed": 1},
            *[sent(t, "sens_i_0_1_i_0_0", "ctrl_i_0_0", "SensorReading") for t in (1, 2, 3, 6, 7)],
            sent(4, "sens_i_0_1_i_0_0", "ctrl_i_0_0", "SensorReading", lost=True, deliver_at=None),
            sent(5, "ctrl_i_2_2", "unit_tow_1", "CallForProposals", thread="s1_ctrl_i_2_2@localhost/cnp/1",
                 content={"sim_time": 5, "msg_id": "ab", "incident_id": "i1", "link": "I_2_1>I_2_2", "reply_by": None}),
            sent(8, "ctrl_i_2_3", "veh_3", "RouteAdvice", content={"sim_time": 8, "avoid_links": ["I_2_3>I_2_4"]}),
            {"t": 9, "type": "message_dropped", "sender": "s1_ctrl_i_2_3@localhost", "to": "s1_veh_3@localhost",
             "performative": "inform", "protocol": None, "schema": "RouteAdvice", "thread": None, "reason": "unreachable"},
        ],
    )

    run = extract_run(log, INCIDENT, network)
    conversation = run["conversation"]
    agents = run["agents"]

    cfp, advice = conversation["messages"]
    assert agents[cfp[2]] == "ctrl_i_2_2" and agents[cfp[3]] == "unit_tow_1"
    assert conversation["schemas"][cfp[4]] == "CallForProposals"
    assert conversation["threads"][cfp[6]] == "s1_ctrl_i_2_2@localhost/cnp/1"
    assert cfp[7] == DELIVERED
    assert cfp[8] == {"incident_id": "i1", "link": "I_2_1>I_2_2"}
    assert advice[6] == -1 and advice[7] == UNREACHABLE
    (readings,) = conversation["periodic"]
    sender, recipient, schema, latency, runs, lost, dropped = readings
    assert (agents[sender], agents[recipient], conversation["schemas"][schema]) == (
        "sens_i_0_1_i_0_0",
        "ctrl_i_0_0",
        "SensorReading",
    )
    assert latency == 1
    # The lost reading at 4 s was still sent; the gap at 5 s starts a new run.
    assert runs == [[1, 1, 4], [6, 1, 2]]
    assert lost == [4] and dropped == []


@pytest.mark.parametrize(
    ("times", "runs"),
    [
        ([], []),
        ([5], [[5, 1, 1]]),
        ([1, 2, 3, 4], [[1, 1, 4]]),
        ([2, 4, 6, 7, 8], [[2, 2, 3], [7, 1, 2]]),
        ([1, 2, 10, 11, 12], [[1, 1, 2], [10, 1, 3]]),
    ],
)
def test_regular_sends_are_compressed_into_runs(times, runs):
    assert _regular_runs(times) == runs
    expanded = [start + step * i for start, step, count in runs for i in range(count)]
    assert expanded == times


def test_runs_of_different_scenarios_are_not_compared(tmp_path, baseline_run):
    other = write_log(
        tmp_path / "events.jsonl",
        [{"t": 0, "type": "run_started", "scenario": "rush_hour", "policy": "fixed_plan_tuned", "seed": 1}],
    )
    with pytest.raises(ValueError, match="different scenarios"):
        build_replay([baseline_run, other])


def test_a_folder_without_a_log_is_reported(tmp_path):
    with pytest.raises(FileNotFoundError):
        build_replay([tmp_path])


def test_page_embeds_the_data_safely(baseline_run):
    replay = build_replay([baseline_run], labels=["Antes </script> depois"])
    page = render(replay)

    assert DATA_MARKER not in page
    assert "</script> depois" not in page
    assert "Antes <\\/script> depois" in page


@pytest.mark.parametrize(
    ("policy", "label"),
    [
        ("fixed_plan_tuned", "Plano afinado"),
        ("agents_system", "Sistema completo"),
        ("agents_system_compliance30", "Sistema completo, adesão de 30%"),
        ("agents_system_share100", "Sistema completo, 100% ligados"),
        ("something_new", "something_new"),
    ],
)
def test_policies_get_readable_names(policy, label):
    assert policy_label(policy) == label


def test_pedestrians_waiting_and_crossed_follow_the_snapshots(tmp_path):
    network = RoadNetwork(INCIDENT.grid)
    log = write_log(
        tmp_path / "events.jsonl",
        [
            {"t": 0, "type": "run_started", "scenario": "incident", "policy": "fixed_plan_tuned", "seed": 1},
            {"t": 0, "type": "snapshot", "queues": {}, "occupancy": {}, "backlog": 0, "active": 0, "pedestrians": {}},
            {"t": 3, "type": "pedestrians_crossed", "node": "X1", "waits_s": [2, 1]},
            {"t": 5, "type": "snapshot", "queues": {}, "occupancy": {}, "backlog": 0, "active": 0,
             "pedestrians": {"X1": 1, "X2": 3}},
            {"t": 8, "type": "pedestrians_crossed", "node": "X2", "waits_s": [6, 5, 4]},
            {"t": 10, "type": "snapshot", "queues": {}, "occupancy": {}, "backlog": 0, "active": 0,
             "pedestrians": {"X1": 2}},
            {"t": 10, "type": "run_ended", "spawned": 0, "finished": 0, "active": 0},
        ],
    )

    frames = extract_run(log, INCIDENT, network)["frames"]

    # The snapshots count everyone waiting, also those still waiting when the run ends.
    assert frames["waiting"] == [0, 4, 2]
    assert frames["crossed"] == [0, 2, 5]


def test_a_run_without_crossings_has_no_pedestrian_frames(baseline_run):
    frames = build_replay([baseline_run])["runs"][0]["frames"]
    assert "waiting" not in frames and "crossed" not in frames
