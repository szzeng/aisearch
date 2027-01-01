"""One bounded worker for user-initiated PersonService writes."""

from __future__ import annotations

import logging
import threading
from collections import deque
from collections.abc import Callable
from concurrent.futures import Future
from typing import Any

from photo_search.api.errors import ApiError
from photo_search.ingestion.service import CatalogService
from photo_search.persons.service import PersonService
from photo_search.runtime.resource_lifecycle import close_owned_resource

logger = logging.getLogger("photo_search.api")

MAX_PENDING_PERSON_WRITES = 4
PERSON_WRITE_CLOSE_GRACE_SECONDS = 5.0
# Statistics are optional display persistence, not manual catalog facts.
_AUXILIARY_OPERATIONS = frozenset({
    "source_statistics_reserve", "source_statistics_save", "effective_time_backfill_batch",
})
_MAX_CONSECUTIVE_USER_WRITES = 2
_PLACE_OPERATIONS = {
    "place_create": "create_place",
    "place_patch": "patch_place",
    "place_assignment": "write_assignment",
    "place_batch": "write_batch",
}
_WRITE_OPERATIONS = frozenset({
    "create_person_from_face",
    "decide_face_mappings",
    "edit_face_assignments",
    "merge",
    "regroup_faces",
    "rename",
    "set_face_assignment",
    "set_visibility",
    "split",
})


_CATALOG_OPERATIONS = {
    "tag_create": ("tags.edit", "create"),
    "tag_update": ("tags.edit", "update"),
    "tag_decide": ("tags.edit", "decision"),
    "tag_recognition": ("tags.recognition", "control"),
    "source_statistics_reserve": ("source_statistics", "reserve"),
    "source_statistics_save": ("source_statistics", "save"),
    "effective_time_backfill_batch": ("taken_time.effective_catalog", "run_background_batch"),
    "baidu_coordinate_save": ("baidu_coordinates", "save_batch"),
    "baidu_coordinate_automatic": ("baidu_coordinates", "set_automatic"),
    "favorite": ("favorites", "set_favorite"),
    "favorites_batch": ("favorites", "set_favorites_batch"),
    "photo_collection_create": ("photo_collections", "create_collection"),
    "photo_event_save": (None, "photo_event_save"),
    "photo_event_cover": (None, "photo_event_cover"),
    "photo_event_hide": (None, "photo_event_hide"),
    "photo_event_restore": (None, "photo_event_restore"),
    "photo_event_keep": (None, "photo_event_keep"),
    "photo_event_home": ("api.photo_events_home_base", "update_setting"),
    "photo_collection_rename": ("photo_collections", "rename_collection"),
    "photo_collection_delete": ("photo_collections", "delete_collection"),
    "photo_collection_members": ("photo_collections", "edit_members"),
    "photo_smart_create": ("photo_smart_collections", "create_collection"),
    "photo_smart_replace": ("photo_smart_collections", "replace_rule"),
    "photo_smart_publish": ("photo_smart_collections", "publish_candidates"),
    "photo_smart_refresh": (None, "photo_smart_refresh"),
    "photo_smart_rename": ("photo_smart_collections", "rename_collection"),
    "photo_smart_delete": ("photo_smart_collections", "delete_collection"),
    "photo_smart_exclusion": ("photo_smart_collections", "set_exclusion"),
    "person_collection_create": ("persons.collections", "create_collection"),
    "person_collection_rename": ("persons.collections", "rename_collection"),
    "person_collection_delete": ("persons.collections", "delete_collection"),
    "person_collection_members": ("persons.collections", "edit_members"),
    "person_collection_faces": ("persons.collections", "edit_face_members"),
    "person_cover": ("persons.albums", "set_cover"),
    "inbox_visibility": ("persons.albums", "set_inbox_visibility"),
    "source_rename": (None, "rename_source"),
    "source_register": (None, "register_source"),
}


def catalog_write_busy() -> ApiError:
    return ApiError(
        "CATALOG_WRITE_BUSY", "the catalog write worker is not accepting requests right now",
        status=503, details={"retryable": True}, headers={"Retry-After": "1"},
    )


