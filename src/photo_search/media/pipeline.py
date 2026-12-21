"""Derived-media generation over catalogued assets (P1-03).

The batch is content-addressed and idempotent: a target is an *asset* (a full SHA-256
content identity), the artifact lives at ``<processor_id>/<sha256>`` and an existing
complete artifact is never recomputed. Nothing here writes to the catalog database: the
processing version lives in the path, so a newer version cannot reuse an older file, and
an interrupted run leaves only complete artifacts plus ignorable ``*.tmp`` leftovers.

The original file is only ever opened for reading, and its ``size``/``mtime_ns`` are
checked against the catalog observation before and after the decode, so a thumbnail can
never be published under a content identity the bytes no longer have.
"""

from __future__ import annotations

import shutil
import sqlite3
import time
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from photo_search.catalog.errors import (
    ACCESS_DENIED,
    ASSET_NOT_FOUND,
    DECODE_FAILED,
    DETERMINISTIC_MEDIA_FAILURES,
    DISK_SPACE_INSUFFICIENT,
    FILE_READ_ERROR,
    FORMAT_UNSUPPORTED,
    INPUT_UNSTABLE,
    SOURCE_FILE_MISSING,
    CatalogError,
)
from photo_search.catalog.video import is_video_asset, media_filter_sql
from photo_search.media.cache import MediaCache
from photo_search.media.contract import MediaSpec
from photo_search.media.decode import load_normalized, render_jpeg, render_jpeg_from_source

#: Free space a media batch keeps in reserve before it publishes another artifact
#: (architecture §12.4 item 10: stop and report, never delete data to recover space).
MIN_MEDIA_HEADROOM_BYTES = 64 * 1024 * 1024

STATE_PUBLISHED = "PUBLISHED"
STATE_GENERATED = "GENERATED"
STATE_FAILED = "FAILED"
STATE_UNSUPPORTED = "UNSUPPORTED"
STATE_SOURCE_MISSING = "SOURCE_MISSING"
STATE_INPUT_UNSTABLE = "INPUT_UNSTABLE"
STATE_CACHED_FAILURE = "CACHED_FAILURE"

#: Content facts win over read/availability problems when several locations disagree.
_ERROR_PREFERENCE = {
    DECODE_FAILED: 0,
    FORMAT_UNSUPPORTED: 0,
    FILE_READ_ERROR: 1,
    ACCESS_DENIED: 1,
    SOURCE_FILE_MISSING: 2,
    INPUT_UNSTABLE: 2,
}

_LOCATION_SQL = """
SELECT l.location_id, l.source_id, l.relative_path, l.size, l.mtime_ns, l.availability,
       s.root_path
  FROM file_locations AS l
  JOIN source_roots AS s ON s.source_id = l.source_id
 WHERE l.asset_id = ?
 ORDER BY CASE l.availability WHEN 'PRESENT' THEN 0 ELSE 1 END, l.location_id
"""


def _location_query(
    asset_id: int, source_ids: Sequence[int | None] | None
) -> tuple[str, tuple[Any, ...]]:
    """Return one asset's location query, optionally restricted to build sources."""
    if source_ids is None or None in source_ids:
        return _LOCATION_SQL, (int(asset_id),)
    selected_sources = sorted({int(value) for value in source_ids})
    if not selected_sources:
        return (
            _LOCATION_SQL.replace(" ORDER BY CASE", " AND 0 ORDER BY CASE"),
            (int(asset_id),),
        )
    slots = ",".join("?" for _ in selected_sources)
    sql = _LOCATION_SQL.replace(
        " ORDER BY CASE", f" AND l.source_id IN ({slots}) ORDER BY CASE"
    )
    return sql, (int(asset_id), *selected_sources)


class MediaInterrupted(Exception):
    """The batch stopped early (kill, cancellation hook or Ctrl-C).

    Everything already published stays usable, no temporary file is ever promoted to a
    ready artifact, and re-running the same command finishes the remaining assets.
    """

    def __init__(self, message: str, *, summary: dict[str, Any] | None = None) -> None:
        self.summary = summary or {}
        super().__init__(message)


@dataclass(frozen=True)
class MediaTarget:
    asset_id: int
    sha256: str
    byte_size: int
    photo_checked: bool = False


@dataclass(frozen=True)
class MediaAttempt:
    """Outcome of one asset in one media kind."""

    asset_id: int
    sha256: str
    kind: str
    state: str
    code: str | None = None
    message: str | None = None
    source_format: str | None = None
    width: int | None = None
    height: int | None = None
    orientation: int | None = None
    locations_tried: int = 0
    artifact_path: str | None = None
    bytes_written: int = 0
    duration_ms: int = 0
    failure_recorded: bool = False

    @property
    def ok(self) -> bool:
        return self.state in (STATE_PUBLISHED, STATE_GENERATED)

    def as_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "asset_id": self.asset_id,
            "sha256": self.sha256,
            "kind": self.kind,
            "state": self.state,
            "duration_ms": self.duration_ms,
        }
        if self.code is not None:
            payload["code"] = self.code
        if self.message is not None:
            payload["message"] = self.message
        if self.source_format is not None:
            payload["source_format"] = self.source_format
        if self.width is not None and self.height is not None:
            payload["normalized_width"] = self.width
            payload["normalized_height"] = self.height
        if self.orientation is not None:
            payload["exif_orientation"] = self.orientation
        if self.artifact_path is not None:
            payload["artifact_path"] = self.artifact_path
        if self.bytes_written:
            payload["bytes_written"] = self.bytes_written
        if self.locations_tried:
            payload["locations_tried"] = self.locations_tried
        if self.failure_recorded:
            payload["failure_recorded"] = True
        return payload


