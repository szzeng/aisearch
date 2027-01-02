"""Opt-in tag maintenance within the lifetime of the app's data-root lease."""

from __future__ import annotations

import logging
import threading
from contextlib import closing

from photo_search.catalog.db import Catalog

logger = logging.getLogger(__name__)


class TagIncrementalWorker:
    def __init__(self, catalog: Catalog, identity: str, stop: threading.Event, lock, retire) -> None:
        self._root = catalog.data_root
        info = catalog.db_path.stat()
        self._file = (info.st_dev, info.st_ino)
        self._identity = identity
        self._stop = stop
        self._lock = lock
        self._retire = retire
        self._wake = threading.Event()
        self._thread = threading.Thread(target=self._run, name="tag-incremental", daemon=True)

    def start(self) -> None:
        self._thread.start()

    def wake(self) -> None:
        # Called while the context lifecycle lock is held.
        self._wake.set()

    def close(self) -> bool:
        self._wake.set()
        return not self._thread.is_alive()

    def _run(self) -> None:
        from photo_search.runtime.background_slot import foreground_model_waiting
        from photo_search.tags import recognition
        from photo_search.tags.incremental import IncrementalRunner
        from photo_search.tags.runs import TagRunner

        def yield_to_foreground() -> bool:
            return self._stop.is_set() or foreground_model_waiting()

        while not self._stop.is_set():
            try:
                with Catalog.open(
                    data_root=self._root, create=False, expected_identity=self._file
                ) as catalog:
                    with closing(IncrementalRunner(
                        catalog, batch_size=32, should_yield=yield_to_foreground
                    )) as incremental, closing(TagRunner(
                        catalog, self._identity, batch_size=32, should_yield=yield_to_foreground
                    )) as manual:
                        while not self._stop.is_set():
                            # A wake is consumed before reading state. Retirement checks the
                            # same event under the lock, so a concurrent control cannot be lost.
                            with self._lock:
                                self._wake.clear()
                            with catalog.read_snapshot() as db:
                                identity = db.execute(
                                    "SELECT identity FROM tag_library_identity"
                                ).fetchone()
                                if identity is None or identity[0] != self._identity:
                                    break
                                row = db.execute(
                                    "SELECT batch_id FROM tag_runs WHERE library_id=? AND "
                                    "state NOT IN ('CANCELLED','PUBLISHED') AND "
                                    "state IN ('READY','RUNNING','RETRY')", (self._identity,)
                                ).fetchone()
                                batch = row[0] if row and recognition.can_drive(db, row[0]) else None
                                state = db.execute(
                                    "SELECT enabled,paused FROM tag_incremental_state WHERE singleton=1"
                                ).fetchone()
                                enabled = bool(
                                    state and state[0] and not state[1] and not batch
                                    and recognition.incremental_allowed(db)
                                )
                            if not batch and not enabled:
                                break
                            progressed = False
                            if batch and not yield_to_foreground():
                                # This connection belongs to this worker. A claimed page
                                # writes a lease even if its visible counters stay unchanged.
                                before = catalog.connection.total_changes
                                manual.step(batch)
                                progressed = before != catalog.connection.total_changes
                            elif not batch and enabled:
                                manual.close()
                                progressed = incremental.run_once()
                            # C1 may advance its in-memory Lance locator without changing
                            # the durable row. Keep that reader across these bounded steps.
                            self._wake.wait(0.1 if progressed else 3.0)
                if self._stop.is_set() or self._retire(self):
                    return
            except Exception:
                logger.warning("incremental tag maintenance deferred", exc_info=True)
                with self._lock:
                    retry_now = self._wake.is_set()
                    self._wake.clear()
                if not retry_now and not self._stop.is_set():
                    self._wake.wait(30.0)
