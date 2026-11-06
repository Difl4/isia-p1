"""Entry point for running SPADE agents with reliable failure reporting.

``spade.run`` gets in the way of automated runs in three ways:

* It logs exceptions raised by the main coroutine and still exits with code 0.
* Agents wait indefinitely when no XMPP server is listening.
* Its embedded server exits without a message when the port is already in use.

``run_checked`` avoids all three.
"""

import asyncio
import socket
from collections.abc import Awaitable, Callable

import spade

XMPP_HOST = "localhost"
XMPP_CLIENT_PORT = 5222


def xmpp_server_running(
    host: str = XMPP_HOST, port: int = XMPP_CLIENT_PORT, timeout: float = 0.5
) -> bool:
    """Check whether a server is accepting connections.

    Args:
        host: Host to connect to.
        port: TCP port to connect to.
        timeout: Seconds to wait for the connection.

    Returns:
        True if the connection succeeds, False otherwise.
    """
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False


def run_checked(
    main: Callable[[], Awaitable[None]], *, timeout: float | None = None
) -> None:
    """Run a coroutine function under SPADE and propagate its failure.

    Uses the XMPP server already listening on the client port, such as one
    started with ``spade run``, and starts the embedded server otherwise.

    Call this at most once per process, because ``spade.run`` closes its event
    loop when it finishes.

    Args:
        main: Coroutine function that starts the agents and waits for them.
        timeout: Maximum duration of the run in seconds, or None for no limit.

    Raises:
        TimeoutError: If the run exceeds ``timeout``.
        Exception: Whatever ``main`` raised.
    """
    failures: list[Exception] = []

    async def guarded() -> None:
        try:
            await asyncio.wait_for(main(), timeout)
        except Exception as exc:
            failures.append(exc)
            raise

    spade.run(guarded(), embedded_xmpp_server=not xmpp_server_running())

    if failures:
        raise failures[0]
