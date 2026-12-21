"""Short-lived handoff for RAW artifacts encoded but not yet published."""
from __future__ import annotations

import threading
from collections.abc import Callable, Iterable
from pathlib import Path

_condition = threading.Condition()
_pending: set[str] = set()


def _key(path: str | Path) -> str:
    return str(path)


def any_pending(paths: Iterable[str | Path]) -> bool:
    with _condition:
        return any(_key(path) in _pending for path in paths)


def try_register(paths: Iterable[str | Path]) -> bool:
    with _condition:
        keys = {_key(path) for path in paths}
        if keys & _pending:
            return False
        _pending.update(keys)
        return True


def finish(paths: Iterable[str | Path]) -> None:
    with _condition:
        _pending.difference_update(_key(path) for path in paths)
        _condition.notify_all()


def wait(paths: Iterable[str | Path], check: Callable[[], None] | None = None) -> None:
    keys = {_key(path) for path in paths}
    while True:
        from photo_search.media.raw_cr2 import check_scheduling_context

        check_scheduling_context()
        if check is not None:
            pause = getattr(check, "raw_pause_control", None)
            if pause is not None and pause.requested():
                pause.checkpoint(lease_check=check, interval=0.1)
            check()
        with _condition:
            if not keys.intersection(_pending):
                return
            _condition.wait(timeout=0.1)


def reserve(paths: Iterable[str | Path], check: Callable[[], None] | None = None) -> None:
    """Reserve artifact records through a final cache/failure decision."""
    keys = {_key(path) for path in paths}
    while True:
        from photo_search.media.raw_cr2 import check_scheduling_context

        check_scheduling_context()
        if check is not None:
            pause = getattr(check, "raw_pause_control", None)
            if pause is not None and pause.requested():
                pause.checkpoint(lease_check=check, interval=0.1)
            check()
        with _condition:
            if not keys.intersection(_pending):
                _pending.update(keys)
                return
            _condition.wait(timeout=0.1)