def _dispatch(service: CatalogService, operation: str, parameters: dict[str, Any]) -> dict[str, Any]:
    if operation in _WRITE_OPERATIONS:
        return getattr(PersonService(service.catalog), operation)(**parameters)
    if operation in _PLACE_OPERATIONS:
        from photo_search.places.service import PlaceService

        answer = getattr(PlaceService(service.catalog), _PLACE_OPERATIONS[operation])(**parameters)
        return answer[0] if operation == "place_patch" else answer
    module, name = _CATALOG_OPERATIONS[operation]
    if operation == "photo_smart_refresh":
        return parameters.pop("runner").submit(catalog=service.catalog, **parameters)
    if operation in {"photo_event_save", "photo_event_cover", "photo_event_hide", "photo_event_restore", "photo_event_keep"}:
        discovery = parameters.pop("discovery")
        method = {"photo_event_save": discovery.commit_save, "photo_event_cover": discovery.set_cover,
                  "photo_event_hide": discovery.hide, "photo_event_restore": discovery.restore_ignored,
                  "photo_event_keep": discovery.restore_suppressed}[operation]
        return method(service.catalog, **parameters)
    if module is None:
        return getattr(service, name)(**parameters)
    from importlib import import_module

    function = getattr(import_module(f"photo_search.{module}"), name)
    if module == "source_statistics":
        guard = parameters.pop("_statistics_guard", None)
        connection = service.catalog.connection
        timeout = int(connection.execute("PRAGMA busy_timeout").fetchone()[0])
        try:
            connection.execute("PRAGMA busy_timeout=100")
            if guard is not None:
                with guard() as allowed:
                    if not allowed:
                        return {"saved": False, "reason": "refresh_changed"}
                    return function(service.catalog, **parameters)
            return function(service.catalog, **parameters)
        finally:
            connection.execute(f"PRAGMA busy_timeout={timeout}")
    return function(service.catalog, **parameters)


def person_write_busy() -> ApiError:
    return ApiError(
        "PERSON_WRITE_BUSY",
        "the person write worker is not accepting requests right now",
        status=503,
        details={"retryable": True},
        headers={"Retry-After": "1"},
    )


class PersonWriteWorker:
    def __init__(self, service_factory: Callable[[], CatalogService]) -> None:
        self._service_factory = service_factory
        self._condition = threading.Condition()
        self._pending: deque[tuple[str, dict[str, Any], Future[dict[str, Any]]]] = deque()
        self._thread: threading.Thread | None = None
        self._stopping = False
        self._consecutive_user_writes = 0

    def submit(self, operation: str, **parameters: Any) -> Future[dict[str, Any]]:
        if (operation not in _WRITE_OPERATIONS and operation not in _CATALOG_OPERATIONS
                and operation not in _PLACE_OPERATIONS):
            raise ValueError(f"unsupported person write operation: {operation}")
        with self._condition:
            auxiliary = operation in _AUXILIARY_OPERATIONS
            if (self._stopping or len(self._pending) >= MAX_PENDING_PERSON_WRITES
                    or (auxiliary and len(self._pending) >= MAX_PENDING_PERSON_WRITES - 1)):
                raise (person_write_busy() if operation in _WRITE_OPERATIONS else catalog_write_busy())
            if self._thread is None:
                # If the server loop exits after deferred shutdown, accepted writes still
                # need to finish before the process can exit and release its data-root lease.
                thread = threading.Thread(target=self._run, name="photo-search-person-write", daemon=False)
                thread.start()
                self._thread = thread
            result: Future[dict[str, Any]] = Future()
            # Acceptance commits to running this task even if its HTTP waiter is cancelled.
            result.set_running_or_notify_cancel()
            self._pending.append((operation, parameters, result))
            self._condition.notify()
            return result

    def stop(self) -> threading.Thread | None:
        """Refuse further tasks and wake the worker to drain accepted tasks and close."""
        with self._condition:
            self._stopping = True
            self._condition.notify()
            return self._thread

    def close(self, *, timeout: float = PERSON_WRITE_CLOSE_GRACE_SECONDS) -> bool:
        thread = self.stop()
        if thread is None:
            return True
        thread.join(timeout=timeout)
        return not thread.is_alive()

    def _run(self) -> None:
        service: CatalogService | None = None
        try:
            while True:
                with self._condition:
                    self._condition.wait_for(lambda: self._pending or self._stopping)
                    if not self._pending:
                        break
                    # Preserve FIFO within each class; periodically run optional work
                    # even under continuous user traffic. Never interrupt active work.
                    auxiliary_index = next((i for i, item in enumerate(self._pending)
                                            if item[0] in _AUXILIARY_OPERATIONS), None)
                    user_index = next((i for i, item in enumerate(self._pending)
                                       if item[0] not in _AUXILIARY_OPERATIONS), None)
                    if auxiliary_index is not None and (user_index is None or
                            self._consecutive_user_writes >= _MAX_CONSECUTIVE_USER_WRITES):
                        index = auxiliary_index
                        self._consecutive_user_writes = 0
                    else:
                        index = user_index
                        self._consecutive_user_writes += 1
                    assert index is not None
                    operation, parameters, result = self._pending[index]
                    del self._pending[index]
                try:
                    if service is None:
                        service = self._service_factory()
                    answer = _dispatch(service, operation, parameters)
                except BaseException as error:
                    result.set_exception(error)
                else:
                    result.set_result(answer)
        finally:
            if service is not None:
                close_owned_resource(
                    service,
                    on_failure=lambda error: logger.warning(
                        "closing the person write catalog failed; retaining it for retry: %s", error,
                    ),
                )
