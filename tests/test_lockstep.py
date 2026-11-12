"""Tests for lockstep execution with real SPADE agents.

Each run goes through a subprocess, because ``spade.run`` can only be called
once per process. The small cases live in ``lockstep_cases.py``.
"""

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from traffic.metrics import read_events
from traffic.run_baseline import run_fixed_plan
from traffic.scenario import load_scenario

REPO_ROOT = Path(__file__).resolve().parent.parent
CASES = Path(__file__).resolve().parent / "lockstep_cases.py"
RUSH_HOUR = REPO_ROOT / "scenarios" / "rush_hour.json"
SUBPROCESS_TIMEOUT_S = 120


def run_python(*args: str) -> subprocess.CompletedProcess:
    """Run the current interpreter from the repository root."""
    return subprocess.run(
        [sys.executable, *args],
        cwd=REPO_ROOT,
        env={**os.environ, "PYTHONPATH": str(REPO_ROOT)},
        capture_output=True,
        text=True,
        timeout=SUBPROCESS_TIMEOUT_S,
    )


def run_case(name: str) -> dict:
    result = run_python(str(CASES), name)
    assert result.returncode == 0, result.stderr
    line = result.stdout.strip().splitlines()[-1]
    assert line.startswith("RESULT "), result.stdout
    return json.loads(line.removeprefix("RESULT "))


def test_message_takes_the_latency_each_way():
    result = run_case("timing")
    assert result["b"] == [[2, "t0"]]
    assert result["a"] == [[4, "re:t0"]]


def test_sleeping_behaviour_wakes_when_a_message_arrives():
    result = run_case("wake_on_message")
    assert result["b_steps"] == [0, 4]
    assert result["b_received"] == [[4, "t3"]]


def test_disabled_agent_stops_and_its_messages_are_lost():
    result = run_case("disabled_agent")
    assert result["b_steps"] == [0, 1]
    assert result["b_received"] == []
    assert result["dropped"] == ["unreachable", "unreachable"]


def test_plain_spade_behaviour_is_refused():
    assert "SteppedBehaviour" in run_case("plain_behaviour")["refused"]


@pytest.mark.parametrize(
    ("case", "error"),
    [
        ("failing_step", "ValueError: broken step at 3"),
        ("hanging_step", "TimeoutError: Second 1"),
    ],
)
def test_failure_inside_a_step_stops_the_run(case, error):
    result = run_python(str(CASES), case)
    assert result.returncode != 0
    assert error in result.stderr


@pytest.mark.parametrize(
    "plan, failures",
    [
        ("tuned", []),
        # The failing intersection switches to the tuned plan and back.
        ("equal", [{"node": "I_0_1", "start_s": 400, "end_s": 900}]),
    ],
)
def test_fixed_plan_agents_reproduce_the_baseline_exactly(tmp_path, plan, failures):
    data = json.loads(RUSH_HOUR.read_text(encoding="utf-8"))
    data["grid"].update(rows=2, cols=2)
    data["controller_failures"] = failures
    scenario_path = tmp_path / "small.json"
    scenario_path.write_text(json.dumps(data), encoding="utf-8")

    result = run_python(
        "-m", "traffic.run_agents", str(scenario_path),
        "--policy", f"fixed:{plan}", "--seeds", "1", "--output", str(tmp_path),
    )
    assert result.returncode == 0, result.stderr

    run_folder = tmp_path / data["name"] / f"agents_fixed_{plan}" / "seed_1"
    baseline_events = tmp_path / "baseline.jsonl"
    baseline_metrics = run_fixed_plan(
        load_scenario(scenario_path), plan, seed=1, events_path=baseline_events
    )
    kinds = [event["type"] for event in read_events(baseline_events)]
    assert kinds.count("controller_failed") == len(failures)
    assert kinds.count("controller_recovered") == len(failures)

    def without_header(path):
        return [event for event in read_events(path) if event["type"] != "run_started"]

    assert without_header(run_folder / "events.jsonl") == without_header(
        baseline_events
    )
    agent_metrics = json.loads((run_folder / "metrics.json").read_text())
    assert agent_metrics == baseline_metrics
