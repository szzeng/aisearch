"""Bounded, cancellable access to the existing background-model RLock."""

from __future__ import annotations

import threading
import time
from collections.abc import Callable, Iterator
from concurrent.futures import CancelledError
from contextlib import contextmanager
from typing import Any

from photo_search.catalog.errors import RUNTIME_CAPABILITY_UNAVAILABLE, CatalogError

MODEL_SLOT_WAIT_SECONDS = 60.0
_WAIT_POLL_SECONDS = 0.1


class BackgroundSlotBusy(TimeoutError):
    """Another background model still owns the shared execution slot."""


class BackgroundSlotCancelled(InterruptedError):
    """The caller stopped before it acquired the shared execution slot."""


@contextmanager
def background_model_slot(
    *, cancel_check: Callable[[], bool] | None = None, timeout: float = MODEL_SLOT_WAIT_SECONDS,
) -> Iterator[None]:
    """Acquire the same reentrant lock as face work; never acquire a database lock here."""
    from photo_search.face.service import BACKGROUND_MODEL_SLOT

    deadline = time.monotonic() + max(0.0, float(timeout))
    # Existing owners must be able to nest even when a search is waiting.
    nested = background_slot_owned_by_current_thread()
    marker_factory = getattr(BACKGROUND_MODEL_SLOT, "priority_marker", None)
    marker = marker_factory() if marker_factory is not None and not nested else None
    acquired = False
    while not acquired:
        if cancel_check is not None and cancel_check():
            raise BackgroundSlotCancelled("background model wait was cancelled")
        marker_acquired = False
        try:
            if marker is not None:
                marker_acquired = marker.acquire(blocking=False)
            # Holding the condition makes the local foreground registration and the
            # nonblocking slot attempt atomic. Never wait for the model with marker held.
            with _foreground_condition:
                eligible = nested or (_foreground_waiters == 0 and (marker is None or marker_acquired))
                if eligible:
                    acquired = BACKGROUND_MODEL_SLOT.acquire(blocking=False)
        finally:
            if marker_acquired:
                try:
                    marker.release()
                except BaseException:
                    if acquired:
                        BACKGROUND_MODEL_SLOT.release()
                    raise
        if acquired:
            break
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise BackgroundSlotBusy("background model slot is busy")
        with _foreground_condition:
            _foreground_condition.wait(timeout=min(0.1, remaining))
    try:
        if cancel_check is not None and cancel_check():
            raise BackgroundSlotCancelled("background model wait was cancelled")
        yield
    finally:
        BACKGROUND_MODEL_SLOT.release()


def background_slot_owned_by_current_thread() -> bool:
    """Check ownership without initializing CUDA or waiting for the shared slot."""
    from photo_search.face.service import BACKGROUND_MODEL_SLOT

    owner_check = getattr(BACKGROUND_MODEL_SLOT, "owned_by_current_thread", None)
    if owner_check is None:
        owner_check = getattr(BACKGROUND_MODEL_SLOT, "_is_owned", None)
    return bool(owner_check()) if callable(owner_check) else False


_foreground_condition = threading.Condition()
_foreground_waiters = 0
_foreground_intent_local = threading.local()


class _ForegroundWait:
    def __init__(self, cancel_check: Callable[[], bool]) -> None:
        self.cancel_check = cancel_check
        self.deadline: float | None = None


@contextmanager
def cancel_foreground_waits_when(cancel_check: Callable[[], bool]) -> Iterator[None]:
    """Share a lazy admission deadline and cancellation across a request."""
    previous = getattr(_foreground_intent_local, "wait", None)
    _foreground_intent_local.wait = _ForegroundWait(cancel_check)
    try:
        yield
    finally:
        _foreground_intent_local.wait = previous


def _acquire_foreground(lock: Any, deadline: float) -> None:
    wait = getattr(_foreground_intent_local, "wait", None)
    cancel_check = None if wait is None else wait.cancel_check
    while True:
        if cancel_check is not None and cancel_check():
            raise CancelledError()
        remaining = max(0.0, deadline - time.monotonic())
        if lock.acquire(timeout=min(_WAIT_POLL_SECONDS, remaining)):
            if cancel_check is not None and cancel_check():
                lock.release()
                raise CancelledError()
            return
        if remaining <= 0:
            raise CatalogError(
                RUNTIME_CAPABILITY_UNAVAILABLE,
                "timed out waiting for the semantic model resources",
                details={"reason": "MODEL_RESOURCE_BUSY", "retryable": True},
            )