def select_targets(
    catalog: Any,
    *,
    asset_ids: Sequence[int] | None = None,
    source_id: int | None = None,
    limit: int | None = None,
) -> list[MediaTarget]:
    """Resolve the assets a batch must consider, in stable ``asset_id`` order.

    Without an explicit list, only assets with at least one ``PRESENT`` position are
    enumerated: an asset whose every position is offline is reported by ``media-status``
    rather than re-listed on every batch run. An explicit ``--asset-id`` is honoured
    whatever the availability is, so a single asset can still be requested (and answered)
    while its source is offline.
    """
    conditions: list[str] = []
    parameters: list[Any] = []
    if asset_ids:
        ids = sorted({int(value) for value in asset_ids})
        placeholders = ", ".join("?" for _ in ids)
        missing = _missing_assets(catalog, ids)
        if missing:
            raise CatalogError(
                ASSET_NOT_FOUND,
                f"asset(s) {missing} do not exist",
                details={"asset_ids": missing},
            )
        conditions.append(f"a.asset_id IN ({placeholders})")
        parameters.extend(ids)
    else:
        conditions.append(
            "EXISTS (SELECT 1 FROM file_locations AS l "
            "WHERE l.asset_id = a.asset_id AND l.availability = 'PRESENT')"
        )
    if source_id is not None:
        conditions.append(
            "EXISTS (SELECT 1 FROM file_locations AS l "
            "WHERE l.asset_id = a.asset_id AND l.source_id = ?)"
        )
        parameters.append(int(source_id))
    photo_filter, photo_parameters = media_filter_sql(asset_alias="a", media_type="photo")
    conditions.append(photo_filter)
    parameters.extend(photo_parameters)
    sql = "SELECT a.asset_id, a.sha256, a.byte_size FROM assets AS a"
    if conditions:
        sql += " WHERE " + " AND ".join(conditions)
    sql += " ORDER BY a.asset_id"
    if limit is not None:
        sql += " LIMIT ?"
        parameters.append(max(int(limit), 0))
    return [
        MediaTarget(
            asset_id=int(row["asset_id"]),
            sha256=str(row["sha256"]),
            byte_size=int(row["byte_size"]),
            photo_checked=True,
        )
        for row in catalog.read_all(sql, tuple(parameters))
    ]


