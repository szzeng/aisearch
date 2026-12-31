"""Opt-in tag maintenance within the lifetime of the app's data-root lease."""

from __future__ import annotations

import logging
import threading
from contextlib import closing

from photo_search.catalog.db import Catalog

logger = logging.getLogger(__name__)


class TagIncrementalWorker:
    def __init__(self, catalog: Catalog, identity: str, stop: threading.Event) -> None:
        self._root = catalog.data_root
        info = catalog.db_path.stat()
        self._file = (info.st_dev, info.st_ino)
        self._identity = identity
        self._stop = stop
        self._thread = threading.Thread(target=self._run, name="tag-incremental", daemon=True)

    def start(self) -> None:
        self._thread.start()

    def close(self) -> bool:
        # The shared stop event has already been set by ApiContext.close. The
        # existing deferred cleanup joins in-flight reads before releasing the root.
        return not self._thread.is_alive()

    def _run(self) -> None:
        from photo_search.runtime.background_slot import foreground_model_waiting
        from photo_search.tags.incremental import IncrementalRunner

        def yield_to_foreground() -> bool:
            return self._stop.is_set() or foreground_model_waiting()

        while not self._stop.is_set():
            try:
                with Catalog.open(
                    data_root=self._root, create=False, expected_identity=self._file
                ) as catalog:
                    with closing(
                        IncrementalRunner(catalog, batch_size=32, should_yield=yield_to_foreground)
                    ) as runner:
                        if runner.identity != self._identity:
                            return
                        while not self._stop.is_set():
                            progressed = runner.run_once()
                            self._stop.wait(0.1 if progressed else 3.0)
            except Exception:
                logger.warning("incremental tag maintenance deferred", exc_info=True)
                self._stop.wait(30.0)
