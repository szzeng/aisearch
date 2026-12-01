"""In-process cooperative pause control for a single refresh worker."""

from __future__ import annotations

import threading
from collections.abc import Callable


class RefreshPause:
    """A request never blocks; only the worker waits at a safe checkpoint.

    The optional lease callback runs outside the condition lock and must use its
    own short transaction. It runs before waiting, periodically, and after wake.
    """

    def __init__(self) -> None:
        self._condition = threading.Condition()
        self._requested = threading.Event()
        self._state = "RUNNING"
        self._closed = False

    def state(self) -> str:
        with self._condition:
            return self._state

    def requested(self) -> bool:
        return self._requested.is_set()

    def pause(self) -> None:
        with self._condition:
            if not self._closed and self._state == "RUNNING":
                self._state = "PAUSING"
                self._requested.set()

    def resume(self) -> None:
        with self._condition:
            self._state = "RUNNING"
            self._requested.clear()
            self._condition.notify_all()

    def close(self) -> None:
        with self._condition:
            self._closed = True
            self._state = "RUNNING"
            self._requested.clear()
            self._condition.notify_all()

    def checkpoint(
        self,
        *,
        lease_check: Callable[[], None] | None = None,
        interval: float = 1.0,
    ) -> None:
        with self._condition:
            if self._closed or self._state == "RUNNING":
                return
        while True:
            with self._condition:
                if self._closed:
                    return
            if lease_check is not None:
                lease_check()
            with self._condition:
                if self._closed or self._state == "RUNNING":
                    return
                self._state = "PAUSED"
                self._condition.wait(timeout=max(0.01, float(interval)))
