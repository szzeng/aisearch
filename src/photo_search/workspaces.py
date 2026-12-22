"""Persistent registry for startup-selected, independent catalog roots.

This module does not activate a workspace or open its catalog.  Registry updates are
serialized across managed processes and atomically replace the previous JSON document.
"""

from __future__ import annotations

import json
import os
import sys
import threading
import uuid
from contextlib import ExitStack
from dataclasses import asdict, dataclass, field, replace
from datetime import datetime, timezone
from pathlib import Path

from photo_search.config import MODEL_ROOT_POINTER, catalog_db_path
from photo_search.runtime.data_root_lease import DataRootLease, acquire_data_root_lease


class WorkspaceRegistryError(ValueError):
    """Registry is invalid or the requested workspace conflicts with another one."""


@dataclass(frozen=True)
class WorkspaceRecord:
    workspace_id: str
    display_name: str
    data_root: str
    created_at: str
    last_opened_at: str | None = None
    root_identity: tuple[int, int] | None = None
    catalog_identity: tuple[int, int] | None = None

    @property
    def catalog_path(self) -> Path:
        return catalog_db_path(Path(self.data_root))


def _timestamp() -> str:
    return datetime.now(timezone.utc).isoformat()


def _application_root() -> Path:
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parents[2]


def _same_file(first: Path, second: Path) -> bool:
    try:
        return os.path.samefile(first, second)
    except OSError:
        return os.path.normcase(str(first.resolve(strict=False))) == os.path.normcase(
            str(second.resolve(strict=False))
        )


def _identity(path: Path) -> tuple[int, int]:
    stat = path.stat()
    if not stat.st_ino:
        raise WorkspaceRegistryError("filesystem cannot provide a stable file identity")
    return (stat.st_dev, stat.st_ino)


def validate_workspace(record: WorkspaceRecord) -> None:
    """Fail closed if the registered physical catalog or root has changed."""
    root = Path(record.data_root)
    catalog = record.catalog_path
    try:
        if not root.is_dir() or not catalog.is_file():
            raise WorkspaceRegistryError("registered workspace is unavailable")
        if (root.resolve(strict=True) != root
            or catalog.resolve(strict=True) != catalog
            or catalog.stat().st_nlink != 1
            or _identity(root) != tuple(record.root_identity or ())
            or _identity(catalog) != tuple(record.catalog_identity or ())):
            raise WorkspaceRegistryError("registered workspace identity changed")
        managed = [root / name for name in (
            "catalog", "runtime", "backups", "cache", "thumbnails", "previews",
            "vectors", "artifacts", "places", "models", "settings",
        )]
        managed.extend((root / "backups" / "catalog", root / "runtime" / "service.lease",
                        root / "runtime" / "session.json", root / "places" / "datasets",
                        root / "cache" / "media", root / "cache" / "face-crops",
                        root / "cache" / "video-tmp"))
        managed.extend(Path(f"{catalog}{suffix}") for suffix in ("-wal", "-shm", "-journal"))
        for path in managed:
            if path.is_symlink() or path.is_junction():
                raise WorkspaceRegistryError("workspace managed path is a link")
            if path.is_file() and path.stat().st_nlink != 1:
                raise WorkspaceRegistryError("workspace managed file has multiple links")
    except OSError as error:
        raise WorkspaceRegistryError("registered workspace is unavailable") from error


