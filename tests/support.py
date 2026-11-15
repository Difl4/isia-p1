"""Paths and helpers shared by the tests."""

import os
import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
SCENARIOS = REPO_ROOT / "scenarios"
RUSH_HOUR = SCENARIOS / "rush_hour.json"
SUBPROCESS_TIMEOUT_S = 120


def run_python(*args: str, timeout: float = SUBPROCESS_TIMEOUT_S) -> subprocess.CompletedProcess:
    """Run the current interpreter from the repository root.

    Runs with SPADE go through a subprocess, because ``spade.run`` can only be
    called once per process.

    Args:
        *args: The interpreter's arguments, such as ``"-m", "traffic.mas.smoke"``.
        timeout: Seconds before the run is stopped and the test fails.

    Returns:
        The finished process, with its output captured as text.
    """
    return subprocess.run(
        [sys.executable, *args],
        cwd=REPO_ROOT,
        env={**os.environ, "PYTHONPATH": str(REPO_ROOT)},
        capture_output=True,
        text=True,
        timeout=timeout,
    )