class MediaGenerator:
    """Read the catalog, decode originals read-only and publish derived artifacts."""

    def __init__(
        self,
        catalog: Any,
        *,
        cache: MediaCache,
        data_root: str | Path,
        disk_usage: Callable[[str | Path], Any] | None = None,
        min_free_bytes: int = MIN_MEDIA_HEADROOM_BYTES,
        wall_clock_ms: Callable[[], int] | None = None,
    ) -> None:
        self.catalog = catalog
        self.cache = cache
        self.data_root = Path(data_root)
        self.disk_usage = disk_usage or shutil.disk_usage
        self.min_free_bytes = int(min_free_bytes)
        self.wall_clock_ms = wall_clock_ms or (lambda: time.time_ns() // 1_000_000)

    # -------------------------------------------------------------------- one asset
    def build(
        self,
        spec: MediaSpec,
        target: MediaTarget,
        *,
        retry_failed: bool = False,
        source_ids: Sequence[int | None] | None = None,
        wait_check: Callable[[], None] | None = None,
    ) -> MediaAttempt:
        started = time.perf_counter()
        if not target.photo_checked and is_video_asset(self.catalog.connection, target.asset_id):
            return self._attempt(spec, target, "SKIPPED", started, message="not applicable to video")
        artifact = self.cache.artifact_path(spec=spec, sha256=target.sha256)
        if self.cache.is_published(artifact):
            return self._attempt(
                spec, target, STATE_PUBLISHED, started, artifact_path=str(artifact)
            )

        location_sql, location_parameters = _location_query(target.asset_id, source_ids)
        rows = self.catalog.read_all(location_sql, location_parameters)
        present = [row for row in rows if str(row["availability"]) == "PRESENT"]
        prior_failure = self.cache.read_failure(spec=spec, sha256=target.sha256)
        cached = None if retry_failed else prior_failure
        if cached is not None and _cached_failure_applies(cached, present):
            return self._attempt(
                spec,
                target,
                STATE_CACHED_FAILURE,
                started,
                code=_optional_text(cached.get("code")),
                message=_optional_text(cached.get("message")),
                source_format=_optional_text(cached.get("format")),
            )
        if not present:
            return self._attempt(
                spec,
                target,
                STATE_SOURCE_MISSING,
                started,
                code=SOURCE_FILE_MISSING,
                message="no available location holds this content",
            )

        errors: list[CatalogError] = []
        from photo_search.media.raw_cr2 import processing_slot

        for row in present:
            self._require_free_space()
            absolute = Path(str(row["root_path"])) / str(row["relative_path"])
            from photo_search.media import raw_publication
            from photo_search.media.raw_cr2 import is_cr2

            registered = False
            try:
                _require_unchanged(absolute, row)
                raw_input = absolute.suffix.lower() == ".arw" or is_cr2(absolute)
                while True:
                    if raw_input:
                        raw_publication.wait([artifact], check=wait_check)
                    with processing_slot(absolute, check=wait_check):
                        if raw_input and raw_publication.any_pending([artifact]):
                            continue
                        if self.cache.is_published(artifact):
                            return self._attempt(
                                spec, target, STATE_PUBLISHED, started, artifact_path=str(artifact)
                            )
                        decoded = load_normalized(absolute, long_edge=spec.long_edge)
                        try:
                            _require_unchanged(absolute, row)
                            payload = render_jpeg(
                                decoded.image, long_edge=spec.long_edge, quality=spec.jpeg_quality
                            )
                        finally:
                            decoded.image.close()
                        if raw_input:
                            registered = raw_publication.try_register([artifact])
                        break
            except MediaInterrupted:
                raise
            except CatalogError as error:
                errors.append(error)
                continue
            except Exception as error:  # isolation: one bad input never fails the batch
                errors.append(
                    CatalogError(
                        DECODE_FAILED,
                        f"media pipeline failed for this input ({type(error).__name__}): {error}",
                        details={"path": str(absolute)},
                    )
                )
                continue
            if raw_input and not registered:
                raw_publication.reserve([artifact], check=wait_check)
                registered = True
            try:
                if raw_input and self.cache.is_published(artifact):
                    return self._attempt(spec, target, STATE_PUBLISHED, started, artifact_path=str(artifact))
                self._require_free_space()
                published = self.cache.publish(artifact, payload)
                prior_note = prior_failure.get("cr2_format_retry") if prior_failure else None
                if isinstance(prior_note, dict) and prior_note.get("attempted"):
                    self._mark_raw_retry_success(spec, target)
                else:
                    self.cache.clear_failure(spec=spec, sha256=target.sha256)
            finally:
                if registered:
                    raw_publication.finish([artifact])
            return self._attempt(
                spec,
                target,
                STATE_GENERATED,
                started,
                source_format=decoded.source_format,
                width=decoded.width,
                height=decoded.height,
                orientation=decoded.orientation,
                artifact_path=str(published.path),
                bytes_written=published.bytes_written,
                locations_tried=len(errors) + 1,
            )

        from photo_search.media import raw_publication

        raw_publication.reserve([artifact], check=wait_check)
        try:
            if self.cache.is_published(artifact):
                return self._attempt(spec, target, STATE_PUBLISHED, started, artifact_path=str(artifact))
            return self._finalize_build_failure(
                spec, target, started, errors, present, retry_failed, prior_failure,
            )
        finally:
            raw_publication.finish([artifact])

    def _finalize_build_failure(
        self, spec: MediaSpec, target: MediaTarget, started: float, errors: list[CatalogError],
        present: list[Any], retry_failed: bool, prior_failure: dict[str, Any] | None,
    ) -> MediaAttempt:
        error = _preferred_error(errors)
        state = _failure_state(error)
        recorded = False
        if state in (STATE_FAILED, STATE_UNSUPPORTED):
            retry_origin = None
            if retry_failed and prior_failure and prior_failure.get("code") == FORMAT_UNSUPPORTED:
                from photo_search.media.raw_cr2 import is_cr2

                if any(
                    is_cr2(Path(str(row["root_path"])) / str(row["relative_path"]))
                    for row in present
                ):
                    retry_origin = prior_failure
            recorded = self._record_failure(
                spec, target, error, present, state, cr2_retry_origin=retry_origin
            )
        return self._attempt(
            spec,
            target,
            state,
            started,
            code=error.code,
            message=error.message,
            source_format=_optional_text(error.details.get("format")),
            locations_tried=len(errors),
            failure_recorded=recorded,
        )

    def build_cr2_pair(
        self,
        target: MediaTarget,
        *,
        retry_failed_kinds: Sequence[str] = (),
        source_ids: Sequence[int | None] | None = None,
        wait_check: Callable[[], None] | None = None,
    ) -> tuple[dict[str, MediaAttempt], int]:
        """Build missing CR2 thumbnail/preview outputs from one canonical RAW decode."""
        from photo_search.media import raw_arw, raw_cr2
        from photo_search.media.contract import PREVIEW_SPEC, RAW_PREVIEW_SPEC, THUMBNAIL_SPEC

        specs = (THUMBNAIL_SPEC, RAW_PREVIEW_SPEC)
        if not target.photo_checked and is_video_asset(self.catalog.connection, target.asset_id):
            started = time.perf_counter()
            return ({spec.kind: self._attempt(spec, target, "SKIPPED", started,
                                             message="not applicable to video") for spec in specs}, 0)
        retry_kinds = {str(kind) for kind in retry_failed_kinds}
        started = {spec.kind: time.perf_counter() for spec in specs}
        outcomes: dict[str, MediaAttempt] = {}
        artifacts = {
            spec.kind: self.cache.artifact_path(spec=spec, sha256=target.sha256)
            for spec in specs
        }
        legacy_preview = self.cache.artifact_path(spec=PREVIEW_SPEC, sha256=target.sha256)
        if not self.cache.is_published(artifacts["preview"]) and self.cache.is_published(legacy_preview):
            artifacts["preview"] = legacy_preview
        pending = []
        for spec in specs:
            if self.cache.is_published(artifacts[spec.kind]):
                outcomes[spec.kind] = self._attempt(
                    spec, target, STATE_PUBLISHED, started[spec.kind],
                    artifact_path=str(artifacts[spec.kind]),
                )
            else:
                pending.append(spec)
        if not pending:
            return outcomes, 0

        location_sql, location_parameters = _location_query(target.asset_id, source_ids)
        rows = self.catalog.read_all(location_sql, location_parameters)
        present = [row for row in rows if str(row["availability"]) == "PRESENT"]
        if not present:
            for spec in pending:
                outcomes[spec.kind] = self._attempt(
                    spec, target, STATE_SOURCE_MISSING, started[spec.kind],
                    code=SOURCE_FILE_MISSING,
                    message="no available location holds this content",
                )
            return outcomes, 0

        prior_failures = {
            spec.kind: self.cache.read_failure(spec=spec, sha256=target.sha256)
            for spec in pending
        }
        to_generate = []
        for spec in pending:
            prior = prior_failures[spec.kind]
            if (
                spec.kind not in retry_kinds
                and prior is not None
                and (
                    prior.get("code") == DECODE_FAILED
                    or _cached_failure_applies(prior, present)
                )
            ):
                outcomes[spec.kind] = self._attempt(
                    spec, target, STATE_CACHED_FAILURE, started[spec.kind],
                    code=_optional_text(prior.get("code")),
                    message=_optional_text(prior.get("message")),
                    source_format=_optional_text(prior.get("format")),
                )
            else:
                to_generate.append(spec)
        if not to_generate:
            return outcomes, 0

        cr2_paths = [
            Path(str(row["root_path"])) / str(row["relative_path"])
            for row in present
            if raw_cr2.is_cr2(Path(str(row["root_path"])) / str(row["relative_path"]))
            or raw_arw.is_arw_candidate(Path(str(row["root_path"])) / str(row["relative_path"]))
        ]
        if not cr2_paths:
            # A `.cr2` path can still contain arbitrary bytes. Its extension never
            # overrides the normal decoder's content-based format decision.
            for spec in to_generate:
                if spec.kind == "preview":
                    outcomes[spec.kind] = self._attempt(
                        spec, target, STATE_UNSUPPORTED, started[spec.kind],
                        code=FORMAT_UNSUPPORTED,
                        message="no verified RAW source for a permanent RAW preview",
                    )
                    continue
                outcomes[spec.kind] = self.build(
                    spec,
                    target,
                    retry_failed=False,
                    source_ids=source_ids,
                    **({"wait_check": wait_check} if wait_check is not None else {}),
                )
            return outcomes, 0

        from photo_search.media import raw_publication
        from photo_search.media.raw_cr2 import processing_slot

        claimed: set[str] = set()
        claims_done = False
        errors: dict[str, list[CatalogError]] = {spec.kind: [] for spec in to_generate}
        still_pending = {spec.kind for spec in to_generate}
        raw_decode_calls = 0
        decode_long_edge = max(spec.long_edge for spec in to_generate)
        for row in present:
            if not still_pending:
                break
            self._require_free_space()
            absolute = Path(str(row["root_path"])) / str(row["relative_path"])
            active_paths = [artifacts[kind] for kind in still_pending]
            while True:
                raw_publication.wait(active_paths, check=wait_check)
                payloads: dict[str, bytes] = {}
                decoded = None
                retry_publication = False
                reserved_paths: list[Path] = []
                registered = False
                with processing_slot(cr2_paths[0], check=wait_check):
                    if raw_publication.any_pending(active_paths):
                        retry_publication = True
                    else:
                        for spec in to_generate:
                            if spec.kind in still_pending and self.cache.is_published(artifacts[spec.kind]):
                                outcomes[spec.kind] = self._attempt(
                                    spec, target, STATE_PUBLISHED, started[spec.kind],
                                    artifact_path=str(artifacts[spec.kind]),
                                )
                                still_pending.discard(spec.kind)
                        if not still_pending:
                            break
                        # Recovery is claimed only after the cancellable slot wait.
                        if not claims_done:
                            for spec in to_generate:
                                if spec.kind not in still_pending or spec.kind not in retry_kinds:
                                    continue
                                if self._claim_raw_format_retry(spec, target):
                                    claimed.add(spec.kind)
                                else:
                                    prior = prior_failures[spec.kind] or {}
                                    outcomes[spec.kind] = self._attempt(
                                        spec, target, STATE_CACHED_FAILURE, started[spec.kind],
                                        code=_optional_text(prior.get("code")),
                                        message="format recovery already spent or could not be recorded",
                                    )
                                    still_pending.discard(spec.kind)
                            claims_done = True
                        if not still_pending:
                            break
                        try:
                            _require_unchanged(absolute, row)
                            raw_decode_calls += 1
                            decoded = load_normalized(
                                absolute, long_edge=decode_long_edge
                            )
                            _require_unchanged(absolute, row)
                            for spec in to_generate:
                                if spec.kind not in still_pending:
                                    continue
                                try:
                                    payloads[spec.kind] = render_jpeg_from_source(
                                        decoded.image, long_edge=spec.long_edge, quality=spec.jpeg_quality,
                                    )
                                except CatalogError as error:
                                    if error.code == DISK_SPACE_INSUFFICIENT:
                                        raise
                                    errors[spec.kind].append(error)
                                except Exception as error:  # noqa: BLE001 - isolate variants
                                    errors[spec.kind].append(CatalogError(
                                        DECODE_FAILED,
                                        f"media pipeline failed for this input ({type(error).__name__}): {error}",
                                        details={"path": str(absolute)},
                                    ))
                        except MediaInterrupted:
                            raise
                        except CatalogError as error:
                            if error.code == DISK_SPACE_INSUFFICIENT:
                                raise
                            for kind in still_pending:
                                errors[kind].append(error)
                        except Exception as error:  # noqa: BLE001 - isolate source locations
                            wrapped = CatalogError(
                                DECODE_FAILED,
                                f"media pipeline failed for this input ({type(error).__name__}): {error}",
                                details={"path": str(absolute)},
                            )
                            for kind in still_pending:
                                errors[kind].append(wrapped)
                        finally:
                            if decoded is not None:
                                decoded.image.close()
                        if payloads:
                            reserved_paths = [artifacts[kind] for kind in payloads]
                            registered = raw_publication.try_register(reserved_paths)
                if retry_publication:
                    continue
                if payloads:
                    if not registered:
                        raw_publication.reserve(reserved_paths, check=wait_check)
                    try:
                        for spec in to_generate:
                            if spec.kind in payloads and self.cache.is_published(artifacts[spec.kind]):
                                outcomes[spec.kind] = self._attempt(
                                    spec, target, STATE_PUBLISHED, started[spec.kind],
                                    artifact_path=str(artifacts[spec.kind]),
                                )
                                still_pending.discard(spec.kind)
                                del payloads[spec.kind]
                        for spec in to_generate:
                            if spec.kind not in payloads:
                                continue
                            try:
                                self._require_free_space()
                                published = self.cache.publish(artifacts[spec.kind], payloads[spec.kind])
                            except CatalogError as error:
                                if error.code == DISK_SPACE_INSUFFICIENT:
                                    raise
                                errors[spec.kind].append(error)
                                continue
                            except Exception as error:  # noqa: BLE001 - isolate variants
                                errors[spec.kind].append(CatalogError(
                                    DECODE_FAILED,
                                    f"media pipeline failed for this input ({type(error).__name__}): {error}",
                                    details={"path": str(absolute)},
                                ))
                                continue
                            prior = prior_failures[spec.kind] or {}
                            prior_note = prior.get("cr2_format_retry")
                            if spec.kind in claimed or (
                                isinstance(prior_note, dict) and prior_note.get("attempted")
                            ):
                                self._mark_raw_retry_success(spec, target)
                            else:
                                self.cache.clear_failure(spec=spec, sha256=target.sha256)
                            outcomes[spec.kind] = self._attempt(
                                spec, target, STATE_GENERATED, started[spec.kind],
                                source_format=decoded.source_format,
                                width=decoded.width, height=decoded.height, orientation=decoded.orientation,
                                artifact_path=str(published.path), bytes_written=published.bytes_written,
                                locations_tried=len(errors[spec.kind]) + 1,
                            )
                            still_pending.discard(spec.kind)
                    finally:
                        raw_publication.finish(reserved_paths)
                break

        for spec in to_generate:
            if spec.kind in outcomes:
                continue
            raw_publication.reserve([artifacts[spec.kind]], check=wait_check)
            try:
                if self.cache.is_published(artifacts[spec.kind]):
                    outcomes[spec.kind] = self._attempt(
                        spec, target, STATE_PUBLISHED, started[spec.kind],
                        artifact_path=str(artifacts[spec.kind]),
                    )
                    continue
                error = (
                    _preferred_error(errors[spec.kind])
                    if errors[spec.kind]
                    else CatalogError(
                        SOURCE_FILE_MISSING,
                        "no present source location could be decoded",
                    )
                )
                state = _failure_state(error)
                recorded = False
                if state in (STATE_FAILED, STATE_UNSUPPORTED):
                    prior = prior_failures[spec.kind]
                    retry_origin = (
                        prior
                        if spec.kind in retry_kinds
                        and prior is not None
                        and prior.get("code") == FORMAT_UNSUPPORTED
                        else None
                    )
                    recorded = self._record_failure(
                        spec, target, error, present, state, cr2_retry_origin=retry_origin
                    )
                outcomes[spec.kind] = self._attempt(
                    spec, target, state, started[spec.kind],
                    code=error.code,
                    message=error.message,
                    source_format=_optional_text(error.details.get("format")),
                    locations_tried=len(errors[spec.kind]),
                    failure_recorded=recorded,
                )
            finally:
                raw_publication.finish([artifacts[spec.kind]])
        return outcomes, raw_decode_calls

    def _claim_raw_format_retry(self, spec: MediaSpec, target: MediaTarget) -> bool:
        """Atomically serialize and persist one retry while retaining the prior failure."""
        try:
            with self.catalog.write() as connection:
                current = connection.execute(
                    "SELECT sha256 FROM assets WHERE asset_id=?", (target.asset_id,)
                ).fetchone()
                if current is None or str(current[0]) != target.sha256:
                    return False
                prior = self.cache.read_failure(spec=spec, sha256=target.sha256)
                if (
                    not prior
                    or prior.get("code") != FORMAT_UNSUPPORTED
                    or prior.get("sha256") != target.sha256
                    or prior.get("processor_id") != spec.processor_id
                    or prior.get("kind") != spec.kind
                ):
                    return False
                note = prior.get("cr2_format_retry")
                if isinstance(note, dict) and note.get("attempted"):
                    return False
                record = dict(prior)
                record["cr2_format_retry"] = {
                    "attempted": True,
                    "attempted_at": int(self.wall_clock_ms()),
                    "prior_failure": prior,
                }
                self.cache.write_failure(spec=spec, sha256=target.sha256, record=record)
                return True
        except (CatalogError, OSError, sqlite3.Error):
            return False

    def _mark_raw_retry_success(self, spec: MediaSpec, target: MediaTarget) -> None:
        """Keep retry evidence while permitting regeneration of a removed artifact."""
        try:
            with self.catalog.write():
                record = self.cache.read_failure(spec=spec, sha256=target.sha256)
                if not record:
                    return
                note = record.get("cr2_format_retry")
                if not isinstance(note, dict) or not note.get("attempted"):
                    return
                record["cr2_format_retry"] = {**note, "succeeded": True}
                self.cache.write_failure(spec=spec, sha256=target.sha256, record=record)
        except (CatalogError, OSError, sqlite3.Error):
            # The already-published artifact remains valid. A lost success marker fails
            # closed if that artifact is subsequently removed.
            return

    # ------------------------------------------------------------------- whole batch
    def run(
        self,
        spec: MediaSpec,
        targets: Sequence[MediaTarget],
        *,
        retry_failed: bool = False,
        interrupt_after: int | None = None,
        cancel_check: Callable[[], bool] | None = None,
        failure_limit: int = 20,
    ) -> dict[str, Any]:
        """Process every target; per-asset failures are isolated and counted."""
        summary = self._empty_summary(spec, considered=len(targets))
        started = time.perf_counter()
        try:
            for processed, target in enumerate(targets):
                if interrupt_after is not None and processed >= int(interrupt_after):
                    raise MediaInterrupted(
                        f"{spec.kind} batch interrupted after {processed} of {len(targets)} assets",
                        summary=summary,
                    )
                if cancel_check is not None and cancel_check():
                    raise MediaInterrupted(
                        f"{spec.kind} batch cancelled after {processed} assets", summary=summary
                    )
                def check_wait() -> None:
                    raw_cancel = getattr(cancel_check, "raw_cancel_check", cancel_check)
                    if raw_cancel is not None and raw_cancel():
                        raise MediaInterrupted(
                            f"{spec.kind} batch cancelled after {processed} assets", summary=summary
                        )

                check_wait.raw_pause_control = getattr(cancel_check, "raw_pause_control", None)
                attempt = self.build(
                    spec, target, retry_failed=retry_failed,
                    **({"wait_check": check_wait} if cancel_check is not None else {}),
                )
                _accumulate(summary, attempt, failure_limit=failure_limit)
        except KeyboardInterrupt as error:
            raise MediaInterrupted(
                f"{spec.kind} batch interrupted by the user", summary=summary
            ) from error
        summary["elapsed_ms"] = _elapsed_ms(started)
        summary["disk_free_bytes"] = int(
            getattr(self.disk_usage(_existing(self.data_root)), "free", 0)
        )
        return summary

    def run_cr2_pair(
        self,
        targets: Sequence[MediaTarget],
        *,
        retry_failed_by_asset: dict[int, Sequence[str]] | None = None,
        source_ids: Sequence[int | None] | None = None,
        cancel_check: Callable[[], bool] | None = None,
        failure_limit: int = 20,
    ) -> dict[str, Any]:
        """Build thumbnail and preview for a bounded CR2 page, sharing each RAW decode."""
        from photo_search.media.contract import RAW_PREVIEW_SPEC, THUMBNAIL_SPEC

        specs = (THUMBNAIL_SPEC, RAW_PREVIEW_SPEC)
        summaries = {
            spec.kind: self._empty_summary(spec, considered=len(targets)) for spec in specs
        }
        started = time.perf_counter()
        decode_attempts = 0
        retries = retry_failed_by_asset or {}
        try:
            for target in targets:
                if cancel_check is not None and cancel_check():
                    raise MediaInterrupted(
                        "CR2 media batch cancelled",
                        summary={**summaries, "decode_attempts": decode_attempts},
                    )
                def check_wait() -> None:
                    raw_cancel = getattr(cancel_check, "raw_cancel_check", cancel_check)
                    if raw_cancel is not None and raw_cancel():
                        raise MediaInterrupted(
                            "CR2 media batch cancelled",
                            summary={**summaries, "decode_attempts": decode_attempts},
                        )

                check_wait.raw_pause_control = getattr(cancel_check, "raw_pause_control", None)
                outcomes, attempts = self.build_cr2_pair(
                    target,
                    retry_failed_kinds=retries.get(target.asset_id, ()),
                    source_ids=source_ids,
                    **({"wait_check": check_wait} if cancel_check is not None else {}),
                )
                decode_attempts += attempts
                for spec in specs:
                    _accumulate(summaries[spec.kind], outcomes[spec.kind], failure_limit=failure_limit)
        except KeyboardInterrupt as error:
            raise MediaInterrupted(
                "CR2 media batch interrupted by the user",
                summary={**summaries, "decode_attempts": decode_attempts},
            ) from error
        elapsed = _elapsed_ms(started)
        free = int(getattr(self.disk_usage(_existing(self.data_root)), "free", 0))
        for summary in summaries.values():
            summary["elapsed_ms"] = elapsed
            summary["disk_free_bytes"] = free
        return {**summaries, "decode_attempts": decode_attempts}

    # ---------------------------------------------------------------------- helpers
    def _empty_summary(self, spec: MediaSpec, *, considered: int) -> dict[str, Any]:
        return {
            "kind": spec.kind,
            "processor_id": spec.processor_id,
            "long_edge": spec.long_edge,
            "output_format": "JPEG",
            "artifact_root": str(self.cache.artifact_root(spec)),
            "assets_considered": int(considered),
            "generated": 0,
            "already_published": 0,
            "failed": 0,
            "unsupported": 0,
            "source_missing": 0,
            "input_unstable": 0,
            "skipped_cached_failures": 0,
            "artifacts_written": 0,
            "bytes_written": 0,
            "failures": [],
            "failures_truncated": 0,
            "elapsed_ms": 0,
            "disk_free_bytes": 0,
        }

    def _attempt(
        self,
        spec: MediaSpec,
        target: MediaTarget,
        state: str,
        started: float,
        **fields: Any,
    ) -> MediaAttempt:
        return MediaAttempt(
            asset_id=target.asset_id,
            sha256=target.sha256,
            kind=spec.kind,
            state=state,
            duration_ms=_elapsed_ms(started),
            **fields,
        )

    def _record_failure(
        self,
        spec: MediaSpec,
        target: MediaTarget,
        error: CatalogError,
        present: Sequence[Any],
        state: str,
        *,
        cr2_retry_origin: dict[str, Any] | None = None,
    ) -> bool:
        first = present[0] if present else None
        record: dict[str, Any] = {
            "schema": 1,
            "kind": spec.kind,
            "processor_id": spec.processor_id,
            "sha256": target.sha256,
            "byte_size": target.byte_size,
            "state": state,
            "code": error.code,
            "message": error.message[:500],
            "format": error.details.get("format"),
            "locations_tried": len(present),
            "created_at": int(self.wall_clock_ms()),
        }
        if first is not None:
            record["input_size"] = int(first["size"])
            record["input_mtime_ns"] = int(first["mtime_ns"])
            record["source_id"] = int(first["source_id"])
        if cr2_retry_origin is not None:
            record["cr2_format_retry"] = {
                "attempted": True,
                "attempted_at": int(self.wall_clock_ms()),
                # Keep the original failure evidence even when the one permitted RAW
                # decoder retry fails with the same code again.
                "prior_failure": cr2_retry_origin,
            }
        else:
            previous = self.cache.read_failure(spec=spec, sha256=target.sha256)
            note = previous.get("cr2_format_retry") if previous else None
            if isinstance(note, dict) and note.get("attempted"):
                record["cr2_format_retry"] = {**note, "succeeded": False}
        # A persisted record keeps only the projection that is already in the catalog (a
        # source-relative path at most). No absolute personal path, and never any image
        # content or decoded text, is written to the diagnostic record.
        if first is not None:
            root = str(first["root_path"])
            record["message"] = str(record["message"]).replace(root, "<source_root>")[:500]
        try:
            self.cache.write_failure(spec=spec, sha256=target.sha256, record=record)
        except CatalogError:
            # A missing failure note never blocks the batch nor turns a failure into a
            # success; the run summary still reports the reason.
            return False
        return True

    def _require_free_space(self) -> int:
        target = _existing(self.data_root)
        usage = self.disk_usage(target)
        free = int(getattr(usage, "free"))
        if free < self.min_free_bytes:
            raise CatalogError(
                DISK_SPACE_INSUFFICIENT,
                f"media generation needs {self.min_free_bytes} bytes free but only "
                f"{free} are available",
                details={
                    "required_bytes": self.min_free_bytes,
                    "free_bytes": free,
                    "path": str(target),
                },
            )
        return free


def _accumulate(
    summary: dict[str, Any], attempt: MediaAttempt, *, failure_limit: int
) -> None:
    if attempt.state == STATE_PUBLISHED:
        summary["already_published"] += 1
    elif attempt.state == STATE_GENERATED:
        summary["generated"] += 1
        summary["artifacts_written"] += 1
        summary["bytes_written"] += attempt.bytes_written
    elif attempt.state == STATE_FAILED:
        summary["failed"] += 1
    elif attempt.state == STATE_UNSUPPORTED:
        summary["unsupported"] += 1
    elif attempt.state == STATE_SOURCE_MISSING:
        summary["source_missing"] += 1
    elif attempt.state == STATE_INPUT_UNSTABLE:
        summary["input_unstable"] += 1
    elif attempt.state == STATE_CACHED_FAILURE:
        summary["skipped_cached_failures"] += 1
    if attempt.state in (
        STATE_FAILED,
        STATE_UNSUPPORTED,
        STATE_SOURCE_MISSING,
        STATE_INPUT_UNSTABLE,
        STATE_CACHED_FAILURE,
    ):
        if len(summary["failures"]) < int(failure_limit):
            summary["failures"].append(attempt.as_dict())
        else:
            summary["failures_truncated"] += 1


def _missing_assets(catalog: Any, asset_ids: Iterable[int]) -> list[int]:
    ids = sorted({int(value) for value in asset_ids})
    if not ids:
        return []
    placeholders = ", ".join("?" for _ in ids)
    rows = catalog.read_all(
        f"SELECT asset_id FROM assets WHERE asset_id IN ({placeholders})", tuple(ids)
    )
    found = {int(row["asset_id"]) for row in rows}
    return [value for value in ids if value not in found]


def _require_unchanged(path: Path, row: Any) -> tuple[int, int]:
    """The position must still be exactly what the catalog recorded for this content."""
    try:
        info = path.stat()
    except PermissionError as error:
        raise CatalogError(
            ACCESS_DENIED,
            f"access denied while reading {path}",
            details={"path": str(path), "location_id": int(row["location_id"])},
        ) from error
    except FileNotFoundError as error:
        raise CatalogError(
            SOURCE_FILE_MISSING,
            f"the source file is not reachable: {path}",
            details={"path": str(path), "location_id": int(row["location_id"])},
        ) from error
    except OSError as error:
        raise CatalogError(
            FILE_READ_ERROR,
            f"cannot read {path}: {error}",
            details={"path": str(path), "location_id": int(row["location_id"])},
        ) from error
    observed = (int(info.st_size), int(info.st_mtime_ns))
    if observed != (int(row["size"]), int(row["mtime_ns"])):
        raise CatalogError(
            INPUT_UNSTABLE,
            "the source file changed after the catalog observation",
            details={
                "path": str(path),
                "location_id": int(row["location_id"]),
                "observed_size": observed[0],
                "observed_mtime_ns": observed[1],
                "catalog_size": int(row["size"]),
                "catalog_mtime_ns": int(row["mtime_ns"]),
            },
        )
    return observed


#: Public alias: the controlled file-access layer reuses this exact stat guard, so a
#: thumbnail, a preview and an original can never disagree about "still unchanged".
require_unchanged = _require_unchanged


def _failure_state(error: CatalogError) -> str:
    if error.code == FORMAT_UNSUPPORTED:
        return STATE_UNSUPPORTED
    if error.code == SOURCE_FILE_MISSING:
        return STATE_SOURCE_MISSING
    if error.code == INPUT_UNSTABLE:
        return STATE_INPUT_UNSTABLE
    return STATE_FAILED


def _preferred_error(errors: Sequence[CatalogError]) -> CatalogError:
    return min(errors, key=lambda error: _ERROR_PREFERENCE.get(error.code, 3))


def _cached_failure_applies(record: dict[str, Any], present: Sequence[Any]) -> bool:
    """Skip re-decoding only for a deterministic failure of exactly the same bytes."""
    note = record.get("cr2_format_retry")
    if isinstance(note, dict) and note.get("succeeded") is True:
        return False
    if str(record.get("code")) not in DETERMINISTIC_MEDIA_FAILURES:
        return False
    size = record.get("input_size")
    mtime_ns = record.get("input_mtime_ns")
    if size is None or mtime_ns is None:
        return False
    return any(
        int(row["size"]) == int(size) and int(row["mtime_ns"]) == int(mtime_ns)
        for row in present
    )


def _existing(path: Path) -> Path:
    return path if path.exists() else path.parent


def _elapsed_ms(started: float) -> int:
    return int(round((time.perf_counter() - started) * 1000))


def _optional_text(value: Any) -> str | None:
    return None if value is None else str(value)