class WorkspaceRegistry:
    """Registry storage; absence is distinct from malformed or unreadable data."""

    def __init__(self, global_root: str | Path) -> None:
        root = Path(global_root).absolute()
        if root.resolve(strict=False) != root:
            raise WorkspaceRegistryError("workspace control root must not traverse a link")
        self.root = root / "workspace-registry"
        self.path = self.root / "registry.json"

    def _validate_control_paths(self) -> None:
        paths = [self.root, self.path, self.root / "registry.previous.json",
                 self.root / "registry.initialized",
                 self.root / "runtime", self.root / "runtime" / "service.lease",
                 self.root / "active-instance", self.root / "active-instance" / "runtime",
                 self.root / "active-instance" / "runtime" / "service.lease",
                 self.root / "server", self.root / "server" / "runtime",
                 self.root / "server" / "runtime" / "service.lease"]
        for path in paths:
            if path.is_symlink() or path.is_junction():
                raise WorkspaceRegistryError("workspace control path is a link")
            if path.is_file() and path.stat().st_nlink != 1:
                raise WorkspaceRegistryError("workspace control file has multiple links")

    def read(self) -> tuple[WorkspaceRecord, ...]:
        self._validate_control_paths()
        if not self.path.exists() and ((self.root / "registry.previous.json").exists()
                                      or (self.root / "registry.initialized").exists()):
            raise WorkspaceRegistryError("workspace registry is missing; recovery is required")
        return self._read_path(self.path)

    def _read_path(self, path: Path) -> tuple[WorkspaceRecord, ...]:
        try:
            with path.open("r", encoding="utf-8") as source:
                payload = json.load(source)
        except FileNotFoundError:
            return ()
        except (OSError, ValueError) as error:
            raise WorkspaceRegistryError("workspace registry is unreadable") from error
        if not isinstance(payload, dict) or payload.get("version") != 1:
            raise WorkspaceRegistryError("workspace registry has an unsupported format")
        rows = payload.get("workspaces")
        if not isinstance(rows, list):
            raise WorkspaceRegistryError("workspace registry entries are invalid")
        try:
            records = tuple(WorkspaceRecord(
                **{**row, "root_identity": tuple(row.get("root_identity") or ()),
                   "catalog_identity": tuple(row.get("catalog_identity") or ())}
            ) for row in rows)
            for record in records:
                uuid.UUID(record.workspace_id)
                if (not isinstance(record.display_name, str) or not record.display_name.strip()
                    or not isinstance(record.data_root, str)
                    or not Path(record.data_root).is_absolute()):
                    raise ValueError("invalid workspace")
                if not isinstance(record.created_at, str) or (
                    record.last_opened_at is not None
                    and not isinstance(record.last_opened_at, str)
                ):
                    raise ValueError("invalid timestamp")
                for identity in (record.root_identity, record.catalog_identity):
                    if (not isinstance(identity, (list, tuple)) or len(identity) != 2
                        or not all(isinstance(value, int) and value >= 0 for value in identity)
                        or identity[1] == 0):
                        raise ValueError("invalid identity")
            if len({record.workspace_id for record in records}) != len(records):
                raise ValueError("duplicate ID")
            for index, record in enumerate(records):
                root = Path(os.path.normcase(os.path.normpath(record.data_root)))
                for other in records[:index]:
                    other_root = Path(os.path.normcase(os.path.normpath(other.data_root)))
                    if (root == other_root or root in other_root.parents
                        or other_root in root.parents):
                        raise ValueError("duplicate or overlapping roots")
        except (TypeError, ValueError, AttributeError) as error:
            raise WorkspaceRegistryError("workspace registry entries are invalid") from error
        return records

    def _model_pointer_matches(self, record: WorkspaceRecord) -> bool:
        root = Path(record.data_root)
        pointer = root / "runtime" / MODEL_ROOT_POINTER
        if pointer.parent.is_symlink() or pointer.parent.is_junction() or pointer.is_symlink() or pointer.is_junction():
            raise WorkspaceRegistryError("workspace model pointer is a link")
        if not pointer.exists():
            return False
        if not pointer.is_file() or pointer.stat().st_nlink != 1:
            raise WorkspaceRegistryError("workspace model pointer is invalid")
        try:
            return json.loads(pointer.read_text(encoding="utf-8")) == {"global_root": str(self.root.parent)}
        except (OSError, ValueError) as error:
            raise WorkspaceRegistryError("workspace model pointer is invalid") from error

    def _check_binding_path(self, root: Path) -> None:
        from photo_search.catalog.errors import CatalogError
        from photo_search.models.install_guard import ensure_safe_path

        try:
            ensure_safe_path(root, root / "runtime" / ".model-binding" / "runtime" / "service.lease")
        except CatalogError as error:
            raise WorkspaceRegistryError("workspace model binding path is unsafe") from error

    def _write_model_root_pointer(self, record: WorkspaceRecord) -> None:
        """Persist the control root for standalone model commands, without touching models."""
        root = Path(record.data_root)
        runtime = root / "runtime"
        pointer = runtime / MODEL_ROOT_POINTER
        if runtime.is_symlink() or runtime.is_junction() or pointer.is_symlink() or pointer.is_junction():
            raise WorkspaceRegistryError("workspace model pointer is a link")
        if pointer.exists():
            if not pointer.is_file() or pointer.stat().st_nlink != 1:
                raise WorkspaceRegistryError("workspace model pointer is invalid")
            try:
                existing = json.loads(pointer.read_text(encoding="utf-8"))
            except (OSError, ValueError) as error:
                raise WorkspaceRegistryError("workspace model pointer is invalid") from error
            if existing == {"global_root": str(self.root.parent)}:
                return
            try:
                old_root = Path(existing["global_root"])
                if not old_root.is_absolute():
                    raise ValueError("invalid control root")
                old_registry = WorkspaceRegistry(old_root)
                if not old_registry.root.is_dir():
                    raise ValueError("previous control root is unavailable")
                old_registry._validate_control_paths()
                with acquire_data_root_lease(old_registry.root):
                    if any(Path(item.data_root) == root for item in old_registry.read()):
                        raise WorkspaceRegistryError("workspace belongs to a different model control root")
            except (OSError, KeyError, TypeError, ValueError) as error:
                raise WorkspaceRegistryError("cannot validate previous model control root") from error
        runtime.mkdir(parents=True, exist_ok=True)
        temporary = runtime / f".model-root-{uuid.uuid4().hex}.tmp"
        try:
            with temporary.open("x", encoding="utf-8") as stream:
                json.dump({"global_root": str(self.root.parent)}, stream)
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temporary, pointer)
        finally:
            temporary.unlink(missing_ok=True)

    def register_existing(self, data_root: str | Path, display_name: str) -> WorkspaceRecord:
        self._validate_control_paths()
        with acquire_data_root_lease(self.root / "active-instance"):
            return self._register_existing_locked(data_root, display_name)

    def _register_existing_locked(self, data_root: str | Path, display_name: str, *,
                                  sources_checked: bool = False) -> WorkspaceRecord:
        root = Path(data_root).resolve(strict=True)
        name = display_name.strip()
        catalog = catalog_db_path(root)
        install = _application_root()
        if root == install or install in root.parents or root == self.root or self.root in root.parents:
            raise WorkspaceRegistryError("workspace is inside the application or registry directory")
        if not name or not root.is_dir() or not catalog.is_file():
            raise WorkspaceRegistryError("workspace requires a name and an existing catalog")
        if catalog.resolve(strict=True) != catalog or catalog.stat().st_nlink != 1:
            raise WorkspaceRegistryError("catalog must be an unlinked file inside its data root")
        with acquire_data_root_lease(self.root):
            records = list(self.read())
            for existing in records:
                existing_root = Path(existing.data_root).resolve(strict=False)
                if _same_file(root, existing_root) or _same_file(
                    catalog_db_path(root), existing.catalog_path
                ):
                    raise WorkspaceRegistryError("workspace is already registered")
                if root in existing_root.parents or existing_root in root.parents:
                    raise WorkspaceRegistryError("workspace roots must not overlap")
            record = WorkspaceRecord(
                uuid.uuid4().hex, name, str(root), _timestamp(),
                root_identity=_identity(root), catalog_identity=_identity(catalog),
            )
            validate_workspace(record)
            if records and not sources_checked:
                from photo_search.catalog.paths import is_same_or_ancestor
                from photo_search.catalog.sqlite_io import open_readonly

                all_records = [*records, record]
                with ExitStack() as leases:
                    for item in all_records:
                        validate_workspace(item)
                        leases.enter_context(acquire_data_root_lease(item.data_root))
                        validate_workspace(item)
                    for item in all_records:
                        connection = open_readonly(item.catalog_path)
                        try:
                            sources = connection.execute("SELECT root_path FROM source_roots").fetchall()
                            for row in sources:
                                source = Path(str(row[0])).resolve(strict=False)
                                for other in all_records:
                                    if other.workspace_id == item.workspace_id:
                                        continue
                                    other_root = Path(other.data_root)
                                    if (is_same_or_ancestor(source, other_root)
                                        or is_same_or_ancestor(other_root, source)):
                                        raise WorkspaceRegistryError("photo source overlaps another workspace")
                        finally:
                            connection.close()
            self._check_binding_path(root)
            with acquire_data_root_lease(root / "runtime" / ".model-binding"):
                with acquire_data_root_lease(root):
                    validate_workspace(record)
                    self._write_model_root_pointer(record)
                    self._write([*records, record])
            return record

    def mark_opened(self, workspace_id: str) -> WorkspaceRecord:
        self._validate_control_paths()
        with acquire_data_root_lease(self.root):
            records = list(self.read())
            for index, record in enumerate(records):
                if record.workspace_id == workspace_id:
                    updated = WorkspaceRecord(
                        record.workspace_id, record.display_name, record.data_root,
                        record.created_at, _timestamp(), record.root_identity,
                        record.catalog_identity,
                    )
                    records[index] = updated
                    self._write(records)
                    return updated
            raise WorkspaceRegistryError("workspace is not registered")

    def rename(self, workspace_id: str, display_name: str) -> WorkspaceRecord:
        """Rename a registry entry without opening or modifying its library."""
        name = display_name.strip()
        if not name or len(name) > 100:
            raise WorkspaceRegistryError("图库名称不能为空，且不能超过 100 个字符")
        self._validate_control_paths()
        with acquire_data_root_lease(self.root / "active-instance"):
            with acquire_data_root_lease(self.root):
                records = list(self.read())
                for index, record in enumerate(records):
                    if record.workspace_id == workspace_id:
                        updated = replace(record, display_name=name)
                        records[index] = updated
                        self._write(records)
                        return updated
                raise WorkspaceRegistryError("图库未登记")

    def unregister(self, workspace_id: str) -> None:
        """Forget a library without deleting any data or original photographs."""
        self._validate_control_paths()
        with acquire_data_root_lease(self.root / "active-instance"):
            with acquire_data_root_lease(self.root):
                records = list(self.read())
                remaining = [record for record in records if record.workspace_id != workspace_id]
                if len(remaining) == len(records):
                    raise WorkspaceRegistryError("workspace is not registered")
                self._write(remaining)

    def activate(self, workspace_id: str) -> WorkspaceActivation:
        """Lock the installation and one verified root until the caller releases both."""
        self._validate_control_paths()
        instance_lease = acquire_data_root_lease(self.root / "active-instance")
        root_lease = None
        try:
            record = next((item for item in self.read() if item.workspace_id == workspace_id), None)
            if record is None:
                raise WorkspaceRegistryError("workspace is not registered")
            validate_workspace(record)
            root_lease = acquire_data_root_lease(record.data_root)
            validate_workspace(record)
            if not self._model_pointer_matches(record):
                self._check_binding_path(Path(record.data_root))
                with acquire_data_root_lease(Path(record.data_root) / "runtime" / ".model-binding"):
                    self._write_model_root_pointer(record)
            from photo_search.catalog.migrate import inspect_database

            if inspect_database(record.catalog_path) == 0:
                raise WorkspaceRegistryError("registered catalog is uninitialised")
            validate_workspace(record)
            reserved = tuple(Path(item.data_root) for item in self.read())
            return WorkspaceActivation(record, root_lease, instance_lease, reserved)
        except BaseException:
            if root_lease is not None:
                root_lease.close()
            instance_lease.close()
            raise

    def create(self, data_root: str | Path, display_name: str) -> WorkspaceRecord:
        """Create an empty catalog only in a new, non-overlapping directory.

        Failed creation is intentionally left in place for inspection; it is never
        registered as a working library or recursively removed.
        """
        from photo_search.catalog.db import Catalog
        from photo_search.catalog.paths import is_same_or_ancestor
        from photo_search.catalog.sqlite_io import open_readonly

        self._validate_control_paths()
        requested = Path(data_root)
        if not requested.is_absolute() or not display_name.strip():
            raise WorkspaceRegistryError("workspace requires an absolute path and a name")
        parent = requested.parent.resolve(strict=True)
        root = parent / requested.name
        if root.exists() or str(root) == root.anchor or not parent.is_dir():
            raise WorkspaceRegistryError("new workspace directory must not already exist")
        with acquire_data_root_lease(self.root / "active-instance"), ExitStack() as source_leases:
            records = self.read()
            install = _application_root()
            if root == install or install in root.parents:
                raise WorkspaceRegistryError("workspace must be outside the application directory")
            if root == self.root or root in self.root.parents or self.root in root.parents:
                raise WorkspaceRegistryError("workspace must be outside the registry directory")
            for record in records:
                existing_root = Path(record.data_root)
                if root == existing_root or root in existing_root.parents or existing_root in root.parents:
                    raise WorkspaceRegistryError("workspace roots must not overlap")
                # A missing existing workspace makes cross-library source validation unknown.
                validate_workspace(record)
                source_leases.enter_context(acquire_data_root_lease(record.data_root))
                validate_workspace(record)
                connection = open_readonly(record.catalog_path)
                try:
                    connection.execute("BEGIN DEFERRED")
                    sources = connection.execute("SELECT root_path FROM source_roots").fetchall()
                    for row in sources:
                        source = Path(str(row[0]))
                        resolved_source = source.resolve(strict=False)
                        if (is_same_or_ancestor(str(resolved_source), str(root))
                            or is_same_or_ancestor(str(root), str(resolved_source))):
                            raise WorkspaceRegistryError("workspace must not overlap photo sources")
                finally:
                    connection.close()
            root.mkdir()
            with Catalog.open(data_root=root):
                pass
            return self._register_existing_locked(root, display_name, sources_checked=True)

    def _write(self, records: list[WorkspaceRecord]) -> None:
        self.root.mkdir(parents=True, exist_ok=True)
        temporary = self.root / f".registry-{uuid.uuid4().hex}.tmp"
        backup_temporary = self.root / f".registry-backup-{uuid.uuid4().hex}.tmp"
        marker_temporary = self.root / f".registry-marker-{uuid.uuid4().hex}.tmp"
        try:
            with temporary.open("x", encoding="utf-8", newline="\n") as target:
                json.dump({"version": 1, "workspaces": [asdict(row) for row in records]},
                          target, ensure_ascii=False, indent=2)
                target.flush()
                os.fsync(target.fileno())
            if self.path.exists():
                with self.path.open("rb") as source, backup_temporary.open("xb") as backup:
                    backup.write(source.read())
                    backup.flush()
                    os.fsync(backup.fileno())
                os.replace(backup_temporary, self.root / "registry.previous.json")
            marker = self.root / "registry.initialized"
            if not marker.exists():
                with marker_temporary.open("xb") as flag:
                    flag.write(temporary.read_bytes())
                    flag.flush()
                    os.fsync(flag.fileno())
                os.replace(marker_temporary, marker)
            os.replace(temporary, self.path)
        finally:
            temporary.unlink(missing_ok=True)
            backup_temporary.unlink(missing_ok=True)
            marker_temporary.unlink(missing_ok=True)

    def recover_previous(self) -> None:
        """Explicitly recover a valid previous registry, preserving the damaged file."""
        self._validate_control_paths()
        with acquire_data_root_lease(self.root / "active-instance"):
            self._recover_previous_locked()

    def _recover_previous_locked(self) -> None:
        with acquire_data_root_lease(self.root):
            if self.path.exists():
                try:
                    self._read_path(self.path)
                except WorkspaceRegistryError:
                    pass
                else:
                    raise WorkspaceRegistryError("workspace registry is healthy; refusing recovery")
            backup = self.root / "registry.previous.json"
            if not backup.is_file():
                backup = self.root / "registry.initialized"
            if not backup.is_file():
                raise WorkspaceRegistryError("no previous registry is available")
            self._read_path(backup)
            payload = backup.read_bytes()
            if self.path.exists():
                preserved = self.root / f"registry-damaged-{uuid.uuid4().hex}.json"
                with preserved.open("xb") as target:
                    target.write(self.path.read_bytes())
                    target.flush()
                    os.fsync(target.fileno())
            temporary = self.root / f".registry-recover-{uuid.uuid4().hex}.tmp"
            try:
                with temporary.open("xb") as target:
                    target.write(payload)
                    target.flush()
                    os.fsync(target.fileno())
                os.replace(temporary, self.path)
            finally:
                temporary.unlink(missing_ok=True)