def _foreground_deadline() -> float:
    wait = getattr(_foreground_intent_local, "wait", None)
    if wait is not None:
        if wait.deadline is None:
            wait.deadline = time.monotonic() + MODEL_SLOT_WAIT_SECONDS
        return wait.deadline
    intent = getattr(_foreground_intent_local, "active", None)
    if intent is not None and intent.active:
        return intent.deadline
    return time.monotonic() + MODEL_SLOT_WAIT_SECONDS


@contextmanager
def foreground_adapter_lock(lock: Any) -> Iterator[None]:
    """Bound access to adapter state while another thread loads the encoder."""
    _acquire_foreground(lock, _foreground_deadline())
    try:
        yield
    finally:
        lock.release()


def foreground_intent_active() -> bool:
    """Whether this thread still reserves priority for its first model call."""
    intent = getattr(_foreground_intent_local, "active", None)
    return bool(intent is not None and intent.active)


def foreground_model_waiting() -> bool:
    """Check local waiters and cooperating Windows processes without blocking."""
    from photo_search.face.service import BACKGROUND_MODEL_SLOT

    with _foreground_condition:
        if _foreground_waiters > 0:
            return True
    marker_factory = getattr(BACKGROUND_MODEL_SLOT, "priority_marker", None)
    if marker_factory is None:
        return False
    marker = marker_factory()
    if not marker.acquire(blocking=False):
        return True
    marker.release()
    return False


@contextmanager
def foreground_model_slot(*, consume_intent: bool = False) -> Iterator[None]:
    """Wait until the current GPU operation yields; preserve reentrant ownership."""
    from photo_search.face.service import BACKGROUND_MODEL_SLOT

    global _foreground_waiters
    owner_check = getattr(BACKGROUND_MODEL_SLOT, "owned_by_current_thread", None)
    if owner_check is None:
        owner_check = getattr(BACKGROUND_MODEL_SLOT, "_is_owned", lambda: False)
    nested = bool(owner_check())
    marker_factory = getattr(BACKGROUND_MODEL_SLOT, "priority_marker", None)
    marker = marker_factory() if marker_factory is not None and not nested else None
    with _foreground_condition:
        if not nested:
            _foreground_waiters += 1
        _foreground_condition.notify_all()
    acquired = False
    marker_acquired = False
    deadline = _foreground_deadline()
    try:
        if marker is not None:
            _acquire_foreground(marker, deadline)
            marker_acquired = True
        _acquire_foreground(BACKGROUND_MODEL_SLOT, deadline)
        acquired = True
        with _foreground_condition:
            if not nested:
                _foreground_waiters -= 1
            _foreground_condition.notify_all()
        try:
            if consume_intent:
                intent = getattr(_foreground_intent_local, "active", None)
                if intent is not None:
                    intent.release()
            yield
        finally:
            BACKGROUND_MODEL_SLOT.release()
    finally:
        if not acquired and not nested:
            with _foreground_condition:
                _foreground_waiters -= 1
                _foreground_condition.notify_all()
        if marker_acquired:
            marker.release()


class _ForegroundIntent:
    def __init__(self, marker: Any, deadline: float) -> None:
        self.marker = marker
        self.deadline = deadline
        self.active = True

    def release(self) -> None:
        global _foreground_waiters
        if not self.active:
            return
        self.active = False
        try:
            if self.marker is not None:
                self.marker.release()
        finally:
            with _foreground_condition:
                _foreground_waiters -= 1
                _foreground_condition.notify_all()


@contextmanager
def foreground_model_intent() -> Iterator[None]:
    """Keep search priority from adapter resolution until the first model call."""
    from photo_search.face.service import BACKGROUND_MODEL_SLOT

    global _foreground_waiters
    existing = getattr(_foreground_intent_local, "active", None)
    if existing is not None and existing.active:
        yield
        return
    marker_factory = getattr(BACKGROUND_MODEL_SLOT, "priority_marker", None)
    marker = marker_factory() if marker_factory is not None and not background_slot_owned_by_current_thread() else None
    with _foreground_condition:
        _foreground_waiters += 1
        _foreground_condition.notify_all()
    acquired = False
    intent = None
    deadline = _foreground_deadline()
    try:
        if marker is not None:
            _acquire_foreground(marker, deadline)
            acquired = True
        intent = _ForegroundIntent(marker, deadline)
        _foreground_intent_local.active = intent
        yield
    finally:
        if intent is not None:
            intent.release()
            _foreground_intent_local.active = existing
        else:
            if acquired:
                marker.release()
            with _foreground_condition:
                _foreground_waiters -= 1
                _foreground_condition.notify_all()
