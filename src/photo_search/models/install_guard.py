"""Serialize model installation and freeze the resolved shared root per operation."""
import hashlib
import json
import os
import shutil
import time
from contextlib import contextmanager, nullcontext
from contextvars import ContextVar
from pathlib import Path

from photo_search.catalog.errors import CatalogError
from photo_search.config import (
    freeze_model_data_root,
    hold_model_root_binding,
    resolve_data_root,
    resolve_model_data_root,
)
from photo_search.runtime.data_root_lease import DataRootLeaseBusy, acquire_data_root_lease

_current = ContextVar("model_install_lease", default=None)


def ensure_safe_path(root: Path, target: Path) -> None:
    """Reject links and hardlinks in an application-managed write path."""
    root, target = root.absolute(), target.absolute()
    if not target.is_relative_to(root) or root.resolve(strict=False) != root:
        raise CatalogError("MODEL_INSTALL_CONFLICT", "model path leaves its data root")
    cursor = root
    for part in target.relative_to(root).parts:
        cursor = cursor / part
        if cursor.is_symlink() or cursor.is_junction():
            raise CatalogError("MODEL_INSTALL_CONFLICT", "model path traverses a link")
        if cursor.is_file() and cursor.stat().st_nlink != 1:
            raise CatalogError("MODEL_INSTALL_CONFLICT", "model path has multiple hard links")


def validate_model_target(root: Path, target: Path, names: tuple[str, ...]) -> None:
    from pathlib import PureWindowsPath

    root, target = root.absolute(), target.absolute()
    def check_component(part: str) -> None:
        if (part in (".", "..") or part.rstrip(" .") != part or ":" in part
            or PureWindowsPath(part).is_reserved()):
            raise CatalogError("MODEL_INSTALL_CONFLICT", "noncanonical model path component")

    if not target.is_relative_to(root):
        raise CatalogError("MODEL_INSTALL_CONFLICT", "model path leaves its data root")
    for part in target.relative_to(root).parts:
        check_component(part)
    models = root / "models"
    if target == models or not target.is_relative_to(models):
        raise CatalogError("MODEL_INSTALL_CONFLICT", "model installation must stay under models")
    for reserved in ("face", "ocr", "manifests", ".setup-state", ".install-lease",
                     ".install-pending", ".managed-install-staging", ".download-staging", ".buffalo-l-staging",
                     ".buffalo-l-publish", ".ppocr-v4-mobile-staging", ".ppocr-v4-mobile-publish"):
        protected = models / reserved
        if target == protected or target.is_relative_to(protected) or protected.is_relative_to(target):
            raise CatalogError("MODEL_INSTALL_CONFLICT", "model installation overlaps a reserved model directory")
    ensure_safe_path(root, target)
    for name in names:
        path = PureWindowsPath(name)
        if path.is_absolute() or path.drive or not path.parts:
            raise CatalogError("MODEL_INSTALL_CONFLICT", "invalid model artifact path")
        for part in path.parts:
            check_component(part)
        ensure_safe_path(root, target.joinpath(*path.parts))


@contextmanager
def install_guard(data_root: str | Path | None, *, exact: bool = False, cleanup: bool = True):
    held = _current.get()
    if held is not None:
        root = Path(data_root).absolute() if exact and data_root is not None else resolve_model_data_root(data_root).absolute()
        if not held.is_live_for(root / "runtime" / ".model-install-lock"):
            raise CatalogError("MODEL_INSTALL_BUSY", "model install lease does not match model root")
        yield root
        return
    library = resolve_data_root(data_root).absolute()
    if not exact:
        ensure_safe_path(library, library / "runtime" / ".model-binding" / "runtime" / "service.lease")
    try:
        owner = nullcontext() if exact else acquire_data_root_lease(library / "runtime" / ".model-binding")
    except DataRootLeaseBusy as error:
        raise CatalogError("MODEL_INSTALL_BUSY", "another process is binding or installing models") from error
    binding = nullcontext(Path(data_root).absolute()) if exact and data_root is not None else hold_model_root_binding(data_root)
    try:
        with owner, binding as bound:
            yield from _locked_install_root(bound, cleanup=cleanup)
    except DataRootLeaseBusy as error:
        raise CatalogError("MODEL_INSTALL_BUSY", "workspace registry is being updated") from error


