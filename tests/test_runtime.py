"""Tests for the environment and for failure reporting in ``traffic.mas.runtime``.

Runs that go through SPADE use a subprocess, because ``spade.run`` can only be
called once per process.
"""

import socket

from traffic.mas.runtime import xmpp_server_running

from support import run_python


def test_smoke_test_passes():
    result = run_python("-m", "traffic.mas.smoke")
    assert result.returncode == 0, result.stderr
    assert "Smoke test passed" in result.stdout


def test_exception_gives_nonzero_exit_code():
    result = run_python(
        "-c",
        "from traffic.mas.runtime import run_checked\n"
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
        "from traffic.mas.runtime import run_checked\n"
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
