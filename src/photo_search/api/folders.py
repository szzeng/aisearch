"""Read-only folders derived from registered, present catalog locations."""
from __future__ import annotations

import base64
import binascii
import hashlib
import json
import ntpath
from typing import Any

from photo_search.api.errors import ApiError
from photo_search.catalog.errors import CatalogError
from photo_search.catalog.image_policy import image_location_sql
from photo_search.catalog.paths import path_key
from photo_search.places.revision import read_filter_revision


def scan_fence(connection: Any, source_id: int) -> list[Any]:
    """Refuse folder reads during a scan and bind later cursors to its outcome."""
    active = connection.execute(
        "SELECT scan_id,state FROM scan_runs WHERE source_id=? AND state IN ('QUEUED','RUNNING','BLOCKED') LIMIT 1",
        (int(source_id),),
    ).fetchone()
    if active is not None:
        message = ("图库同步尚未完成或已中断，请完成同步后重新打开文件夹。" if active["state"] == "BLOCKED"
                   else "图库正在扫描或同步，请完成后重新打开文件夹。")
        raise ApiError("FOLDER_SCAN_IN_PROGRESS", message, status=409)
    last = connection.execute(
        "SELECT scan_id,state,started_at,finished_at FROM scan_runs WHERE source_id=? ORDER BY scan_id DESC LIMIT 1",
        (int(source_id),),
    ).fetchone()
    return [] if last is None else [last["scan_id"], last["state"], last["started_at"], last["finished_at"]]


def normalize_directory(path: str) -> str:
    if path == "":
        return ""
    parts = path.replace("/", "\\").split("\\")
    if any(part in (".", "..") or any(ord(ch) < 32 or ch in ':*?"<>|' for ch in part)
           for part in parts):
        raise ApiError("VALIDATION_ERROR", "无效的文件夹路径", status=422)
    try:
        return path_key(path)
    except CatalogError as exc:
        raise ApiError("VALIDATION_ERROR", "无效的文件夹路径", status=422) from exc


def location_predicate(alias: str, source_id: int, path: str, recursive: bool) -> tuple[str, list[Any]]:
    key = normalize_directory(path)
    prefix = key + "\\" if key else ""
    clauses = [f"{alias}.source_id=?", f"{alias}.availability='PRESENT'", f"{alias}.asset_id IS NOT NULL",
               f"({image_location_sql(alias)} OR LOWER(SUBSTR({alias}.relative_path,-4))='.mp4')"]
    args: list[Any] = [int(source_id)]
    if prefix:
        clauses += [f"{alias}.path_key>=?", f"{alias}.path_key<?"]
        args += [prefix, key + "]"]
    if not recursive:
        clauses.append(f"instr(substr({alias}.path_key,?),char(92))=0")
        args.append(len(prefix) + 1)
    return " AND ".join(clauses), args


def folder_page(catalog: Any, *, source_id: int, path: str = "", cursor: str | None = None,
                limit: int = 50) -> dict[str, Any]:
    key = normalize_directory(path)
    prefix = key + "\\" if key else ""
    size = max(1, min(int(limit), 60))
    with catalog.read_snapshot() as connection:
        source = connection.execute("SELECT source_id FROM source_roots WHERE source_id=?", (source_id,)).fetchone()
        if source is None:
            raise ApiError("SOURCE_NOT_FOUND", "图库不存在", status=404)
        revision = read_filter_revision(connection)
        scan = scan_fence(connection, source_id)
        scope_key = hashlib.sha256(key.encode("utf-8")).hexdigest()
        previous = ""
        if cursor:
            try:
                if len(cursor) > 65536:
                    raise ValueError
                data = json.loads(base64.urlsafe_b64decode(cursor + "=" * (-len(cursor) % 4)))
                if (data[:4] != [source_id, scope_key, revision, scan] or len(data) != 5
                        or not isinstance(data[4], str) or len(data[4]) > 4096):
                    raise ValueError
                previous = data[4]
            except (ValueError, TypeError, UnicodeError, IndexError, KeyError, binascii.Error) as exc:
                raise ApiError("INVALID_CURSOR", "文件夹范围已变化，请重新打开", status=409) from exc
        where, args = location_predicate("l", source_id, key, True)
        start = len(prefix) + 1
        lower = prefix + previous + "]" if previous else prefix
        folders = []
        children = []
        depth = 0 if not key else len(key.split("\\"))
        # Each seek returns the next direct child and skips its entire subtree.
        # Direct files and missing rows may still be visited by the index walk.
        for _ in range(size + 1):
            row = connection.execute(
                "SELECT l.path_key,l.relative_path FROM file_locations l "
                "JOIN assets a ON a.asset_id=l.asset_id AND a.state='ACTIVE' "
                f"WHERE {where} AND l.path_key>=? AND instr(substr(l.path_key,?),char(92))>0 "
                "ORDER BY l.path_key LIMIT 1", [*args, lower, start],
            ).fetchone()
            if row is None:
                break
            child = str(row["path_key"])[len(prefix):].split("\\", 1)[0]
            pieces = str(row["relative_path"]).replace("/", "\\").split("\\")
            name = pieces[depth] if depth < len(pieces) else child
            children.append(child)
            folders.append({"name": name, "path": prefix + child})
            lower = prefix + child + "]"
        next_cursor = None
        if len(folders) > size:
            raw = json.dumps([source_id, scope_key, revision, scan, children[size - 1]], ensure_ascii=False).encode()
            next_cursor = base64.urlsafe_b64encode(raw).decode().rstrip("=")
        return {"source_id": source_id, "path": key, "folders": folders[:size],
                "next_cursor": next_cursor, "catalog_filter_revision": revision}


def asset_folders(catalog: Any, *, asset_id: int) -> dict[str, Any]:
    with catalog.read_snapshot() as connection:
        rows = connection.execute(
            "SELECT l.source_id,s.display_name,l.relative_path FROM file_locations l "
            "JOIN source_roots s ON s.source_id=l.source_id JOIN assets a ON a.asset_id=l.asset_id "
            "WHERE l.asset_id=? AND l.availability='PRESENT' AND a.state='ACTIVE' "
            f"AND ({image_location_sql('l')} OR LOWER(SUBSTR(l.relative_path,-4))='.mp4') "
            "ORDER BY l.source_id,l.path_key", (asset_id,),
        ).fetchall()
        folders = []
        seen = set()
        for row in rows:
            directory = ntpath.dirname(str(row["relative_path"]).replace("/", "\\"))
            try:
                key = normalize_directory(directory)
            except ApiError:
                continue
            identity = (int(row["source_id"]), key)
            if identity in seen:
                continue
            seen.add(identity)
            folders.append({"source_id": identity[0], "source_name": row["display_name"], "path": key})
        return {"asset_id": asset_id, "folders": folders}