def _locked_install_root(bound: Path, *, cleanup: bool):
        root = bound.absolute()
        ensure_safe_path(root, root / "runtime" / ".model-install-lock" / "runtime" / "service.lease")
        ensure_safe_path(root, root / "models" / ".install-pending")
        try:
            lease = acquire_data_root_lease(root / "runtime" / ".model-install-lock")
        except DataRootLeaseBusy as error:
            raise CatalogError("MODEL_INSTALL_BUSY", "another process is installing shared models") from error
        token = _current.set(lease)
        try:
            with lease, freeze_model_data_root(root):
                if cleanup:
                    for name in (".managed-install-staging", ".download-staging"):
                        staging = root / "models" / name
                        if staging.is_symlink() or staging.is_junction():
                            raise CatalogError("MODEL_INSTALL_CONFLICT", "model staging path is a link")
                        if staging.exists():
                            shutil.rmtree(staging)
                yield root
        finally:
            _current.reset(token)


def _target_key(target: Path) -> str:
    identity = os.path.normcase(str(target.resolve(strict=False)))
    return hashlib.sha256(identity.encode("utf-8")).hexdigest()


def pending_path(root: Path, target: Path) -> Path:
    return root / "models" / ".install-pending" / (_target_key(target) + ".json")


def pending_affects(root: Path, target: Path) -> bool:
    directory = root / "models" / ".install-pending"
    if directory.is_symlink() or directory.is_junction():
        return True
    if not directory.is_dir():
        return False
    target = target.resolve(strict=False)
    for marker in directory.glob("*.json"):
        try:
            if marker.is_symlink() or marker.is_junction() or marker.stat().st_nlink != 1:
                return True
            recorded = Path(json.loads(marker.read_text(encoding="utf-8"))["model_dir"]).resolve(strict=False)
        except FileNotFoundError:
            continue
        except (OSError, ValueError, KeyError, TypeError):
            return True
        if target == recorded or target.is_relative_to(recorded) or recorded.is_relative_to(target):
            return True
    return False


@contextmanager
def model_target_guard(root: Path, target: Path):
    """Hold the same OS lease for loading or publishing one physical model directory."""
    name = _target_key(target)
    lock_root = root / "runtime" / ".model-load-locks" / name
    ensure_safe_path(root, lock_root / "runtime" / "service.lease")
    deadline = time.monotonic() + 30
    while True:
        try:
            lease = acquire_data_root_lease(lock_root)
            break
        except DataRootLeaseBusy as error:
            if time.monotonic() >= deadline:
                raise CatalogError("MODEL_INSTALL_BUSY", "model is being loaded or installed") from error
            time.sleep(0.05)
    with lease:
        yield


@contextmanager
def model_read_guard(model_dir: str | Path, manifest: dict, manifest_path: str | Path | None = None):
    """Guard the physical directory through its owning root, including path aliases."""
    from photo_search.models.embedding.base import provider_block

    path = Path(model_dir).resolve(strict=False)
    shared = os.environ.get("PHOTO_SEARCH_SHARED_MODEL_DATA_ROOT")
    root = None
    if shared:
        configured = Path(shared).resolve(strict=False)
        if path.is_relative_to(configured):
            root = configured
    if root is None and manifest_path is not None:
        mpath = Path(manifest_path).resolve(strict=False)
        if mpath.parent.name.casefold() == "manifests" and mpath.parent.parent.name.casefold() == "models":
            candidate = mpath.parent.parent.parent
            if path.is_relative_to(candidate):
                root = candidate
    if root is None:
        parts = provider_block(manifest)["model_dir"]
        candidate = path
        for _ in parts:
            candidate = candidate.parent
        if candidate.joinpath(*parts).resolve(strict=False) == path and (
            (candidate / "models" / "manifests").is_dir()
            or (candidate / "workspace-registry").is_dir()
            or (candidate / "runtime" / ".model-install-lock").is_dir()
        ):
            root = candidate
    if root is None:
        yield
        return
    with model_target_guard(root, path):
        if pending_affects(root, path):
            raise CatalogError("MODEL_INSTALL_INCOMPLETE", "model installation was interrupted; retry installation")
        yield
