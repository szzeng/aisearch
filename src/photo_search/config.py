"""Application data root, catalog and backup path resolution.

The data root semantics follow the P0-04 verified behaviour: application data lives
outside the install directory, normally under ``%LOCALAPPDATA%\\PhotoSearchData``, and
under the packaged desktop app's LocalCache view when the app redirects
``LOCALAPPDATA``. ``PHOTO_SEARCH_DATA_ROOT`` is a test/diagnostic override only; it
never changes where a normal run keeps its data.
"""

from __future__ import annotations

import json
import os
from contextlib import contextmanager
from contextvars import ContextVar
from pathlib import Path

DATA_ROOT_ENV = "PHOTO_SEARCH_DATA_ROOT"
SHARED_MODEL_DATA_ROOT_ENV = "PHOTO_SEARCH_SHARED_MODEL_DATA_ROOT"
MODEL_ROOT_POINTER = "shared-model-root.json"
_MODEL_ROOT_CONTEXT: ContextVar[Path | None] = ContextVar("model_root", default=None)
_CONTROL_ROOT_CONTEXT: ContextVar[Path | None] = ContextVar("model_control_root", default=None)
DATA_ROOT_DIRNAME = "PhotoSearchData"
CATALOG_DIRNAME = "catalog"
CATALOG_FILENAME = "catalog.db"
BACKUPS_DIRNAME = "backups"
#: Architecture §11.1: derived media lives in rebuildable directories of the data root,
#: never inside a source root and never inside the install directory.
THUMBNAILS_DIRNAME = "thumbnails"
PREVIEWS_DIRNAME = "previews"
CACHE_DIRNAME = "cache"
MEDIA_CACHE_DIRNAME = "media"
#: Architecture §11.1: run-time files (including the one-time local session credential)
#: live under the data root, never inside an installation directory or a source root.
RUNTIME_DIRNAME = "runtime"
SESSION_CREDENTIAL_FILENAME = "session.json"
ARTIFACTS_DIRNAME = "artifacts"
VECTORS_DIRNAME = "vectors"
#: ADR-0005 §8: offline name-dataset packages live in a read-only directory inside the
#: application data root. Nothing else may be written there, and the install directory
#: never carries a package.
PLACES_DIRNAME = "places"
DATASETS_DIRNAME = "datasets"


def default_data_root() -> Path:
    """Return the user data root, honouring the diagnostic override."""
    override = os.environ.get(DATA_ROOT_ENV)
    if override:
        return Path(os.path.abspath(override))
    profile = os.environ.get("USERPROFILE")
    candidate = Path(profile) / "AppData" / "Local" if profile else None
    if candidate is None or not candidate.is_dir():
        candidate = Path(os.environ.get("LOCALAPPDATA", Path.home() / "AppData" / "Local"))
    # The packaged desktop app aliases LocalAppData inside its LocalCache directory, so
    # the canonical path is recorded instead of the alias.
    return Path(os.path.realpath(candidate)) / DATA_ROOT_DIRNAME


def resolve_data_root(data_root: str | Path | None = None) -> Path:
    return Path(data_root) if data_root is not None else default_data_root()


def resolve_model_data_root(data_root: str | Path | None = None) -> Path:
    """Resolve the launcher's shared root, retaining standalone legacy roots."""
    frozen = _MODEL_ROOT_CONTEXT.get()
    if frozen is not None:
        return frozen
    shared = os.environ.get(SHARED_MODEL_DATA_ROOT_ENV)
    if shared:
        return Path(shared).expanduser().absolute()
    root = resolve_data_root(data_root).absolute()
    pointer = root / RUNTIME_DIRNAME / MODEL_ROOT_POINTER
    if pointer.parent.is_symlink() or pointer.parent.is_junction():
        raise ValueError("shared model root pointer parent must not be a link")
    if pointer.is_symlink() or pointer.is_junction():
        raise ValueError("shared model root pointer must not be a link")
    if pointer.exists():
        if not pointer.is_file() or pointer.stat().st_nlink != 1:
            raise ValueError("invalid shared model root pointer")
        try:
            payload = json.loads(pointer.read_text(encoding="utf-8"))
            global_root = Path(payload["global_root"])
            if not global_root.is_absolute():
                raise ValueError("invalid shared model root pointer")
            from photo_search.workspaces import WorkspaceRegistry, validate_workspace

            registry = WorkspaceRegistry(global_root)
            if not registry.root.is_dir():
                raise ValueError("shared model control root is unavailable")
            registry._validate_control_paths()
            records = registry.read()
            match = next((record for record in records if Path(record.data_root) == root), None)
            if match is None:
                return root
            validate_workspace(match)
            return global_root
        except (OSError, KeyError, TypeError, json.JSONDecodeError) as error:
            raise ValueError("invalid shared model root pointer") from error
    global_root = default_data_root()
    if (global_root / "workspace-registry" / "registry.json").is_file():
        from photo_search.workspaces import WorkspaceRegistry, validate_workspace

        registry = WorkspaceRegistry(global_root)
        registry._validate_control_paths()
        match = next((record for record in registry.read() if Path(record.data_root) == root), None)
        if match is not None:
            validate_workspace(match)
            return global_root
    return root


