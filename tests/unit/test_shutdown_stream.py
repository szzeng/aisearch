from __future__ import annotations

import asyncio
import threading
from pathlib import Path

import pytest

from photo_search.api import files


def test_opened_file_closes_if_headers_cannot_be_sent() -> None:
    from io import BytesIO

    stream = BytesIO(b"test")
    response = files.OpenedFileResponse(stream, length=4, status_code=200, headers={})

    async def reject_headers(message):
        assert message["type"] == "http.response.start"
        raise RuntimeError("interrupted headers")

    with pytest.raises(RuntimeError, match="interrupted headers"):
        asyncio.run(response({"type": "http", "asgi": {"spec_version": "2.4"}}, None, reject_headers))
    assert stream.closed


def test_slow_open_does_not_block_loop_and_cancel_closes_file(monkeypatch) -> None:
    entered, release = threading.Event(), threading.Event()

    class Stream:
        closed = False

        def close(self):
            self.closed = True

    stream = Stream()

    def slow_open(*_args):
        entered.set()
        assert release.wait(5)
        return stream

    monkeypatch.setattr(files, "open", slow_open, raising=False)

    async def exercise():
        iterator = files.stream_file(Path("synthetic"))
        task = asyncio.create_task(anext(iterator))
        assert await asyncio.to_thread(entered.wait, 2)
        task.cancel()
        await asyncio.sleep(0.05)
        assert not task.done()
        release.set()
        try:
            await task
        except asyncio.CancelledError:
            pass
        else:
            raise AssertionError("cancelled stream returned")
        assert stream.closed

    asyncio.run(exercise())


@pytest.mark.parametrize("stage", ["open", "send"])
def test_asgi_disconnect_waits_for_io_and_closes_stream(monkeypatch, stage) -> None:
    entered, release = threading.Event(), threading.Event()

    class Stream:
        closed = False

        def read(self, _size):
            return b"x"

        def close(self):
            self.closed = True

    stream = Stream()

    def open_file(*_args):
        if stage == "open":
            entered.set()
            assert release.wait(5)
        return stream

    monkeypatch.setattr(files, "open", open_file, raising=False)

    async def exercise():
        response = files.FileStreamingResponse(files.stream_file(Path("synthetic")))
        async def send(message):
            if stage == "send" and message["type"] == "http.response.body":
                entered.set()
                await asyncio.Event().wait()

        async def receive():
            assert await asyncio.to_thread(entered.wait, 2)
            return {"type": "http.disconnect"}

        task = asyncio.create_task(response({"type": "http", "asgi": {"spec_version": "2.3"}}, receive, send))
        assert await asyncio.to_thread(entered.wait, 2)
        await asyncio.sleep(0.1)
        if stage == "open":
            assert not task.done()
            release.set()
        await asyncio.wait_for(task, 2)
        assert stream.closed

    try:
        asyncio.run(exercise())
    finally:
        release.set()


def test_cancelled_stream_waits_for_read_before_closing(monkeypatch) -> None:
    entered, release = threading.Event(), threading.Event()

    class Stream:
        closed = False

        def read(self, _size):
            entered.set()
            assert release.wait(5)
            assert not self.closed
            return b"x"

        def close(self):
            self.closed = True

    stream = Stream()
    monkeypatch.setattr(files, "open", lambda *_args: stream, raising=False)

    async def exercise():
        iterator = files.stream_file(Path("synthetic"))
        task = asyncio.create_task(anext(iterator))
        assert await asyncio.to_thread(entered.wait, 2)
        task.cancel()
        await asyncio.sleep(0.05)
        assert not task.done()
        assert not stream.closed
        release.set()
        try:
            await task
        except asyncio.CancelledError:
            pass
        else:
            raise AssertionError("cancelled stream returned")
        assert stream.closed

    asyncio.run(exercise())


def test_cancellation_during_close_waits_and_remains_cancelled(monkeypatch) -> None:
    entered, release = threading.Event(), threading.Event()

    class Stream:
        closed = False

        def read(self, _size):
            return b""

        def close(self):
            entered.set()
            assert release.wait(5)
            self.closed = True

    stream = Stream()
    monkeypatch.setattr(files, "open", lambda *_args: stream, raising=False)

    async def exercise():
        task = asyncio.create_task(anext(files.stream_file(Path("synthetic"))))
        assert await asyncio.to_thread(entered.wait, 2)
        task.cancel()
        await asyncio.sleep(0)
        task.cancel()
        await asyncio.sleep(0.05)
        assert not task.done()
        release.set()
        with pytest.raises(asyncio.CancelledError):
            await task
        assert stream.closed

    try:
        asyncio.run(exercise())
    finally:
        release.set()
