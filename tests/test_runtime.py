"""Tests for the environment and for failure reporting in ``traffic.runtime``.

Runs that go through SPADE use a subprocess, because ``spade.run`` can only be
called once per process.
"""

import socket
import subprocess
import sys
from pathlib import Path

from traffic.runtime import xmpp_server_running

REPO_ROOT = Path(__file__).resolve().parent.parent
SUBPROCESS_TIMEOUT_S = 60


def run_python(*args: str) -> subprocess.CompletedProcess:
    """Run the current interpreter from the repository root."""
    return subprocess.run(
        [sys.executable, *args],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        timeout=SUBPROCESS_TIMEOUT_S,
    )


def test_smoke_test_passes():
    result = run_python("-m", "traffic.smoke")
    assert result.returncode == 0, result.stderr
    assert "Smoke test passed" in result.stdout


def test_exception_gives_nonzero_exit_code():
    result = run_python(
        "-c",
        "from traffic.runtime import run_checked\n"
        "async def main():\n"
        "    raise ValueError('boom')\n"
        "run_checked(main)\n",
    )
    assert result.returncode != 0
    assert "boom" in result.stderr


def test_timeout_gives_nonzero_exit_code():
    result = run_python(
        "-c",
        "import asyncio\n"
        "from traffic.runtime import run_checked\n"
        "async def main():\n"
        "    await asyncio.sleep(60)\n"
        "run_checked(main, timeout=0.5)\n",
    )
    assert result.returncode != 0
    assert "TimeoutError" in result.stderr


def test_server_detection_follows_the_port_state():
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        listener.listen()
        port = listener.getsockname()[1]
        assert xmpp_server_running("127.0.0.1", port)
    assert not xmpp_server_running("127.0.0.1", port)


def test_spade_bdi_is_importable():
    result = run_python("-c", "from spade_bdi.bdi import BDIAgent")
    assert result.returncode == 0, result.stderr
