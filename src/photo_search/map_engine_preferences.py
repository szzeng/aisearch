"""Data-root scoped engine and viewport preferences; no API keys."""
from __future__ import annotations

import json
import math
import os
import stat
import tempfile
import threading
from pathlib import Path
from typing import Any

from photo_search.config import catalog_db_path
from photo_search.map_provider_config import MapProviderConfigError, _reject_reparse

_LOCK = threading.RLock()
_ENGINES = {"baidu", "maplibre"}


def _path(root: str | Path, name: str = "map-engine.json") -> Path:
    root = Path(root).absolute()
    cursor = Path(root.anchor)
    for part in root.parts[1:]:
        cursor = cursor / part
        _reject_reparse(cursor)
    directory = root / "settings"
    target = directory / name
    for path in (directory, target):
        _reject_reparse(path)
        try:
            info = path.lstat()
        except FileNotFoundError:
            continue
        if path == directory and not stat.S_ISDIR(info.st_mode):
            raise MapProviderConfigError("settings path must be a directory")
        if path == target and not stat.S_ISREG(info.st_mode):
            raise MapProviderConfigError("map settings must be a regular file")
    return target


def _view(value: Any) -> dict[str, Any]:
    if not isinstance(value, dict) or set(value) != {"center", "zoom"}:
        raise MapProviderConfigError("invalid map view")
    center, zoom = value["center"], value["zoom"]
    if (not isinstance(center, list) or len(center) != 2 or
            any(type(n) not in (int, float) or not math.isfinite(n) for n in [*center, zoom]) or
            not -180 <= center[0] <= 180 or not -90 <= center[1] <= 90 or not 0 <= zoom <= 19):
        raise MapProviderConfigError("invalid map view")
    return {"center": center, "zoom": zoom}


def read(root: str | Path) -> dict[str, Any]:
    path = _path(root)
    if not path.exists():
        if _path(root, "map-provider-baidu.json").exists():
            return {"engine": "baidu", "views": {}}
        database = catalog_db_path(root)
        _reject_reparse(database.parent)
        _reject_reparse(database)
        if not database.exists():
            return {"engine": "maplibre", "views": {}}
        # Never turn an unreadable or incompatible catalog into a guessed default.
        from photo_search.catalog.migrate import inspect_database
        from photo_search.catalog.sqlite_io import open_readonly

        try:
            version = inspect_database(database)
            if version == 0:
                return {"engine": "maplibre", "views": {}}
            connection = open_readonly(database)
            try:
                row = connection.execute(
                    "SELECT value FROM metadata WHERE key='catalog_bootstrap_generation'"
                ).fetchone()
            finally:
                connection.close()
            if row is not None and str(row[0]) != "1":
                raise MapProviderConfigError("unrecognized catalog generation")
            return {"engine": "maplibre" if row else "baidu", "views": {}}
        except MapProviderConfigError:
            raise
        except Exception as exc:
            raise MapProviderConfigError("map preferences could not be determined") from exc
    try:
        body = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(body, dict) or set(body) != {"engine", "views"} or body["engine"] not in _ENGINES:
            raise ValueError("invalid engine preferences")
        views = body["views"]
        if not isinstance(views, dict) or set(views) - _ENGINES:
            raise ValueError("invalid engine views")
        return {"engine": body["engine"], "views": {key: _view(value) for key, value in views.items()}}
    except (OSError, ValueError, TypeError, KeyError) as exc:
        raise MapProviderConfigError("map preferences could not be read") from exc


def initialize(root: str | Path) -> dict[str, Any]:
    """Freeze the first-start choice before startup workers can create a catalog."""
    with _LOCK:
        current = read(root)
        if _path(root).exists():
            return current
        return write(root, engine=current["engine"])


def write(root: str | Path, *, engine: str | None = None, view_engine: str | None = None,
          view: Any = None) -> dict[str, Any]:
    with _LOCK:
        current = read(root)
        if engine is not None:
            if not isinstance(engine, str) or engine not in _ENGINES:
                raise MapProviderConfigError("invalid map engine")
            current["engine"] = engine
        if view_engine is not None:
            if not isinstance(view_engine, str) or view_engine not in _ENGINES:
                raise MapProviderConfigError("invalid map engine")
            current["views"][view_engine] = _view(view)
        target = _path(root)
        target.parent.mkdir(parents=True, exist_ok=True)
        target = _path(root)
        fd, temp_name = tempfile.mkstemp(prefix=".map-engine-", suffix=".tmp", dir=target.parent)
        temp = Path(temp_name)
        try:
            if os.name != "nt":
                os.chmod(temp, 0o600)
            with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as stream:
                json.dump(current, stream, ensure_ascii=False, separators=(",", ":"))
                stream.flush()
                os.fsync(stream.fileno())
            _path(root)
            os.replace(temp, target)
        except Exception:
            temp.unlink(missing_ok=True)
            raise
        return current