@dataclass(frozen=True)
class WorkspaceActivation:
    """A single immutable selection and its managed-process leases."""

    record: WorkspaceRecord
    _root_lease: DataRootLease = field(repr=False)
    _instance_lease: DataRootLease = field(repr=False)
    _reserved_roots: tuple[Path, ...] = field(default=(), repr=False)
    _resources: list = field(default_factory=list, repr=False)
    _lock: threading.RLock = field(default_factory=threading.RLock, repr=False)
    _closed: bool = field(default=False, init=False, repr=False)
    _closing: bool = field(default=False, init=False, repr=False)
    _maintenance_done: bool = field(default=False, init=False, repr=False)
    _deferred_release: bool = field(default=False, init=False, repr=False)

    def mark_deferred_release(self) -> None:
        object.__setattr__(self, "_deferred_release", True)

    def run_startup_maintenance(self):
        """Run offline maintenance before opening any business resource."""
        from photo_search.storage_ui import execute_pending_maintenance

        with self._lock:
            if self._closed or self._closing or self._resources or self._maintenance_done:
                raise WorkspaceRegistryError("startup maintenance is no longer available")
            validate_workspace(self.record)
            result = execute_pending_maintenance(
                self.record.data_root, borrowed_lease=self._root_lease
            )
            object.__setattr__(self, "_maintenance_done", True)
            return result

    def _open(self, factory):
        with self._lock:
            if self._closed or self._closing:
                raise WorkspaceRegistryError("workspace activation is closed")
            validate_workspace(self.record)
            resource = factory()
            close_resource = resource.close

            def close_owned():
                close_resource()
                with self._lock:
                    for index, owned in enumerate(self._resources):
                        if owned is resource:
                            del self._resources[index]
                            break

            resource.close = close_owned
            self._resources.append(resource)
            return resource

    def open_catalog(self):
        """Open only the catalog whose identity was recorded at registration."""
        from photo_search.catalog.db import Catalog

        return self._open(lambda: Catalog.open(
            data_root=self.record.data_root, create=False,
            expected_identity=tuple(self.record.catalog_identity or ()),
        ))

    def open_service(self):
        """Open a business service with the registered catalog identity."""
        from photo_search.ingestion.service import CatalogService

        return self._open(lambda: CatalogService.open(
            data_root=self.record.data_root, create=False,
            expected_identity=tuple(self.record.catalog_identity or ()),
            reserved_data_roots=self._reserved_roots,
        ))

    def close(self) -> None:
        with self._lock:
            if self._closed:
                return
            object.__setattr__(self, "_closing", True)
            while self._resources:
                resource = self._resources[-1]
                resource.close()
                if self._resources and self._resources[-1] is resource:
                    self._resources.pop()
            self._root_lease.close()
            self._instance_lease.close()
            object.__setattr__(self, "_closed", True)

    def __enter__(self) -> WorkspaceActivation:
        return self

    def __exit__(self, *_: object) -> None:
        self.close()