@contextmanager
def hold_model_root_binding(data_root: str | Path | None):
    """Hold the registry ownership while installing into its resolved shared root."""
    initial = resolve_model_data_root(data_root)
    if os.environ.get(SHARED_MODEL_DATA_ROOT_ENV) or _MODEL_ROOT_CONTEXT.get() is not None:
        yield initial
        return
    root = resolve_data_root(data_root).absolute()
    pointer = root / RUNTIME_DIRNAME / MODEL_ROOT_POINTER
    if pointer.is_file():
        payload = json.loads(pointer.read_text(encoding="utf-8"))
        global_root = Path(payload["global_root"])
    else:
        global_root = default_data_root()
    from photo_search.runtime.data_root_lease import acquire_data_root_lease
    from photo_search.workspaces import WorkspaceRegistry

    registry = WorkspaceRegistry(global_root)
    if not registry.root.is_dir():
        yield initial
        return
    registry._validate_control_paths()
    with acquire_data_root_lease(registry.root):
        token = _CONTROL_ROOT_CONTEXT.set(registry.root)
        try:
            current = resolve_model_data_root(data_root)
            if current != initial:
                raise ValueError("shared model root changed while acquiring registry ownership")
            yield current
        finally:
            _CONTROL_ROOT_CONTEXT.reset(token)


@contextmanager
def freeze_model_data_root(root: str | Path):
    """Keep all paths in one install operation bound to its leased root."""
    token = _MODEL_ROOT_CONTEXT.set(Path(root).absolute())
    try:
        yield
    finally:
        _MODEL_ROOT_CONTEXT.reset(token)


def catalog_dir(data_root: str | Path | None = None) -> Path:
    return resolve_data_root(data_root) / CATALOG_DIRNAME


def catalog_db_path(data_root: str | Path | None = None) -> Path:
    return catalog_dir(data_root) / CATALOG_FILENAME


def backups_dir(data_root: str | Path | None = None) -> Path:
    return resolve_data_root(data_root) / BACKUPS_DIRNAME / CATALOG_DIRNAME


def thumbnails_dir(data_root: str | Path | None = None) -> Path:
    """Root of the rebuildable grid-thumbnail cache (architecture §5.4, §11.1)."""
    return resolve_data_root(data_root) / THUMBNAILS_DIRNAME


def previews_dir(data_root: str | Path | None = None) -> Path:
    """Root of the rebuildable detail-preview cache; may be deleted on its own."""
    return resolve_data_root(data_root) / PREVIEWS_DIRNAME


def media_cache_dir(data_root: str | Path | None = None) -> Path:
    """Structured, rebuildable media bookkeeping that is not a media artifact itself."""
    return resolve_data_root(data_root) / CACHE_DIRNAME / MEDIA_CACHE_DIRNAME


def runtime_dir(data_root: str | Path | None = None) -> Path:
    """Run-time state of the local application (architecture §11.1)."""
    return resolve_data_root(data_root) / RUNTIME_DIRNAME


def artifacts_dir(data_root: str | Path | None = None) -> Path:
    """Durable processor artifacts, outside both the install and source roots."""
    return resolve_data_root(data_root) / ARTIFACTS_DIRNAME


def vectors_dir(data_root: str | Path | None = None) -> Path:
    """Derived LanceDB generations under the application data root."""
    return resolve_data_root(data_root) / VECTORS_DIRNAME


def place_datasets_dir(data_root: str | Path | None = None) -> Path:
    """Root of the imported, read-only offline name-dataset packages."""
    return resolve_data_root(data_root) / PLACES_DIRNAME / DATASETS_DIRNAME


def session_credential_path(data_root: str | Path | None = None) -> Path:
    """Where the launcher records the one-time local session credential."""
    return runtime_dir(data_root) / SESSION_CREDENTIAL_FILENAME
