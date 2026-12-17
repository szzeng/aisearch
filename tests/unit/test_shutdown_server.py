from __future__ import annotations

import asyncio
import signal
import threading
from types import SimpleNamespace

import pytest
import uvicorn

from photo_search.__main__ import _ShutdownAwareServer


def test_shutdown_signal_notifies_before_server_exit_and_is_idempotent() -> None:
    stop = threading.Event()
    stop.set()  # A previously requested context close must not suppress server exit.
    server = _ShutdownAwareServer(uvicorn.Config(lambda *_: None, log_config=None), stop)
    try:
        server.handle_exit(signal.SIGINT, None)
        server.handle_exit(signal.SIGINT, None)
        assert stop.is_set()
        assert server.should_exit
        assert not server.force_exit
        assert len(server._captured_signals) == 1
    finally:
        server._finished.set()


@pytest.mark.parametrize("completed", [True, False])
def test_replayed_interrupt_is_only_suppressed_after_shutdown(monkeypatch, completed) -> None:
    def interrupted(server):
        server._captured_signals.append(signal.SIGINT)
        server._shutdown_succeeded = completed
        raise KeyboardInterrupt

    monkeypatch.setattr(uvicorn.Server, "run", interrupted)
    server = _ShutdownAwareServer(uvicorn.Config(lambda *_: None, log_config=None), threading.Event())
    if completed:
        server.run()
    else:
        with pytest.raises(KeyboardInterrupt):
            server.run()


@pytest.mark.parametrize("failed", [True, False])
def test_shutdown_failure_is_not_treated_as_success(monkeypatch, failed) -> None:
    async def shutdown(_server, sockets=None):
        pass

    monkeypatch.setattr(uvicorn.Server, "shutdown", shutdown)
    server = _ShutdownAwareServer(uvicorn.Config(lambda *_: None, log_config=None), threading.Event())
    server.lifespan = SimpleNamespace(shutdown_failed=failed, error_occurred=False)
    asyncio.run(server.shutdown())
    assert server._shutdown_succeeded is not failed


@pytest.mark.parametrize("tracked", ["connections", "tasks"])
def test_windows_stalled_listener_does_not_skip_live_requests(monkeypatch, caplog, tracked) -> None:
    monkeypatch.setattr("photo_search.__main__.sys.platform", "win32")

    class Listener:
        _active_count = 1

        async def wait_closed(self):
            await asyncio.Event().wait()

    async def exercise() -> None:
        server = _ShutdownAwareServer(uvicorn.Config(lambda *_: None, log_config=None), threading.Event())
        server.servers = [Listener()]
        connection = SimpleNamespace()
        # Either kind of live server work keeps shutdown waiting.
        pending = getattr(server.server_state, tracked)
        pending.add(id(connection))
        waiting = asyncio.create_task(server._wait_tasks_to_complete())
        await asyncio.sleep(1.2)
        assert not waiting.done()
        pending.clear()
        await asyncio.wait_for(waiting, 2)
        assert "without HTTP connections or tasks" in caplog.text
        assert "transport count=1" in caplog.text

    asyncio.run(exercise())
