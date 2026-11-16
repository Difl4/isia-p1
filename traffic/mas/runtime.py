"""Entry point for running SPADE agents with reliable failure reporting.

``spade.run`` gets in the way of automated runs in four ways:

* It logs exceptions raised by the main coroutine and still exits with code 0.
* Agents wait indefinitely when no XMPP server is listening.
* Its embedded server exits without a message when the port is already in use.
* Its embedded server always uses port 5222, which may belong to another
  XMPP server installed on the machine.

``run_checked`` avoids all four. The client port comes from the environment
variable ``TRAFFIC_XMPP_PORT`` (5222 by default), and every agent must be
created with ``port=XMPP_CLIENT_PORT`` so that it connects to the same server.
"""

import asyncio
import os
import socket
from collections.abc import Awaitable, Callable

import spade

XMPP_HOST = "localhost"
XMPP_CLIENT_PORT = int(os.environ.get("TRAFFIC_XMPP_PORT", "5222"))
# Server-to-server port of the embedded server. Keeping the usual distance from
# the client port (5222 -> 5269) avoids clashing with a system server on 5269.
XMPP_SERVER_PORT = int(
    os.environ.get("TRAFFIC_XMPP_SERVER_PORT", str(XMPP_CLIENT_PORT + 47))
)

# Seconds the embedded server gets to stop once the run is over.
SERVER_STOP_TIMEOUT_S = 5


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


async def _with_embedded_server(main: Awaitable[None]) -> None:
    """Run ``main`` with an in-memory XMPP server on the configured ports."""
    from concurrent.futures import ThreadPoolExecutor

    import attrs
    import loguru
    from pyjabber import AppConfig
    from pyjabber.server import Server
    from pyjabber.server_parameters import Parameters

    loguru.logger.remove()  # The server logs every stanza otherwise.
    server = Server(
        Parameters(
            host=XMPP_HOST,
            client_port=XMPP_CLIENT_PORT,
            server_port=XMPP_SERVER_PORT,
            database_in_memory=True,
        )
    )
    # pyjabber hashes passwords in a pool of processes, one per core, and never
    # shuts it down. The workers start after the server opens its ports, so
    # they inherit the listening sockets: if this process is killed, as when a
    # test times out, they live on holding the port and answering nobody, and
    # every later run hangs. A pool of threads dies with the process, and is
    # fast enough, because the hash releases the GIL.
    config = AppConfig.app_config
    config.process_pool_exe.shutdown(wait=False)
    AppConfig.app_config = attrs.evolve(
        config, process_pool_exe=ThreadPoolExecutor(thread_name_prefix="xmpp-hash")
    )
    task = asyncio.create_task(server.start())
    ready = asyncio.create_task(server.ready.wait())
    await asyncio.wait({task, ready}, return_when=asyncio.FIRST_COMPLETED)
    if not ready.done():
        ready.cancel()
        task.result()  # Raises the reason the server could not start.
        raise RuntimeError("The embedded XMPP server stopped before it was ready")
    try:
        await main
    finally:
        # On cancel, pyjabber waits for its listeners to close, which since
        # Python 3.12 means waiting for every client connection to close. A
        # client that never disconnects, such as an agent taken out of the run,
        # would keep this process alive for ever after the results are out.
        task.cancel()
        try:
            await asyncio.wait_for(task, SERVER_STOP_TIMEOUT_S)
        except (asyncio.CancelledError, asyncio.TimeoutError):
            # Before Python 3.11, asyncio.TimeoutError is not the built-in one.
            pass
        AppConfig.app_config.process_pool_exe.shutdown(wait=False, cancel_futures=True)


def run_checked(
    main: Callable[[], Awaitable[None]], *, timeout: float | None = None
) -> None:
    """Run a coroutine function under SPADE and propagate its failure.

    Uses the XMPP server already listening on ``XMPP_CLIENT_PORT``, such as one
    started with ``spade run --client_port <port>``, and starts an embedded
    in-memory server on that port otherwise.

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
    embedded = not xmpp_server_running()

    async def guarded() -> None:
        try:
            run = asyncio.wait_for(main(), timeout)
            if embedded:
                await _with_embedded_server(run)
            else:
                await run
        except Exception as exc:
            failures.append(exc)
            raise

    spade.run(guarded(), embedded_xmpp_server=False)

    if failures:
        raise failures[0]
