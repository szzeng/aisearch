"""Bounded personal people/album projections over existing authoritative facts."""

from __future__ import annotations

import base64
import binascii
import json
from typing import Any

from photo_search.api.errors import INVALID_CURSOR, VALIDATION_ERROR, ApiError
from photo_search.api.queries import _encode_position, read_asset_page_in_snapshot
from photo_search.catalog.video import media_asset_sql
from photo_search.face.contract import (
    FACE_ARTIFACT_REVISION,
    FACE_DETAIL_SPEC_REVISION,
    FACE_PROCESSOR_ID,
    FACE_SPEC_REVISION,
    FACE_VIDEO_HD_SPEC_REVISION,
)
from photo_search.face.detail_policy import superseded_machine_sql
from photo_search.persons.contracts import PERSON_REVISION_CONFLICT, fail
from photo_search.persons.identity import resolve_canonical_person_id
from photo_search.persons.members import MEMBER_PREDICATE
from photo_search.persons.quality_policy import (
    POLICY_REVISION,
    fails_sql,
    qualifies_sql,
    reason_sql,
)
from photo_search.persons.read import person_summary
from photo_search.places.revision import read_filter_revision
from photo_search.taken_time import contract as taken_time_contract
from photo_search.taken_time import effective_catalog
from photo_search.taken_time.read import rules_version_matches


def _encode(binding: list[Any], position: Any) -> str:
    data = json.dumps([*binding, position], ensure_ascii=False, separators=(",", ":"))
    return base64.urlsafe_b64encode(data.encode()).decode().rstrip("=")


def _position(cursor: str | None, binding: list[Any], default: Any) -> Any:
    if not cursor:
        return default
    try:
        if len(cursor) > 2048:
            raise ValueError
        values = json.loads(
            base64.b64decode(cursor + "=" * (-len(cursor) % 4), altchars=b"-_", validate=True)
        )
        if not isinstance(values, list) or values[:-1] != binding:
            raise ValueError
        return values[-1]
    except (ValueError, TypeError, UnicodeError, binascii.Error) as error:
        raise ApiError(INVALID_CURSOR, "the people list changed; reload it", status=409) from error


def _album_summary(connection: Any, row: Any) -> dict[str, Any]:
    """Choose a display avatar from effective members without changing stored human facts."""
    summary = person_summary(connection, row)
    # The stored cover is the first ordering key, so a valid effective member
    # wins regardless of its quality. Only invalid/unset covers need a full sort.
    if row["avatar_face_id"]:
        stored = connection.execute(
            "SELECT f.face_id FROM faces AS f JOIN face_person_links AS l ON l.face_id = f.face_id "
            "JOIN assets AS a ON a.asset_id = f.asset_id "
            "WHERE f.face_id = ? AND l.person_id = ? AND a.state = 'ACTIVE' AND "
            + MEMBER_PREDICATE,
            (str(row["avatar_face_id"]), summary["person_id"]),
        ).fetchone()
        if stored is not None:
            return summary
    avatar = connection.execute(
        "SELECT f.face_id FROM face_person_links AS l JOIN faces AS f ON f.face_id = l.face_id "
        "JOIN assets AS a ON a.asset_id = f.asset_id WHERE l.person_id = ? "
        "AND a.state = 'ACTIVE' AND "
        + MEMBER_PREDICATE
        + " ORDER BY (f.face_id = ?) DESC, (f.quality_state = 'OK') DESC, "
        "(f.spec_revision = ?) DESC, f.face_pixels DESC, f.face_id LIMIT 1",
        (summary["person_id"], row["avatar_face_id"] or "", FACE_SPEC_REVISION),
    ).fetchone()
    face_id = None if avatar is None else str(avatar["face_id"])
    summary["avatar_face_id"] = face_id
    summary["thumbnail_url"] = None if face_id is None else f"/api/v1/faces/{face_id}/thumbnail"
    return summary


def _album_summaries(
    connection: Any, rows: list[Any], *, reuse_asset_counts: bool = False, quality_view: str = "all",
    fast_stored_avatars: bool = False,
) -> list[dict[str, Any]]:
    """Project one bounded people page with constant-count member/cover reads."""
    if not rows:
        return []
    values = ", ".join("(?, ?)" for _ in rows)
    parameters = tuple(
        value
        for row in rows
        for value in (int(row["person_id"]), row["avatar_face_id"] or "")
    )
    page = f"WITH page(person_id, stored_avatar) AS (VALUES {values}) "
    photo_sql, _photo_parameters = media_asset_sql(asset_alias="f")
    asset_count_column = (
        "" if reuse_asset_counts else f", COUNT(DISTINCT CASE WHEN {photo_sql} THEN f.asset_id END) AS asset_count"
    )
    members = connection.execute(
        page
        + "SELECT page.person_id, COUNT(*) AS face_count"
        + asset_count_column
        + " "
        "FROM page JOIN face_person_links AS l ON l.person_id = page.person_id "
        "JOIN faces AS f ON f.face_id = l.face_id WHERE "
        + MEMBER_PREDICATE
        + " GROUP BY page.person_id",
        parameters,
    ).fetchall()
    page_asset_counts = (
        {int(row["person_id"]): int(row["page_asset_count"]) for row in rows}
        if reuse_asset_counts
        else {}
    )
    counts = {
        int(member["person_id"]): (
            int(member["face_count"]),
            page_asset_counts[int(member["person_id"])]
            if reuse_asset_counts
            else int(member["asset_count"]),
        )
        for member in members
    }
    avatar_ids: dict[int, str] = {}
    missing_rows = rows
    if fast_stored_avatars:
        stored = connection.execute(
            page
            + "SELECT page.person_id, f.face_id FROM page JOIN faces AS f ON f.face_id=page.stored_avatar "
            "JOIN face_person_links AS l ON l.face_id=f.face_id AND l.person_id=page.person_id "
            "JOIN assets AS a ON a.asset_id=f.asset_id WHERE a.state='ACTIVE' AND "
            + MEMBER_PREDICATE,
            parameters,
        ).fetchall()
        avatar_ids = {int(avatar["person_id"]): str(avatar["face_id"]) for avatar in stored}
        missing_rows = [row for row in rows if int(row["person_id"]) not in avatar_ids]
    if missing_rows:
        avatar_values = ", ".join("(?, ?)" for _ in missing_rows)
        avatar_params = tuple(value for row in missing_rows for value in (int(row["person_id"]), row["avatar_face_id"] or ""))
        avatars = connection.execute(
            f"WITH page(person_id, stored_avatar) AS (VALUES {avatar_values}) "
            + "SELECT person_id, face_id FROM (SELECT page.person_id, f.face_id, "
            "ROW_NUMBER() OVER (PARTITION BY page.person_id ORDER BY "
            "(f.face_id = page.stored_avatar) DESC, "
            + (qualifies_sql("f") + " DESC, " if quality_view == "clean" else "")
            + "(f.quality_state = 'OK') DESC, (f.spec_revision = ?) DESC, f.face_pixels DESC, f.face_id) AS position "
            "FROM page JOIN face_person_links AS l ON l.person_id = page.person_id "
            "JOIN faces AS f ON f.face_id = l.face_id JOIN assets AS a ON a.asset_id = f.asset_id "
            "WHERE a.state = 'ACTIVE' AND "
            + MEMBER_PREDICATE
            + ") WHERE position = 1",
            (*avatar_params, FACE_SPEC_REVISION),
        ).fetchall()
        avatar_ids.update({int(avatar["person_id"]): str(avatar["face_id"]) for avatar in avatars})
    summaries = []
    for row in rows:
        person_id = int(row["person_id"])
        face_count, asset_count = counts.get(person_id, (0, 0))
        face_id = avatar_ids.get(person_id)
        summaries.append(
            {
                "person_id": person_id,
                "name": None if row["name"] is None else str(row["name"]),
                "revision": int(row["revision"]),
                "avatar_face_id": face_id,
                "face_count": face_count,
                "asset_count": asset_count,
                "thumbnail_url": None if face_id is None else f"/api/v1/faces/{face_id}/thumbnail",
            }
        )
    return summaries


def set_cover(
    catalog: Any, *, person_id: int, face_id: str, expected_revision: int
) -> dict[str, Any]:
    """Replace display metadata, keeping face ownership and all derived indexes intact."""
    with catalog.write() as connection:
        canonical = resolve_canonical_person_id(connection, person_id)
        row = connection.execute(
            "SELECT * FROM persons WHERE person_id = ?", (canonical,)
        ).fetchone()
        if int(row["revision"]) != expected_revision:
            raise fail(
                PERSON_REVISION_CONFLICT,
                "the current person revision is not the expected one",
                person_id=person_id,
                canonical_person_id=canonical,
                expected_revision=expected_revision,
                current_revision=int(row["revision"]),
            )
        member = connection.execute(
            "SELECT 1 FROM face_person_links AS l JOIN faces AS f ON f.face_id = l.face_id "
            "JOIN assets AS a ON a.asset_id = f.asset_id "
            "WHERE l.person_id = ? AND l.face_id = ? AND a.state = 'ACTIVE' AND "
            + MEMBER_PREDICATE,
            (canonical, face_id),
        ).fetchone()
        if member is None:
            raise ApiError(
                VALIDATION_ERROR, "choose a current face of this person as cover", status=422
            )
        changed = row["avatar_face_id"] != face_id
        if changed:
            connection.execute(
                "UPDATE persons SET avatar_face_id = ?, revision = revision + 1, updated_at = ? "
                "WHERE person_id = ?",
                (face_id, catalog.now_ms(), canonical),
            )
            row = connection.execute(
                "SELECT * FROM persons WHERE person_id = ?", (canonical,)
            ).fetchone()
        return {"changed": changed, "person": _album_summary(connection, row)}


def _photo_person_faces(connection: Any, *, asset_id: int, person_id: int) -> dict[str, Any]:
    rows = connection.execute(
        "SELECT f.face_id, f.bbox_json FROM faces AS f JOIN face_person_links AS l ON l.face_id = f.face_id "
        "WHERE f.asset_id = ? AND l.person_id = ? AND "
        + MEMBER_PREDICATE
        + " ORDER BY (f.spec_revision = ?) DESC, f.face_pixels DESC, f.face_id LIMIT 9",
        (asset_id, person_id, FACE_SPEC_REVISION),
    ).fetchall()
    return {
        "person_faces": [
            {
                "face_id": str(r["face_id"]),
                "thumbnail_url": f"/api/v1/faces/{r['face_id']}/thumbnail",
            }
            for r in rows[:8]
        ],
        "person_faces_has_more": len(rows) > 8,
    }


def _photo_page_facts(
    connection: Any, *, asset_ids: list[int], person_id: int
) -> tuple[dict[int, dict[str, Any] | None], dict[int, dict[str, Any]]]:
    """Read time and member-face projections for only the current bounded photo page."""
    if not asset_ids:
        return {}, {}
    placeholders = ", ".join("?" for _ in asset_ids)
    time_views: dict[int, dict[str, Any] | None] = {asset_id: None for asset_id in asset_ids}
    if rules_version_matches(connection):
        rows = connection.execute(
            "SELECT asset_id, taken_at_sort, time_source, time_confidence, "
            "timezone_offset, camera FROM asset_media_time_facts "
            f"WHERE asset_id IN ({placeholders})",
            tuple(asset_ids),
        ).fetchall()
        for row in rows:
            sort_key = None if row["taken_at_sort"] is None else int(row["taken_at_sort"])
            source = str(row["time_source"])
            time_views[int(row["asset_id"])] = {
                "taken_at": (
                    None
                    if sort_key is None
                    else taken_time_contract.normalize_bound(sort_key)
                ),
                "taken_at_sort": sort_key,
                "time_source": source,
                "time_confidence": str(row["time_confidence"]),
                "timezone_offset_minutes": (
                    None if row["timezone_offset"] is None else int(row["timezone_offset"])
                ),
                "label": taken_time_contract.label_for(source),
                "camera": None if row["camera"] is None else str(row["camera"]),
            }
    return time_views, photo_page_faces(connection, asset_ids=asset_ids, person_id=person_id)


def photo_page_faces(
    connection: Any, *, asset_ids: list[int], person_id: int, groups_only: bool = False
) -> dict[int, dict[str, Any]]:
    """Restrict face lookups to this page even for a person with many photos."""
    if not asset_ids:
        return {}
    placeholders = ", ".join("?" for _ in asset_ids)
    group = (
        "AND EXISTS (SELECT 1 FROM faces other WHERE other.asset_id=f.asset_id "
        "AND other.spec_revision=f.spec_revision AND other.input_revision=f.input_revision "
        "AND other.artifact_id=f.artifact_id AND other.face_id<>f.face_id) " if groups_only else ""
    )
    face_rows = connection.execute(
        "SELECT asset_id, face_id, position FROM (SELECT f.asset_id, f.face_id, "
        "ROW_NUMBER() OVER (PARTITION BY f.asset_id ORDER BY "
        "(f.spec_revision = ?) DESC, f.face_pixels DESC, f.face_id) AS position "
        "FROM faces AS f CROSS JOIN face_person_links AS l ON l.face_id = f.face_id "
        f"WHERE f.asset_id IN ({placeholders}) {group}AND l.person_id = ? AND "
        + MEMBER_PREDICATE
        + ") WHERE position <= 9 ORDER BY asset_id, position",
        (FACE_SPEC_REVISION, *asset_ids, int(person_id)),
    ).fetchall()
    grouped: dict[int, list[str]] = {}
    for row in face_rows:
        grouped.setdefault(int(row["asset_id"]), []).append(str(row["face_id"]))
    faces = {
        asset_id: {
            "person_faces": [
                {"face_id": face_id, "thumbnail_url": f"/api/v1/faces/{face_id}/thumbnail"}
                for face_id in face_ids[:8]
            ],
            "person_faces_has_more": len(face_ids) > 8,
        }
        for asset_id, face_ids in grouped.items()
    }
    return faces


def people_page(
    catalog: Any,
    *,
    kind: str,
    q: str,
    limit: int,
    cursor: str | None,
    sort: str = "person_id",
    visibility: str = "all",
    ignore_state: str | None = None,
    quality_view: str = "all",
    collection_state: str = "all",
) -> dict[str, Any]:
    """Bind identities, ordering, summaries and cursor to one authority snapshot."""
    with catalog.read_snapshot():
        return _people_page(
            catalog, kind=kind, q=q, limit=limit, cursor=cursor, sort=sort,
            visibility=visibility, ignore_state=ignore_state, quality_view=quality_view,
            collection_state=collection_state,
        )


def _people_page(
    catalog: Any,
    *,
    kind: str,
    q: str,
    limit: int,
    cursor: str | None,
    sort: str = "person_id",
    visibility: str = "all",
    ignore_state: str | None = None,
    quality_view: str = "all",
    collection_state: str = "all",
) -> dict[str, Any]:
    if (
        kind not in ("all", "named", "unnamed")
        or sort not in ("person_id", "photos_desc", "photos_recent_desc")
        or visibility not in ("all", "visible", "hidden")
        or ignore_state not in (None, "TEMPORARY", "EXCLUDED")
        or (ignore_state is not None and visibility != "hidden")
        or quality_view not in ("all", "clean")
        or collection_state not in ("all", "none")
        or len(q) > 200
    ):
        raise ApiError(VALIDATION_ERROR, "invalid person query", status=422)
    query = q.strip()
    # Keep the legacy person_id cursor binding byte-for-byte compatible. Each sort mode
    # has its own version prefix, so a cursor cannot cross from one ordering to the other.
    binding = [
        "people1" if sort == "person_id" else "people-count1" if sort == "photos_desc" else "people-recent1",
        kind,
        query,
        read_filter_revision(catalog.connection),
    ]
    if visibility != "all":
        binding = [binding[0] + "-visibility1", visibility, *binding[1:]]
    if ignore_state is not None:
        binding = [binding[0] + "-ignore-state1", ignore_state, *binding]
    if quality_view != "all":
        binding = [binding[0] + "-quality1", quality_view, POLICY_REVISION, *binding[1:]]
    collection_cte = ""
    if collection_state == "none":
        from photo_search.persons import collections

        version = collections.membership_version(catalog.connection)
        binding = ["people-collection-none1", version, *binding]
        collection_cte = collections._canonical_cte()
    after = _position(cursor, binding, 0 if sort == "person_id" else None)
    candidate_conditions = ["p.merged_into IS NULL"]
    candidate_parameters: list[Any] = []
    if visibility == "visible":
        candidate_conditions.append(
            "NOT EXISTS (SELECT 1 FROM person_hidden AS h WHERE h.person_id = p.person_id)"
        )
    elif visibility == "hidden":
        candidate_conditions.append(
            "EXISTS (SELECT 1 FROM person_hidden AS h WHERE h.person_id = p.person_id)"
        )
    if ignore_state is not None:
        candidate_conditions.append(
            "EXISTS (SELECT 1 FROM person_hidden AS h WHERE h.person_id=p.person_id AND h.ignore_state=?)"
        )
        candidate_parameters.append(ignore_state)
    if kind == "named":
        candidate_conditions.append("p.name IS NOT NULL")
    elif kind == "unnamed":
        candidate_conditions.append("p.name IS NULL")
    # Empty identities stay available to history/undo and canonical ID reads, but
    # leave every day-to-day list before COUNT, ordering, and cursor pagination.
    member_exists = (
        "EXISTS (SELECT 1 FROM face_person_links AS l "
        "JOIN faces AS f ON f.face_id = l.face_id "
        "JOIN assets AS member_asset ON member_asset.asset_id = f.asset_id "
        "WHERE l.person_id = p.person_id AND member_asset.state = 'ACTIVE' AND "
        + media_asset_sql(asset_alias="member_asset")[0] + " AND "
        + MEMBER_PREDICATE + ")"
    )
    if kind == "unnamed" and quality_view == "clean":
        # Preserve this view's existing exception for manually accepted / excluded
        # faces, while the common effective-member predicate still protects empties.
        member_exists = (
            "EXISTS (SELECT 1 FROM face_person_links AS l "
            "JOIN faces AS f ON f.face_id = l.face_id "
            "JOIN assets AS member_asset ON member_asset.asset_id = f.asset_id "
            "LEFT JOIN face_assignment_controls AS qc ON qc.face_id = f.face_id "
            "WHERE l.person_id = p.person_id AND member_asset.state = 'ACTIVE' AND "
            + media_asset_sql(asset_alias="member_asset")[0] + " AND "
            + MEMBER_PREDICATE
            + " AND (" + qualifies_sql("f")
            + " OR qc.mode = 'MANUAL_ASSIGNED' OR EXISTS (SELECT 1 FROM face_exclusions AS qe "
            "WHERE qe.face_id=f.face_id AND qe.active=1)))"
        )
    candidate_conditions.append(member_exists)
    if query:
        # instr is literal, so '%'/'_' have no surprising wildcard meaning.
        # Search folding is independent of the case-sensitive persisted name_key.
        catalog.connection.create_function(
            "person_search_fold", 1,
            lambda value: None if value is None else str(value).casefold(),
            deterministic=True,
        )
        candidate_conditions.append(
            "(instr(person_search_fold(p.name), ?) > 0 OR EXISTS (SELECT 1 FROM person_aliases AS a "
            "WHERE a.person_id = p.person_id AND instr(person_search_fold(a.alias), ?) > 0))"
        )
        candidate_parameters.extend([query.casefold(), query.casefold()])
    if collection_state == "none":
        candidate_conditions.append(
            "NOT EXISTS (SELECT 1 FROM canonical_members AS cm WHERE cm.person_id = p.person_id)"
        )
    total_row = catalog.read_one(
        collection_cte + "SELECT COUNT(*) AS total FROM persons AS p WHERE "
        + " AND ".join(candidate_conditions),
        tuple(candidate_parameters),
    )
    total = int(total_row["total"])
    if sort == "person_id":
        if type(after) is not int or after < 0:
            raise ApiError(INVALID_CURSOR, "invalid person position", status=422)
        conditions = [*candidate_conditions, "p.person_id > ?"]
        parameters = [*candidate_parameters, after]
        rows = catalog.read_all(
            collection_cte + "SELECT p.* FROM persons AS p WHERE "
            + " AND ".join(conditions)
            + " ORDER BY p.person_id LIMIT ?",
            (*parameters, limit + 1),
        )
    else:
        if after is not None:
            if (
                not isinstance(after, list)
                or len(after) != (2 if sort == "photos_desc" else 3)
                or any(type(value) is not int or value < 0 for value in after)
            ):
                raise ApiError(INVALID_CURSOR, "invalid person position", status=422)
            after_count = after[0]
            if sort == "photos_desc":
                after_person_id = after[1]
            else:
                after_latest_asset_added_at, after_person_id = after[1], after[2]
        if sort == "photos_desc":
            member_counts = (
                "effective_counts AS (SELECT l.person_id, COUNT(DISTINCT f.asset_id) AS asset_count "
                "FROM candidates AS candidate "
                "JOIN face_person_links AS l ON l.person_id = candidate.person_id "
                "JOIN faces AS f ON f.face_id = l.face_id WHERE "
                + MEMBER_PREDICATE
                + " AND " + media_asset_sql(asset_alias="f")[0] + " GROUP BY l.person_id)"
            )
            latest_select = ""
        else:
            member_counts = (
                "effective_counts AS (SELECT l.person_id, COUNT(DISTINCT f.asset_id) AS asset_count, "
                "COALESCE(MAX(a.created_at), 0) AS latest_asset_added_at "
                "FROM candidates AS candidate "
                "JOIN face_person_links AS l ON l.person_id = candidate.person_id "
                "JOIN faces AS f ON f.face_id = l.face_id JOIN assets AS a ON a.asset_id = f.asset_id WHERE "
                + MEMBER_PREDICATE
                + " AND " + media_asset_sql(asset_alias="f")[0] + " GROUP BY l.person_id)"
            )
            latest_select = ", COALESCE(ec.latest_asset_added_at, 0) AS page_latest_asset_added_at"
        continuation_conditions: list[str] = []
        continuation_parameters: list[Any] = []
        if after is not None:
            if sort == "photos_desc":
                continuation_conditions.append(
                    "(COALESCE(ec.asset_count, 0) < ? OR "
                    "(COALESCE(ec.asset_count, 0) = ? AND p.person_id > ?))"
                )
                continuation_parameters.extend([after_count, after_count, after_person_id])
            else:
                continuation_conditions.append(
                    "(COALESCE(ec.asset_count, 0) < ? OR "
                    "(COALESCE(ec.asset_count, 0) = ? AND COALESCE(ec.latest_asset_added_at, 0) < ?) OR "
                    "(COALESCE(ec.asset_count, 0) = ? AND COALESCE(ec.latest_asset_added_at, 0) = ? AND p.person_id > ?))"
                )
                continuation_parameters.extend([
                    after_count, after_count, after_latest_asset_added_at,
                    after_count, after_latest_asset_added_at, after_person_id,
                ])
        rows = catalog.read_all(
            (collection_cte + ", " if collection_cte else "WITH ")
            + "candidates AS (SELECT p.* FROM persons AS p WHERE "
            + " AND ".join(candidate_conditions)
            + "), "
            + member_counts
            + " SELECT p.*, COALESCE(ec.asset_count, 0) AS page_asset_count"
            + latest_select + " "
            "FROM candidates AS p LEFT JOIN effective_counts AS ec ON ec.person_id = p.person_id "
            + ("WHERE " + " AND ".join(continuation_conditions) + " " if continuation_conditions else "")
            + (" ORDER BY COALESCE(ec.asset_count, 0) DESC, p.person_id LIMIT ?" if sort == "photos_desc" else
               " ORDER BY COALESCE(ec.asset_count, 0) DESC, COALESCE(ec.latest_asset_added_at, 0) DESC, p.person_id LIMIT ?"),
            (*candidate_parameters, *continuation_parameters, limit + 1),
        )
    if collection_state == "none":
        from photo_search.persons import collections

        if (
            collections.membership_version(catalog.connection) != binding[1]
            or read_filter_revision(catalog.connection) != binding[-1]
        ):
            raise ApiError(INVALID_CURSOR, "合集成员已变化，请刷新后继续", status=409)
    has_more = len(rows) > limit
    rows = rows[:limit]
    last_position: Any = None
    if has_more and rows:
        if sort == "person_id":
            last_position = int(rows[-1]["person_id"])
        elif sort == "photos_desc":
            last_position = [int(rows[-1]["page_asset_count"]), int(rows[-1]["person_id"])]
        else:
            last_position = [int(rows[-1]["page_asset_count"]), int(rows[-1]["page_latest_asset_added_at"]), int(rows[-1]["person_id"])]
    summaries = (
        _album_summaries(catalog.connection, rows, reuse_asset_counts=True, quality_view=quality_view)
        if sort in ("photos_desc", "photos_recent_desc")
        else _album_summaries(catalog.connection, rows, quality_view=quality_view)
    )
    if collection_state == "all":
        from photo_search.persons import collections

        version = collections.membership_version(catalog.connection)
        projected = collections.project_person_collections(
            catalog.connection, [int(row["person_id"]) for row in rows]
        )
        if collections.membership_version(catalog.connection) != version:
            raise ApiError(INVALID_CURSOR, "合集已变化，请刷新人物列表", status=409)
        for summary in summaries:
            summary["collections"] = projected.get(int(summary["person_id"]), [])
    return {
        "persons": summaries,
        "total": total,
        "has_more": has_more,
        "next_cursor": _encode(binding, last_position) if has_more else None,
        "sort": sort,
    }


def photo_page(
    catalog: Any, cache: Any, *, person_id: int, limit: int, cursor: str | None,
    include_locations: bool = False, before_cursor: str | None = None,
    anchor: str | None = None, before_anchor: str | None = None, order: str = "capture_desc",
    seek_date: str | None = None, navigation_range: bool = False,
    position_summary: bool = False, position_metadata: bool = False,
    seek_position: int | None = None, position_revision: str | None = None,
    position_read_version: str | None = None,
) -> dict[str, Any]:
    """Resolve the person, page and its display facts in one read snapshot."""
    if seek_date is not None or navigation_range or seek_position is not None:
        if order != "effective_desc" or any(value is not None for value in (cursor, before_cursor, anchor, before_anchor)) or (seek_date is not None and navigation_range) or (seek_position is not None and (seek_date is not None or navigation_range)):
            raise ApiError(VALIDATION_ERROR, "人物日期导航需要有效时间排序且不能与游标同时使用", status=422)
        from photo_search.api.timeline import timeline_page
        navigation = timeline_page(catalog, kind="person", person_id=person_id, time_basis="effective",
                                   seek_date=seek_date, navigation_range=navigation_range, limit=limit,
                                   position_summary=position_summary, position_metadata=position_metadata,
                                   seek_position=seek_position, position_revision=position_revision,
                                   position_read_version=position_read_version)
        with catalog.read_snapshot() as connection:
            canonical = resolve_canonical_person_id(connection, person_id)
            revision = read_filter_revision(connection)
            if revision != int(navigation["catalog_filter_revision"]) or not effective_catalog.is_ready(connection):
                raise ApiError("CATALOG_FILTER_REVISION_STALE", "人物照片范围或时间已变化，请重新打开", status=409)
            if navigation_range:
                return {**navigation, "person": {"person_id": canonical}}
            target_id = navigation.get("seek_asset_id")
            if target_id is None:
                return {"person": {"person_id": canonical}, "assets": [], "has_more": False,
                        "seek_asset_id": None, "catalog_filter_revision": revision}
            view = effective_catalog.published_views(connection, [int(target_id)]).get(int(target_id))
            if view is None or view["sort_key"] is None:
                raise ApiError("CATALOG_FILTER_REVISION_STALE", "人物照片时间已变化，请重新打开", status=409)
            inner = _encode_position((1, int(view["sort_key"]), int(target_id), revision), order, revision=revision)
            positioned = _encode(["personphotos1", canonical, order], inner)
            page = _photo_page(catalog, cache, person_id=canonical, limit=limit, cursor=None,
                               include_locations=include_locations, anchor=positioned, order=order)
            if not page["assets"] or int(page["assets"][0]["asset_id"]) != int(target_id):
                raise ApiError("CATALOG_FILTER_REVISION_STALE", "人物照片范围已变化，请重新打开", status=409)
            has_previous = bool(navigation.get("previous_cursor")) or bool(navigation["assets"] and
                int(navigation["assets"][0]["asset_id"]) != int(target_id))
            page.update(seek_asset_id=int(target_id), previous_cursor=page["start_cursor"] if has_previous else None)
            if navigation.get("position_revision") is not None:
                start = seek_position if seek_position is not None else navigation["position_start"] + next(
                    i for i, item in enumerate(navigation["assets"]) if int(item["asset_id"]) == int(target_id))
                page.update(position_start=start, position_total=navigation["position_total"],
                            position_revision=navigation["position_revision"], read_version=navigation["read_version"],
                            position_count=sum(bool(item.get("effective_time") and item["effective_time"].get("value")) for item in page["assets"]))
            return page
    if position_metadata and order != "effective_desc":
        raise ApiError(VALIDATION_ERROR, "人物位置元数据需要有效时间排序", status=422)
    navigation = None
    if position_metadata:
        from photo_search.api.timeline import _position_relation, _scope, timeline_page

        navigation = timeline_page(catalog, kind="person", person_id=person_id, time_basis="effective",
                                   navigation_range=True, position_summary=True)
    with catalog.read_snapshot() as connection:
        page = _photo_page(catalog, cache, person_id=person_id, limit=limit, cursor=cursor,
                           include_locations=include_locations, before_cursor=before_cursor,
                           anchor=anchor, before_anchor=before_anchor, order=order)
        if navigation is not None:
            if navigation["catalog_filter_revision"] != read_filter_revision(connection):
                raise ApiError("CATALOG_FILTER_REVISION_STALE", "人物照片范围已变化，请重新打开", status=409)
            dated = [item for item in page["assets"] if item.get("effective_time") and item["effective_time"].get("value")]
            start = None
            if dated and navigation.get("position_revision") is not None:
                where, values, _ = _scope(catalog, "person", None, person_id, None)
                relation, values = _position_relation(connection, where, values, None, "effective")
                first_id = int(dated[0]["asset_id"])
                first = connection.execute(f"SELECT e.effective_time_sort {relation} AND a.asset_id=?", [*values, first_id]).fetchone()
                if first is None:
                    raise ApiError("CATALOG_FILTER_REVISION_STALE", "人物照片范围已变化，请重新打开", status=409)
                start = int(connection.execute(f"SELECT count(*) {relation} AND (e.effective_time_sort,e.asset_id) > (?,?)",
                                               [*values, int(first[0]), first_id]).fetchone()[0])
            page.update(position_start=start, position_total=navigation.get("position_total"),
                        position_revision=navigation.get("position_revision"), read_version=navigation.get("read_version"),
                        position_count=len(dated))
    return page


def _photo_page(
    catalog: Any, cache: Any, *, person_id: int, limit: int, cursor: str | None,
    include_locations: bool = False, before_cursor: str | None = None,
    anchor: str | None = None, before_anchor: str | None = None, order: str = "capture_desc",
) -> dict[str, Any]:
    canonical = resolve_canonical_person_id(catalog.connection, person_id)
    binding = ["personphotos1", canonical] if order == "capture_desc" else ["personphotos1", canonical, order]
    supplied = [value for value in (cursor, before_cursor, anchor, before_anchor) if value is not None]
    if len(supplied) > 1 or (supplied and not supplied[0]):
        raise ApiError(INVALID_CURSOR, "invalid photo position", status=422)
    reverse = before_cursor is not None or before_anchor is not None
    inner = _position(supplied[0] if supplied else None, binding, None)
    if inner is not None and not isinstance(inner, str):
        raise ApiError(INVALID_CURSOR, "invalid photo position", status=422)
    page = read_asset_page_in_snapshot(
        catalog, cache, limit=limit + 1, cursor=inner, person_ids=(canonical,), order=order,
        capture_reverse=reverse, capture_inclusive=anchor is not None or before_anchor is not None,
    )
    more = len(page["assets"]) > limit
    page["assets"] = page["assets"][:limit]
    if reverse:
        page["assets"].reverse()
    page["has_more"] = bool(page["assets"]) if reverse else more
    page["limit"] = limit
    boundary_ids = [int(item["asset_id"]) for item in (page["assets"][:1] + page["assets"][-1:])]
    facts = {}
    if boundary_ids:
        if order == "effective_desc" and effective_catalog.is_ready(catalog.connection):
            facts = {asset_id: item["sort_key"] for asset_id, item in effective_catalog.published_views(catalog.connection, boundary_ids).items()}
        else:
            facts = {int(row["asset_id"]): row["taken_at_sort"] for row in catalog.read_all(
                "SELECT asset_id,taken_at_sort FROM asset_media_time_facts WHERE asset_id IN (" +
                ",".join("?" for _ in boundary_ids) + ")", tuple(boundary_ids))}
    def cursor_for(item: dict[str, Any] | None) -> str | None:
        if item is None:
            return None
        asset_id = int(item["asset_id"])
        sort_key = facts.get(asset_id)
        position = (int(sort_key is not None), int(sort_key or 0), asset_id, page["catalog_filter_revision"])
        return _encode(binding, _encode_position(position, order, revision=page["catalog_filter_revision"]))
    first = page["assets"][0] if page["assets"] else None
    last = page["assets"][-1] if page["assets"] else None
    page["start_cursor"], page["end_cursor"] = cursor_for(first), cursor_for(last)
    page["next_cursor"] = page["end_cursor"] if last and (reverse or more) else None
    asset_ids = [int(item["asset_id"]) for item in page["assets"]]
    time_views, person_faces = _photo_page_facts(
        catalog.connection, asset_ids=asset_ids, person_id=canonical
    )
    effective_views = effective_catalog.published_views(catalog.connection, asset_ids) if order == "effective_desc" else {}
    location_summaries = {}
    if include_locations:
        from photo_search.api.queries import location_summaries_by_asset
        location_summaries = location_summaries_by_asset(catalog, asset_ids)
    for item in page["assets"]:
        item.pop("current_location", None)
        if include_locations:
            item.update(location_summaries[int(item["asset_id"])])
        item_id = int(item["asset_id"])
        item["taken_time"] = time_views.get(item_id)
        if item_id in effective_views:
            item["effective_time"] = effective_views[item_id]
        item.update(
            person_faces.get(item_id, {"person_faces": [], "person_faces_has_more": False})
        )
    row = catalog.read_one("SELECT * FROM persons WHERE person_id = ?", (canonical,))
    page["person"] = _album_summary(catalog.connection, row)
    return page


def _face_view(catalog: Any, row: Any, prefetched: dict[str, Any] | None = None) -> dict[str, Any]:
    face_id = str(row["face_id"])
    mode = row["mode"] or "AUTO_ALLOWED"
    ignore = (None if prefetched is None else prefetched["ignore"].get(face_id)) if prefetched is not None else catalog.read_one(
        "SELECT ignore_state FROM face_inbox_hidden WHERE face_id = ?", (face_id,)
    )
    ignore_state = None if ignore is None else str(ignore["ignore_state"])
    effective = (None if prefetched is None else prefetched["effective"].get(face_id)) if prefetched is not None else catalog.read_one(
        "SELECT l.person_id FROM face_person_links AS l WHERE l.face_id = ? AND "
        + MEMBER_PREDICATE,
        (face_id,),
    )
    suggested = ([]) if prefetched is not None and ignore_state == "EXCLUDED" else (prefetched["suggested"].get(face_id, []) if prefetched is not None else []) if ignore_state != "EXCLUDED" else []
    if prefetched is None and ignore_state != "EXCLUDED":
        suggested = catalog.read_all(
        "SELECT l.person_id FROM face_person_links AS l JOIN persons AS p ON p.person_id = l.person_id WHERE l.face_id = ? AND l.decision = 'SUGGESTED' AND p.merged_into IS NULL AND NOT EXISTS (SELECT 1 FROM person_hidden AS h WHERE h.person_id=p.person_id AND h.ignore_state='EXCLUDED') AND NOT EXISTS (SELECT 1 FROM face_exclusions AS e WHERE e.face_id = l.face_id AND e.person_id = l.person_id AND e.active = 1) ORDER BY l.confidence DESC, l.person_id LIMIT 3",
        (face_id,),
        )
    suggestions = (
        list(suggested)
        if prefetched is not None
        else [
            _album_summary(
                catalog.connection,
                catalog.read_one("SELECT * FROM persons WHERE person_id = ?", (int(r["person_id"]),)),
            )
            for r in suggested
        ]
    )
    assigned_id = (
        None
        if effective is None
        else int(effective["person_id"]) if prefetched is not None else resolve_canonical_person_id(catalog.connection, int(effective["person_id"]))
    )
    assigned = (
        None
        if assigned_id is None
        else (prefetched["persons"].get(assigned_id) if prefetched is not None else catalog.read_one("SELECT name FROM persons WHERE person_id = ?", (assigned_id,)))
    )
    return {
        "face_id": face_id,
        "asset_id": int(row["asset_id"]),
        "source_detail": str(row["spec_revision"]) == FACE_DETAIL_SPEC_REVISION,
        "write_eligible": None if prefetched is None else face_id in prefetched["write_eligible"],
        "automatic_detail": (face_id in prefetched["automatic_detail"] if prefetched is not None else str(row["spec_revision"]) == FACE_DETAIL_SPEC_REVISION and catalog.read_one(
            "SELECT 1 FROM face_detail_auto_assets WHERE asset_id=? AND input_revision=? AND artifact_id=?",
            (int(row["asset_id"]), row["input_revision"], row["artifact_id"]),
        ) is not None),
        "mode": mode,
        "control_revision": int(row["control_revision"] or 0),
        "ignore_state": ignore_state,
        "assigned_person_id": assigned_id,
        "assigned_person_name": None if assigned is None else assigned["name"],
        "assigned_person_avatar_face_id": None if assigned is None or "avatar_face_id" not in assigned.keys() else assigned["avatar_face_id"],
        "assigned_person_asset_count": 0 if assigned is None or "asset_count" not in assigned.keys() else int(assigned["asset_count"]),
        "thumbnail_url": f"/api/v1/faces/{face_id}/thumbnail",
        "quality_reason": row["quality_reason"],
        "organization_reason": row["organization_reason"],
        "display_quality_reason": row["display_quality_reason"],
        "suggestions": suggestions,
    }


# Only a closed set of reason codes leaves this read projection. Scores and vectors
# remain internal, and the same expression owns list filtering and summary counts.
_ORGANIZATION_REASON = f"""
CASE
 WHEN c.mode = 'MANUAL_UNASSIGNED' THEN 'MANUAL_UNASSIGNED'
 WHEN f.quality_reason IN ('SMALL', 'BLURRY', 'LOW_DETECTION_SCORE') THEN f.quality_reason
 ELSE COALESCE(
  (SELECT CASE WHEN l.reason IN ('BORDERLINE', 'NEAR_TIE', 'SAME_IMAGE_CONFLICT', 'LOW_QUALITY')
    THEN l.reason ELSE 'OTHER_SUGGESTION' END
   FROM face_person_links AS l JOIN persons AS p ON p.person_id = l.person_id
   WHERE l.face_id = f.face_id AND l.decision = 'SUGGESTED' AND p.merged_into IS NULL
    AND NOT EXISTS (SELECT 1 FROM person_hidden AS h WHERE h.person_id=p.person_id AND h.ignore_state='EXCLUDED')
    AND NOT EXISTS (SELECT 1 FROM face_exclusions AS e
     WHERE e.face_id = l.face_id AND e.person_id = l.person_id AND e.active = 1)
   ORDER BY l.confidence DESC, l.person_id LIMIT 1),
  CASE WHEN EXISTS (SELECT 1 FROM face_index_generations AS g
    CROSS JOIN face_index_entries AS i
    WHERE i.generation_id = g.generation_id AND i.face_id = f.face_id AND i.artifact_id = f.artifact_id
     AND i.state = 'CONFIRMED' AND g.state = 'READY' AND g.spec_revision = f.spec_revision)
   THEN 'NO_MATCH'
  WHEN f.spec_revision = '{FACE_DETAIL_SPEC_REVISION}' AND NOT EXISTS (
    SELECT 1 FROM face_detail_auto_assets AS d WHERE d.asset_id = f.asset_id
     AND d.input_revision = f.input_revision AND d.artifact_id = f.artifact_id
  ) AND NOT EXISTS (SELECT 1 FROM face_index_generations AS g
    CROSS JOIN face_index_entries AS i
    WHERE i.generation_id = g.generation_id AND i.face_id = f.face_id AND i.artifact_id = f.artifact_id
      AND g.spec_revision = f.spec_revision)
  THEN 'MANUAL_DETAIL' ELSE 'WAITING_INDEX' END)
END
"""
_FACE_FROM = "FROM faces AS f LEFT JOIN face_assignment_controls AS c ON c.face_id = f.face_id "
_MANUAL_PROTECTED = "(COALESCE(c.mode, '') IN ('MANUAL_ASSIGNED', 'MANUAL_UNASSIGNED') OR EXISTS (SELECT 1 FROM face_exclusions AS qe WHERE qe.face_id=f.face_id AND qe.active=1))"
_SELECT_FACES = (
    "SELECT f.face_id, f.asset_id, f.spec_revision, f.input_revision, f.artifact_id, f.quality_reason, "
    "f.quality_state, f.det_score, f.face_pixels, f.blur_variance, c.mode, c.revision AS control_revision, "
    + _ORGANIZATION_REASON
    + " AS organization_reason, CASE WHEN " + _MANUAL_PROTECTED + " THEN NULL ELSE "
    + reason_sql("f") + " END AS display_quality_reason "
    + _FACE_FROM
)
_NOT_HELD = "NOT EXISTS (SELECT 1 FROM face_redetection_groups AS g WHERE g.state = 'OPEN' AND (g.old_face_id = f.face_id OR EXISTS (SELECT 1 FROM face_redetection_mappings AS m WHERE m.old_face_id = g.old_face_id AND m.new_face_id = f.face_id AND m.state = 'SUGGESTED')))"
# An untouched v1 library remains browsable. After a v2 publication (even NO_FACE),
# obsolete machine faces leave this work queue; human-controlled anchors remain protected.
_VISIBLE = f"(f.spec_revision IN ('{FACE_DETAIL_SPEC_REVISION}', '{FACE_VIDEO_HD_SPEC_REVISION}') OR f.spec_revision = ? OR c.mode IN ('MANUAL_ASSIGNED', 'MANUAL_UNASSIGNED') OR EXISTS (SELECT 1 FROM face_exclusions AS e WHERE e.face_id = f.face_id AND e.active = 1) OR (NOT EXISTS (SELECT 1 FROM faces AS n WHERE n.asset_id = f.asset_id AND n.spec_revision = ?) AND NOT EXISTS (SELECT 1 FROM artifacts AS a WHERE a.processor_id = ? AND a.input_revision = f.input_revision AND a.artifact_revision = ? AND a.lifecycle_state = 'PUBLISHED')))"
_VISIBILITY_PARAMETERS = (
    FACE_SPEC_REVISION,
    FACE_SPEC_REVISION,
    FACE_PROCESSOR_ID,
    FACE_ARTIFACT_REVISION,
)
_VISIBLE += " AND NOT " + superseded_machine_sql()
_NO_MEMBER = (
    "NOT EXISTS (SELECT 1 FROM face_person_links AS l WHERE l.face_id = f.face_id AND "
    + MEMBER_PREDICATE
    + ")"
)


def _prefetch_asset_face_views(
    catalog: Any, rows: list[Any], *, include_write_eligibility: bool = True
) -> dict[str, Any]:
    """Load the per-face projection for one bounded photo page with a fixed query count."""
    face_ids = [str(row["face_id"]) for row in rows]
    if not face_ids:
        return {"ignore": {}, "effective": {}, "suggested": {}, "persons": {}, "automatic_detail": set()}
    slots = ",".join("?" for _ in face_ids)
    connection = catalog.connection
    ignore = {
        str(row["face_id"]): row
        for row in catalog.read_all(
            f"SELECT face_id, ignore_state FROM face_inbox_hidden WHERE face_id IN ({slots})", tuple(face_ids)
        )
    }
    effective = {
        str(row["face_id"]): row
        for row in catalog.read_all(
            f"SELECT l.face_id, l.person_id FROM face_person_links AS l WHERE l.face_id IN ({slots}) AND "
            + MEMBER_PREDICATE,
            tuple(face_ids),
        )
    }
    suggested: dict[str, list[Any]] = {}
    suggestion_rows = catalog.read_all(
        "WITH ranked AS (SELECT l.face_id, l.person_id, ROW_NUMBER() OVER (PARTITION BY l.face_id "
        "ORDER BY l.confidence DESC, l.person_id) AS position FROM face_person_links AS l "
        "JOIN persons AS p ON p.person_id=l.person_id WHERE l.face_id IN (" + slots + ") "
        "AND l.decision='SUGGESTED' AND p.merged_into IS NULL "
        "AND NOT EXISTS (SELECT 1 FROM face_inbox_hidden AS ignored WHERE ignored.face_id=l.face_id AND ignored.ignore_state='EXCLUDED') "
        "AND NOT EXISTS (SELECT 1 FROM person_hidden AS h WHERE h.person_id=p.person_id AND h.ignore_state='EXCLUDED') "
        "AND NOT EXISTS (SELECT 1 FROM face_exclusions AS e WHERE e.face_id=l.face_id AND e.person_id=l.person_id AND e.active=1)) "
        "SELECT face_id, person_id FROM ranked WHERE position<=3 ORDER BY face_id, position",
        tuple(face_ids),
    )
    for row in suggestion_rows:
        suggested.setdefault(str(row["face_id"]), []).append(row)
    automatic_detail = {
        str(row["face_id"])
        for row in catalog.read_all(
            f"SELECT f.face_id FROM faces AS f JOIN face_detail_auto_assets AS a ON a.asset_id=f.asset_id "
            f"AND a.input_revision=f.input_revision AND a.artifact_id=f.artifact_id WHERE f.face_id IN ({slots}) "
            "AND f.spec_revision=?",
            (*face_ids, FACE_DETAIL_SPEC_REVISION),
        )
    }
    write_eligible = {
        str(row["face_id"])
        for row in catalog.read_all(
            f"SELECT f.face_id FROM faces AS f WHERE f.face_id IN ({slots}) AND {_NOT_HELD}",
            tuple(face_ids),
        )
    } if include_write_eligibility else set()
    referenced = {int(row["person_id"]) for row in effective.values()}
    referenced.update(int(row["person_id"]) for values in suggested.values() for row in values)
    canonical_rows: dict[int, Any] = {}
    canonical_for: dict[int, int] = {}
    if referenced:
        person_slots = ",".join("?" for _ in referenced)
        redirects = catalog.read_all(
            "WITH RECURSIVE walk(source_id,current_id,next_id,depth,path) AS ("
            f"SELECT person_id,person_id,merged_into,0,printf('/%d/',person_id) FROM persons WHERE person_id IN ({person_slots}) "
            "UNION ALL SELECT w.source_id,p.person_id,p.merged_into,w.depth+1,w.path||printf('%d/',p.person_id) "
            "FROM walk AS w JOIN persons AS p ON p.person_id=w.next_id WHERE w.next_id IS NOT NULL "
            "AND instr(w.path,printf('/%d/',p.person_id))=0) "
            "SELECT source_id,current_id FROM walk WHERE next_id IS NULL",
            tuple(referenced),
        )
        canonical_for = {int(row["source_id"]): int(row["current_id"]) for row in redirects}
        # Preserve the canonical resolver's explicit failure for corrupt redirect
        # chains; valid chains terminate in the CTE regardless of their length.
        for source_id in sorted(referenced - canonical_for.keys()):
            resolve_canonical_person_id(connection, source_id)
        canonical_ids = sorted(set(canonical_for.values()))
        if canonical_ids:
            person_slots = ",".join("?" for _ in canonical_ids)
            canonical_rows = {
                int(row["person_id"]): row
                for row in catalog.read_all(f"SELECT * FROM persons WHERE person_id IN ({person_slots})", tuple(canonical_ids))
            }
        for source_id, canonical_id in list(canonical_for.items()):
            canonical_for[source_id] = canonical_id
        summaries = _album_summaries(
            connection, list(canonical_rows.values()), fast_stored_avatars=not include_write_eligibility
        ) if canonical_rows else []
        summary_by_id = {int(summary["person_id"]): summary for summary in summaries}
    else:
        summary_by_id = {}
    projected_effective = {
        face_id: {"person_id": canonical_for.get(int(row["person_id"]), int(row["person_id"]))}
        for face_id, row in effective.items()
    }
    projected_suggestions = {
        face_id: [
            summary_by_id[canonical_for.get(int(row["person_id"]), int(row["person_id"]))]
            for row in values
            if canonical_for.get(int(row["person_id"]), int(row["person_id"])) in summary_by_id
        ]
        for face_id, values in suggested.items()
    }
    return {
        "ignore": ignore,
        "effective": projected_effective,
        "suggested": projected_suggestions,
        "persons": {**canonical_rows, **summary_by_id},
        "automatic_detail": automatic_detail,
        "write_eligible": write_eligible,
    }


def _inbox_face_views(catalog: Any, rows: list[Any]) -> list[dict[str, Any]]:
    """Batch inbox associations while preserving its legacy projection contract."""
    if not rows:
        return []
    prefetched = _prefetch_asset_face_views(catalog, rows, include_write_eligibility=False)
    views = [_face_view(catalog, row, prefetched) for row in rows]
    for view in views:
        # Inbox historically does not expose asset-page eligibility or assigned
        # person statistics. The backend still validates every write separately.
        view["write_eligible"] = None
        view["assigned_person_avatar_face_id"] = None
        view["assigned_person_asset_count"] = 0
    return views


_HIDDEN_INBOX_WHERE = _NO_MEMBER
_INBOX_ELIGIBLE_WHERE = _VISIBLE + " AND " + _NO_MEMBER + " AND " + _NOT_HELD
_INBOX_WHERE = _INBOX_ELIGIBLE_WHERE + " AND NOT EXISTS (SELECT 1 FROM face_inbox_hidden AS h WHERE h.face_id = f.face_id)"


def _inbox_where(quality_view: str, kind: str = "all") -> str:
    if quality_view not in ("all", "clean"):
        raise ApiError(VALIDATION_ERROR, "invalid quality view", status=422)
    # The quality reason is itself the explicit recovery path. Manual decisions are
    # always visible, and all/omitted retains the original API projection.
    if quality_view == "clean" and kind != "quality":
        return _INBOX_WHERE + " AND (" + qualifies_sql("f") + " OR " + _MANUAL_PROTECTED + ")"
    return _INBOX_WHERE
_INBOX_KINDS = {
    "all": "1 = 1",
    "suggested": "organization_reason IN ('BORDERLINE', 'NEAR_TIE', 'SAME_IMAGE_CONFLICT', 'OTHER_SUGGESTION')",
    "quality": "organization_reason IN ('SMALL', 'BLURRY', 'LOW_DETECTION_SCORE', 'LOW_QUALITY') OR display_quality_reason = 'DISPLAY_LOW_QUALITY'",
    "manual": "organization_reason = 'MANUAL_UNASSIGNED'",
    "pending": "organization_reason IN ('NO_MATCH', 'WAITING_INDEX', 'MANUAL_DETAIL')",
}


def inbox_summary(catalog: Any, *, quality_view: str = "all") -> dict[str, Any]:
    if quality_view not in ("all", "clean"):
        raise ApiError(VALIDATION_ERROR, "invalid quality view", status=422)
    rows = catalog.read_all(
        "SELECT reason, hidden, low_quality, COUNT(*) AS total FROM (SELECT "
        "CASE WHEN " + _NOT_HELD + " THEN " + _ORGANIZATION_REASON
        + " ELSE 'REDETECTION_HOLD' END AS reason, "
        "EXISTS (SELECT 1 FROM face_inbox_hidden AS h WHERE h.face_id=f.face_id) AS hidden, "
        "CASE WHEN " + _NOT_HELD + " AND " + fails_sql("f") + " AND NOT "
        + _MANUAL_PROTECTED + " THEN 1 ELSE 0 END AS low_quality "
        + _FACE_FROM + "WHERE " + _VISIBLE + " AND " + _NO_MEMBER
        + " AND (NOT EXISTS (SELECT 1 FROM face_inbox_hidden AS h WHERE h.face_id=f.face_id) OR NOT ("
        + _NOT_HELD + "))"
        + ") GROUP BY reason, hidden, low_quality",
        _VISIBILITY_PARAMETERS,
    )
    counts: dict[str, int] = {}
    all_total = 0
    quality_hidden = 0
    held = 0
    for row in rows:
        count = int(row["total"])
        reason = str(row["reason"])
        if reason == "REDETECTION_HOLD":
            held += count
            continue
        if bool(row["hidden"]):
            continue
        all_total += count
        if int(row["low_quality"]):
            quality_hidden += count
            if quality_view == "clean":
                continue
        counts[reason] = counts.get(reason, 0) + count
    total = all_total - quality_hidden if quality_view == "clean" else all_total
    failed_index = catalog.read_one(
        "SELECT last_error_code FROM face_index_outbox WHERE state = 'PENDING' "
        "AND last_error_code IS NOT NULL ORDER BY created_at, event_id LIMIT 1"
    )
    error_code = None if failed_index is None else str(failed_index["last_error_code"])
    if error_code not in (None, "ARTIFACT_MISSING", "SPACE_MISMATCH", "INDEX_SUBMISSION_FAILED"):
        error_code = "OTHER"
    return {
        "index_failed": failed_index is not None,
        "index_error": error_code,
        "total": total,
        "all_total": all_total,
        "quality_hidden": quality_hidden,
        "reasons": counts,
        "held": held,
        "quality_view": quality_view,
    }




def _anchor_list(anchor: str | None) -> list[str]:
    if anchor is None:
        return []
    try:
        value = json.loads(anchor) if anchor.startswith("[") else [anchor]
    except (ValueError, TypeError) as error:
        raise ApiError(VALIDATION_ERROR, "invalid anchors", status=422) from error
    if not isinstance(value, list) or not 1 <= len(value) <= 4 or any(not isinstance(item, str) for item in value):
        raise ApiError(VALIDATION_ERROR, "invalid anchors", status=422)
    return value

def _valid_face_id(value: str) -> bool:
    return len(value) == 64 and all(c in "0123456789abcdef" for c in value)

def _face_window_rows(
    catalog: Any, *, source: str, parameters: tuple[Any, ...], binding: list[Any],
    limit: int, cursor: str | None, before_cursor: str | None, anchor: str | None,
) -> tuple[list[Any], bool, str | None, str | None, bool]:
    """Read a bounded face-ID window; caller holds the authoritative snapshot."""
    if sum(value is not None for value in (cursor, before_cursor, anchor)) > 1:
        raise ApiError(VALIDATION_ERROR, "only one face position may be supplied", status=422)
    anchors = _anchor_list(anchor)
    if any(not _valid_face_id(item) for item in anchors):
        raise ApiError(VALIDATION_ERROR, "invalid face anchor", status=422)
    position = _position(before_cursor or cursor, binding, "") if anchor is None else ""
    if not isinstance(position, str) or (position and not _valid_face_id(position)):
        raise ApiError(INVALID_CURSOR, "invalid face position", status=422)
    # Anchor identity must still belong to the current filtered list.
    found = False
    if anchors:
        placeholders = ",".join("?" for _ in anchors)
        ordering = " ".join(f"WHEN ? THEN {index}" for index in range(len(anchors)))
        match = catalog.read_one(
            "SELECT face_id FROM (" + source + ") AS eligible WHERE face_id IN (" + placeholders
            + ") ORDER BY CASE face_id " + ordering + " END LIMIT 1",
            (*parameters, *anchors, *anchors),
        )
        if match:
            position, found = str(match["face_id"]), True
    if before_cursor:
        rows = catalog.read_all(
            "SELECT * FROM (" + source + ") AS eligible WHERE face_id < ? ORDER BY face_id DESC LIMIT ?",
            (*parameters, position, limit + 1),
        )
        more_before = len(rows) > limit
        rows = list(reversed(rows[:limit]))
        more_after = bool(rows)
    elif found:
        before = catalog.read_all(
            "SELECT * FROM (" + source + ") AS eligible WHERE face_id < ? ORDER BY face_id DESC LIMIT ?",
            (*parameters, position, limit // 2 + 1),
        )
        before_count = min(len(before), limit // 2)
        after = catalog.read_all(
            "SELECT * FROM (" + source + ") AS eligible WHERE face_id >= ? ORDER BY face_id LIMIT ?",
            (*parameters, position, limit - before_count + 1),
        )
        more_before = len(before) > before_count
        more_after = len(after) > limit - before_count
        rows = list(reversed(before[:before_count])) + after[:limit - before_count]
    else:
        rows = catalog.read_all(
            "SELECT * FROM (" + source + ") AS eligible WHERE face_id > ? ORDER BY face_id LIMIT ?",
            (*parameters, position, limit + 1),
        )
        more_after = len(rows) > limit
        rows = rows[:limit]
        more_before = bool(cursor and rows)
    previous = _encode(binding, str(rows[0]["face_id"])) if rows and more_before else None
    following = _encode(binding, str(rows[-1]["face_id"])) if rows and more_after else None
    return rows, more_after, following, previous, found

def inbox_page(
    catalog: Any, *, limit: int, cursor: str | None, kind: str = "all", quality_view: str = "all",
    before_cursor: str | None = None, anchor: str | None = None,
) -> dict[str, Any]:
    if kind not in _INBOX_KINDS or quality_view not in ("all", "clean"):
        raise ApiError(VALIDATION_ERROR, "invalid face organization filter", status=422)
    binding = ["faceinbox2", read_filter_revision(catalog.connection), kind]
    if quality_view != "all":
        binding.extend([quality_view, POLICY_REVISION])
    source = ("SELECT * FROM (" + _SELECT_FACES + "WHERE " + _inbox_where(quality_view, kind)
              + ") WHERE " + _INBOX_KINDS[kind])
    rows, has_more, next_cursor, previous_cursor, found = _face_window_rows(
        catalog, source=source, parameters=_VISIBILITY_PARAMETERS, binding=binding, limit=limit,
        cursor=cursor, before_cursor=before_cursor, anchor=anchor,
    )
    return {"faces": _inbox_face_views(catalog, rows), "has_more": has_more,
            "next_cursor": next_cursor, "previous_cursor": previous_cursor, "anchor_found": found}



def inbox_hidden_page(
    catalog: Any, *, limit: int, cursor: str | None, ignore_state: str | None = None,
    before_cursor: str | None = None, anchor: str | None = None,
) -> dict[str, Any]:
    if ignore_state not in (None, "TEMPORARY", "EXCLUDED"):
        raise ApiError(VALIDATION_ERROR, "ignore_state must be TEMPORARY or EXCLUDED", status=422)
    binding = ["faceinboxhidden1"]
    if ignore_state is not None:
        binding.extend([read_filter_revision(catalog.connection), "ignore-state1", ignore_state])
    source = (_SELECT_FACES + "JOIN face_inbox_hidden AS h ON h.face_id=f.face_id WHERE "
              + _HIDDEN_INBOX_WHERE + (" AND h.ignore_state=?" if ignore_state is not None else ""))
    parameters = (ignore_state,) if ignore_state is not None else ()
    rows, has_more, next_cursor, previous_cursor, found = _face_window_rows(
        catalog, source=source, parameters=parameters, binding=binding, limit=limit,
        cursor=cursor, before_cursor=before_cursor, anchor=anchor,
    )
    return {"faces": _inbox_face_views(catalog, rows), "has_more": has_more,
            "next_cursor": next_cursor, "previous_cursor": previous_cursor, "anchor_found": found}



def set_inbox_visibility(
    catalog: Any, *, face_ids: list[str], hidden: bool, ignore_state: str = "TEMPORARY"
) -> dict[str, Any]:
    """Hide or restore explicit face detections atomically without changing their ownership."""
    if not 1 <= len(face_ids) <= 500 or len(set(face_ids)) != len(face_ids):
        raise ApiError(VALIDATION_ERROR, "face_ids must contain 1 to 500 distinct faces", status=422)
    if ignore_state not in ("TEMPORARY", "EXCLUDED"):
        raise ApiError(VALIDATION_ERROR, "ignore_state must be TEMPORARY or EXCLUDED", status=422)
    with catalog.write() as connection:
        for face_id in face_ids:
            exists = connection.execute("SELECT 1 FROM faces WHERE face_id=?", (face_id,)).fetchone()
            if exists is None:
                raise ApiError(VALIDATION_ERROR, "face does not exist", status=422, details={"face_id": face_id})
            marked = connection.execute(
                "SELECT 1 FROM face_inbox_hidden WHERE face_id=?", (face_id,)
            ).fetchone() is not None
            if hidden and not marked:
                eligible = connection.execute(
                    _SELECT_FACES + "WHERE f.face_id=? AND " + _INBOX_ELIGIBLE_WHERE,
                    (face_id, *_VISIBILITY_PARAMETERS),
                ).fetchone()
                if eligible is None:
                    raise ApiError(
                        VALIDATION_ERROR,
                        "only faces currently in the organization inbox can be hidden",
                        status=422,
                        details={"face_id": face_id},
                    )
        changed = 0
        for face_id in face_ids:
            if hidden:
                result = connection.execute(
                    "INSERT INTO face_inbox_hidden(face_id,ignore_state) VALUES (?,?) "
                    "ON CONFLICT(face_id) DO UPDATE SET ignore_state=excluded.ignore_state "
                    "WHERE face_inbox_hidden.ignore_state<>excluded.ignore_state",
                    (face_id, ignore_state),
                )
            else:
                result = connection.execute(
                    "DELETE FROM face_inbox_hidden WHERE face_id=?", (face_id,)
                )
            changed += max(0, int(result.rowcount))
    return {
        "hidden": bool(hidden), "ignore_state": ignore_state,
        "face_count": len(face_ids), "changed": changed,
    }


def _inbox_group_cte(
    kind: str, *, hidden: bool = False, quality_view: str = "all", ignore_state: str | None = None,
    candidate_person_id: int | None = None, selection_only: bool = False,
) -> tuple[str, tuple[Any, ...]]:
    if kind not in _INBOX_KINDS:
        raise ApiError(VALIDATION_ERROR, "invalid face organization filter", status=422)
    if hidden:
        eligible_source = (
            _SELECT_FACES + "JOIN face_inbox_hidden AS h ON h.face_id=f.face_id WHERE "
            + _HIDDEN_INBOX_WHERE
            + (" AND h.ignore_state=?" if ignore_state is not None else "")
        )
        parameters: tuple[Any, ...] = (ignore_state,) if ignore_state is not None else ()
    else:
        eligible_source = _SELECT_FACES + "WHERE " + _inbox_where(quality_view, kind)
        parameters = _VISIBILITY_PARAMETERS
    if candidate_person_id is not None:
        # Prefilter only faces that could choose this person; the winner query
        # still considers every candidate and retains the existing tie rules.
        if selection_only:
            # Drive from the target's indexed suggestions and stop after 501
            # eligible rows, without materializing all suggestions for the person.
            eligible_source = eligible_source.replace(
                "FROM faces AS f", "FROM face_person_links AS target INDEXED BY idx_face_person_links_person CROSS JOIN faces AS f", 1
            )
            eligible_source += " AND target.face_id=f.face_id AND target.person_id=? AND target.decision='SUGGESTED'"
        else:
            eligible_source += (
                " AND f.face_id IN (SELECT target.face_id FROM face_person_links AS target "
                "WHERE target.person_id=? AND target.decision='SUGGESTED')"
            )
        parameters += (candidate_person_id,)
    eligible = (
        "SELECT inbox.*, (SELECT p.person_id FROM face_person_links AS l "
        "JOIN persons AS p ON p.person_id = l.person_id WHERE l.face_id = inbox.face_id "
        "AND l.decision = 'SUGGESTED' AND p.merged_into IS NULL "
        "AND inbox.organization_reason IN ('BORDERLINE','NEAR_TIE','SAME_IMAGE_CONFLICT','OTHER_SUGGESTION') "
        "AND NOT EXISTS (SELECT 1 FROM face_inbox_hidden AS x WHERE x.face_id=inbox.face_id AND x.ignore_state='EXCLUDED') "
        "AND NOT EXISTS (SELECT 1 FROM person_hidden AS h WHERE h.person_id=p.person_id AND h.ignore_state='EXCLUDED') "
        "AND NOT EXISTS (SELECT 1 FROM face_exclusions AS e WHERE e.face_id=l.face_id "
        "AND e.person_id=l.person_id AND e.active=1) "
        "ORDER BY l.confidence DESC, p.person_id ASC LIMIT 1) AS candidate_person_id "
        "FROM (" + eligible_source + ") AS inbox WHERE " + _INBOX_KINDS[kind]
    )
    if selection_only:
        return "WITH eligible AS (" + eligible + ") ", parameters
    return "WITH eligible AS (" + eligible + "), group_counts AS (" \
        "SELECT candidate_person_id, COUNT(DISTINCT asset_id) AS photo_count, " \
        "MIN(face_id) AS representative_face_id FROM eligible WHERE candidate_person_id IS NOT NULL " \
        "GROUP BY candidate_person_id HAVING COUNT(DISTINCT asset_id) >= 2), cards AS (" \
        "SELECT 'candidate_group' AS card_type, 'g:' || printf('%020d', g.candidate_person_id) AS stable_key, " \
        "g.photo_count, g.candidate_person_id, g.representative_face_id, p.name AS candidate_name, NULL AS face_id " \
        "FROM group_counts AS g JOIN persons AS p ON p.person_id=g.candidate_person_id " \
        "UNION ALL SELECT 'single_face', 'f:' || e.face_id, 1, NULL, e.face_id, NULL, e.face_id " \
        "FROM eligible AS e LEFT JOIN group_counts AS g ON g.candidate_person_id=e.candidate_person_id " \
        "WHERE e.candidate_person_id IS NULL OR g.candidate_person_id IS NULL) ", parameters



def _card_window_rows(
    catalog: Any, *, cte: str, parameters: tuple[Any, ...], binding: list[Any],
    limit: int, cursor: str | None, before_cursor: str | None, anchor: str | None,
) -> tuple[list[Any], bool, str | None, str | None, bool]:
    """Locate a current card and its bounded neighborhood in one aggregation."""
    if sum(value is not None for value in (cursor, before_cursor, anchor)) > 1:
        raise ApiError(VALIDATION_ERROR, "only one card position may be supplied", status=422)
    position = _position(before_cursor or cursor, binding, None)
    if before_cursor is not None and position is None:
        raise ApiError(INVALID_CURSOR, "invalid inbox group position", status=422)
    if position is not None and (not isinstance(position, list) or len(position) != 2
        or not isinstance(position[0], int) or position[0] < 1
        or not isinstance(position[1], str) or len(position[1]) > 100):
        raise ApiError(INVALID_CURSOR, "invalid inbox group position", status=422)
    if anchor is None and before_cursor is None:
        predicate = "" if position is None else "WHERE photo_count < ? OR (photo_count = ? AND stable_key > ?)"
        args = () if position is None else (position[0], position[0], position[1])
        rows = catalog.read_all(cte + "SELECT * FROM cards " + predicate
                                + " ORDER BY photo_count DESC, stable_key ASC LIMIT ?",
                                parameters + args + (limit + 1,))
        has_more = len(rows) > limit
        rows = rows[:limit]
        previous = _encode(binding, [int(rows[0]["photo_count"]), str(rows[0]["stable_key"])]) if rows and cursor else None
        following = _encode(binding, [int(rows[-1]["photo_count"]), str(rows[-1]["stable_key"])]) if rows and has_more else None
        return rows, has_more, following, previous, False
    if anchor is not None:
        stable_keys = []
        for item in _anchor_list(anchor):
            if item.startswith("candidate:") and item[10:].isascii() and item[10:].isdigit() and len(item[10:]) <= 19 and int(item[10:]) > 0:
                stable_keys.append("g:" + item[10:].zfill(20))
            elif item.startswith("face:") and _valid_face_id(item[5:]):
                stable_keys.append("f:" + item[5:])
            else:
                raise ApiError(VALIDATION_ERROR, "invalid card anchor", status=422)
        placeholders = ",".join("?" for _ in stable_keys)
        ordering = " ".join(f"WHEN ? THEN {index}" for index in range(len(stable_keys)))
        target = "SELECT rn FROM ranked WHERE stable_key IN (" + placeholders + ") ORDER BY CASE stable_key " + ordering + " END LIMIT 1"
        args = (*stable_keys, *stable_keys)
        start = "MAX(1, COALESCE((SELECT rn FROM target), 1) - CASE WHEN EXISTS (SELECT 1 FROM target) THEN ? ELSE 0 END)"
        start_args = (limit // 2,)
    elif before_cursor:
        target = "SELECT COALESCE(MAX(rn), 0) AS rn FROM ranked WHERE photo_count > ? OR (photo_count = ? AND stable_key < ?)"
        args = (position[0], position[0], position[1])
        start = "MAX(1, (SELECT rn FROM target) - ? + 1)"
        start_args = (limit,)
    elif cursor:
        target = "SELECT COALESCE(MIN(rn), (SELECT COUNT(*)+1 FROM ranked)) AS rn FROM ranked WHERE photo_count < ? OR (photo_count = ? AND stable_key > ?)"
        args = (position[0], position[0], position[1])
        start = "(SELECT rn FROM target)"
        start_args = ()
    else:
        target = "SELECT 1 AS rn"
        args, start, start_args = (), "1", ()
    sql = (cte + ", ranked AS MATERIALIZED (SELECT cards.*, ROW_NUMBER() OVER (ORDER BY photo_count DESC, stable_key ASC) AS rn, "
           "COUNT(*) OVER () AS total FROM cards), target AS (" + target + "), "
           "bounds AS (SELECT " + start + " AS first) "
           "SELECT ranked.*, (SELECT COUNT(*) FROM target) AS target_found FROM ranked, bounds "
           "WHERE ranked.rn >= bounds.first " + ("AND ranked.rn <= (SELECT rn FROM target) " if before_cursor else "")
           + "ORDER BY ranked.rn LIMIT ?")
    rows = catalog.read_all(sql, parameters + args + start_args + (limit,))
    found = bool(anchor and rows and rows[0]["target_found"])
    previous = _encode(binding, [int(rows[0]["photo_count"]), str(rows[0]["stable_key"])]) if rows and rows[0]["rn"] > 1 else None
    following = _encode(binding, [int(rows[-1]["photo_count"]), str(rows[-1]["stable_key"])]) if rows and rows[-1]["rn"] < rows[-1]["total"] else None
    return rows, bool(following), following, previous, found

def inbox_group_page(
    catalog: Any, *, limit: int, cursor: str | None, kind: str = "all", quality_view: str = "all",
    before_cursor: str | None = None, anchor: str | None = None,
) -> dict[str, Any]:
    if quality_view not in ("all", "clean"):
        raise ApiError(VALIDATION_ERROR, "invalid quality view", status=422)
    cte, visibility_parameters = _inbox_group_cte(kind, quality_view=quality_view)
    binding = ["faceinboxgroups1", read_filter_revision(catalog.connection), kind]
    if quality_view != "all":
        binding.extend([quality_view, POLICY_REVISION])
    rows, has_more, next_cursor, previous_cursor, found = _card_window_rows(
        catalog, cte=cte, parameters=visibility_parameters, binding=binding, limit=limit,
        cursor=cursor, before_cursor=before_cursor, anchor=anchor,
    )
    representative_ids = [
        str(row["representative_face_id"] if row["card_type"] == "candidate_group" else row["face_id"])
        for row in rows
    ]
    representative_faces: dict[str, Any] = {}
    if representative_ids:
        placeholders = ", ".join("?" for _ in representative_ids)
        face_rows = catalog.read_all(
            _SELECT_FACES + "WHERE f.face_id IN (" + placeholders + ") AND " + _inbox_where(quality_view, kind),
            (*representative_ids, *_VISIBILITY_PARAMETERS),
        )
        representative_faces = {str(face["face_id"]): face for face in face_rows}
    projected_faces = dict(zip(representative_faces, _inbox_face_views(catalog, list(representative_faces.values())), strict=True))
    cards: list[dict[str, Any]] = []
    for row in rows:
        if row["card_type"] == "candidate_group":
            face = representative_faces.get(str(row["representative_face_id"]))
            cards.append({
                "type": "candidate_group",
                "group_key": f"candidate:{int(row['candidate_person_id'])}",
                "candidate_name": row["candidate_name"],
                "photo_count": int(row["photo_count"]),
                "face": projected_faces[str(face["face_id"])],
            })
        else:
            face = representative_faces.get(str(row["face_id"]))
            cards.append({"type": "single_face", "photo_count": 1, "face": projected_faces[str(face["face_id"])]})
    return {
        "cards": cards,
        "has_more": has_more,
        "next_cursor": next_cursor, "previous_cursor": previous_cursor, "anchor_found": found,
    }


def inbox_group_selection(
    catalog: Any, *, group_key: str, kind: str = "all", quality_view: str = "all",
    hidden: bool = False, ignore_state: str | None = None,
) -> dict[str, Any]:
    """Return a bounded selection snapshot, retaining the browse qualification rules."""
    if not group_key.startswith("candidate:") or not group_key[10:].isdigit():
        raise ApiError(VALIDATION_ERROR, "invalid candidate group", status=422)
    if hidden and ignore_state not in (None, "TEMPORARY"):
        raise ApiError(VALIDATION_ERROR, "invalid hidden candidate group filter", status=422)
    if quality_view not in ("all", "clean"):
        raise ApiError(VALIDATION_ERROR, "invalid quality view", status=422)
    person_id = int(group_key[10:])
    cte, parameters = _inbox_group_cte(
        kind, hidden=hidden, quality_view=quality_view, ignore_state=ignore_state,
        candidate_person_id=person_id, selection_only=True,
    )
    rows = catalog.read_all(
        cte + "SELECT DISTINCT e.face_id, e.asset_id, e.control_revision FROM eligible AS e "
        "WHERE e.candidate_person_id=? LIMIT 501", parameters + (person_id,),
    )
    overflow = len(rows) > 500
    if overflow and len({row["asset_id"] for row in rows}) == 1:
        # A group requires two distinct photos.  If the first 501 faces all
        # belong to one photo, distinguish a vanished group from a valid one.
        other = catalog.read_one(
            cte + "SELECT 1 FROM eligible AS e WHERE e.candidate_person_id=? "
            "AND e.asset_id<>? LIMIT 1", parameters + (person_id, rows[0]["asset_id"]),
        )
        if other is None:
            rows = []
            overflow = False
    if not overflow and len({row["asset_id"] for row in rows}) < 2:
        rows = []
    if not overflow:
        rows = sorted(rows, key=lambda row: str(row["face_id"]))
    return {"group_key": group_key, "overflow": overflow, "faces": [] if overflow else [
        {"face_id": str(row["face_id"]), "control_revision": int(row["control_revision"] or 0)}
        for row in rows
    ]}



def _group_face_window(
    catalog: Any, *, cte: str, parameters: tuple[Any, ...], person_id: int,
    binding: list[Any], limit: int, cursor: str | None, before_cursor: str | None, anchor: str | None,
) -> tuple[list[Any], bool, str | None, str | None, bool]:
    if sum(value is not None for value in (cursor, before_cursor, anchor)) > 1:
        raise ApiError(VALIDATION_ERROR, "only one face position may be supplied", status=422)
    anchors = _anchor_list(anchor)
    if any(not _valid_face_id(item) for item in anchors):
        raise ApiError(VALIDATION_ERROR, "invalid face anchor", status=422)
    value = "" if anchor is not None else _position(before_cursor or cursor, binding, "")
    if not isinstance(value, str) or (value and not _valid_face_id(value)):
        raise ApiError(INVALID_CURSOR, "invalid candidate group position", status=422)
    source = ("SELECT e.* FROM eligible AS e JOIN group_counts AS g "
              "ON g.candidate_person_id=e.candidate_person_id WHERE e.candidate_person_id=?")
    if anchor is None and before_cursor is None:
        rows = catalog.read_all(cte + source + " AND e.face_id>? ORDER BY e.face_id LIMIT ?",
                                parameters + (person_id, value, limit + 1))
        more = len(rows) > limit
        rows = rows[:limit]
        prev = _encode(binding, str(rows[0]["face_id"])) if cursor and rows else None
        nxt = _encode(binding, str(rows[-1]["face_id"])) if more and rows else None
        return rows, more, nxt, prev, False
    if anchors:
        placeholders = ",".join("?" for _ in anchors)
        ordering = " ".join(f"WHEN ? THEN {index}" for index in range(len(anchors)))
        target = "SELECT rn FROM ranked WHERE face_id IN (" + placeholders + ") ORDER BY CASE face_id " + ordering + " END LIMIT 1"
        target_args = (*anchors, *anchors)
    else:
        target = "SELECT COALESCE(MAX(rn), 0) AS rn FROM ranked WHERE face_id<?"
        target_args = (value,)
    first = "MAX(1, COALESCE((SELECT rn FROM target),1) - CASE WHEN EXISTS(SELECT 1 FROM target) THEN ? ELSE 0 END)" if anchor else "MAX(1, (SELECT rn FROM target)-?+1)"
    sql = (cte + ", members AS MATERIALIZED (" + source + "), ranked AS MATERIALIZED ("
           "SELECT members.*, ROW_NUMBER() OVER (ORDER BY face_id) AS rn, COUNT(*) OVER () AS total FROM members), "
           "target AS (" + target + "), bounds AS (SELECT " + first + " AS first) "
           "SELECT ranked.*, (SELECT COUNT(*) FROM target) AS target_found FROM ranked, bounds "
           "WHERE ranked.rn>=bounds.first " + ("AND ranked.rn <= (SELECT rn FROM target) " if before_cursor else "")
           + "ORDER BY ranked.rn LIMIT ?")
    rows = catalog.read_all(sql, parameters + (person_id, *target_args, limit // 2 if anchor else limit, limit))
    prev = _encode(binding, str(rows[0]["face_id"])) if rows and rows[0]["rn"] > 1 else None
    nxt = _encode(binding, str(rows[-1]["face_id"])) if rows and rows[-1]["rn"] < rows[-1]["total"] else None
    return rows, bool(nxt), nxt, prev, bool(anchor and rows and rows[0]["target_found"])

def inbox_group_faces(
    catalog: Any, *, group_key: str, limit: int, cursor: str | None, kind: str = "all", quality_view: str = "all",
    before_cursor: str | None = None, anchor: str | None = None,
) -> dict[str, Any]:
    if not group_key.startswith("candidate:") or not group_key[10:].isdigit():
        raise ApiError(VALIDATION_ERROR, "invalid candidate group", status=422)
    person_id = int(group_key[10:])
    cte, visibility_parameters = _inbox_group_cte(kind, quality_view=quality_view, candidate_person_id=person_id)
    binding = ["faceinboxgroupfaces1", read_filter_revision(catalog.connection), kind, person_id]
    if quality_view != "all":
        binding.extend([quality_view, POLICY_REVISION])
    rows, has_more, next_cursor, previous_cursor, found = _group_face_window(
        catalog, cte=cte, parameters=visibility_parameters, person_id=person_id, binding=binding, limit=limit,
        cursor=cursor, before_cursor=before_cursor, anchor=anchor,
    )
    return {"group_key": group_key, "faces": _inbox_face_views(catalog, rows),
            "has_more": has_more, "next_cursor": next_cursor, "previous_cursor": previous_cursor,
            "anchor_found": found}


def inbox_hidden_group_page(
    catalog: Any, *, limit: int, cursor: str | None, ignore_state: str | None = None,
    before_cursor: str | None = None, anchor: str | None = None,
) -> dict[str, Any]:
    if ignore_state not in (None, "TEMPORARY", "EXCLUDED"):
        raise ApiError(VALIDATION_ERROR, "ignore_state must be TEMPORARY or EXCLUDED", status=422)
    if ignore_state == "EXCLUDED":
        raise ApiError(VALIDATION_ERROR, "EXCLUDED faces use the flat hidden-face endpoint", status=422)
    cte, parameters = _inbox_group_cte("all", hidden=True, ignore_state=ignore_state)
    binding = ["faceinboxhiddengroups1", read_filter_revision(catalog.connection)]
    if ignore_state is not None:
        binding.extend(["ignore-state1", ignore_state])
    rows, has_more, next_cursor, previous_cursor, found = _card_window_rows(
        catalog, cte=cte, parameters=parameters, binding=binding, limit=limit,
        cursor=cursor, before_cursor=before_cursor, anchor=anchor,
    )
    representative_ids = [
        str(row["representative_face_id"] if row["card_type"] == "candidate_group" else row["face_id"])
        for row in rows
    ]
    faces_by_id: dict[str, Any] = {}
    if representative_ids:
        placeholders = ", ".join("?" for _ in representative_ids)
        face_rows = catalog.read_all(
            _SELECT_FACES + "JOIN face_inbox_hidden AS h ON h.face_id=f.face_id "
            + "WHERE f.face_id IN (" + placeholders + ") AND " + _HIDDEN_INBOX_WHERE
            + (" AND h.ignore_state=?" if ignore_state is not None else ""),
            (*representative_ids, *((ignore_state,) if ignore_state is not None else ())),
        )
        faces_by_id = {str(face["face_id"]): face for face in face_rows}
    projected_faces = dict(zip(faces_by_id, _inbox_face_views(catalog, list(faces_by_id.values())), strict=True))
    cards: list[dict[str, Any]] = []
    for row, face_id in zip(rows, representative_ids, strict=True):
        face = faces_by_id.get(face_id)
        if row["card_type"] == "candidate_group":
            cards.append({
                "type": "candidate_group",
                "group_key": f"candidate:{int(row['candidate_person_id'])}",
                "candidate_name": row["candidate_name"],
                "photo_count": int(row["photo_count"]),
                "face": projected_faces[str(face["face_id"])],
            })
        else:
            cards.append({"type": "single_face", "photo_count": 1, "face": projected_faces[str(face["face_id"])]})
    return {
        "cards": cards,
        "has_more": has_more,
        "next_cursor": next_cursor, "previous_cursor": previous_cursor, "anchor_found": found,
    }


def inbox_hidden_group_faces(
    catalog: Any, *, group_key: str, limit: int, cursor: str | None, ignore_state: str | None = None,
    before_cursor: str | None = None, anchor: str | None = None,
) -> dict[str, Any]:
    if ignore_state not in (None, "TEMPORARY", "EXCLUDED"):
        raise ApiError(VALIDATION_ERROR, "ignore_state must be TEMPORARY or EXCLUDED", status=422)
    if ignore_state == "EXCLUDED":
        raise ApiError(VALIDATION_ERROR, "EXCLUDED faces use the flat hidden-face endpoint", status=422)
    if not group_key.startswith("candidate:") or not group_key[10:].isdigit():
        raise ApiError(VALIDATION_ERROR, "invalid candidate group", status=422)
    person_id = int(group_key[10:])
    cte, parameters = _inbox_group_cte("all", hidden=True, ignore_state=ignore_state, candidate_person_id=person_id)
    binding = [
        "faceinboxhiddengroupfaces1", read_filter_revision(catalog.connection), person_id
    ]
    if ignore_state is not None:
        binding.extend(["ignore-state1", ignore_state])
    rows, has_more, next_cursor, previous_cursor, found = _group_face_window(
        catalog, cte=cte, parameters=parameters, person_id=person_id, binding=binding, limit=limit,
        cursor=cursor, before_cursor=before_cursor, anchor=anchor,
    )
    return {"group_key": group_key, "faces": _inbox_face_views(catalog, rows),
            "has_more": has_more, "next_cursor": next_cursor, "previous_cursor": previous_cursor,
            "anchor_found": found}


def asset_faces(catalog: Any, asset_id: int) -> dict[str, Any]:
    from photo_search.catalog.errors import ASSET_NOT_FOUND, CatalogError

    if catalog.read_one("SELECT 1 FROM assets WHERE asset_id = ?", (asset_id,)) is None:
        raise CatalogError(ASSET_NOT_FOUND, "the photo does not exist")
    rows = catalog.read_all(
        _SELECT_FACES
        + "WHERE f.asset_id = ? AND "
        + _VISIBLE
        + f" AND ({_NOT_HELD} OR f.spec_revision = '{FACE_DETAIL_SPEC_REVISION}')"
        + " ORDER BY f.face_id LIMIT 201",
        (asset_id, *_VISIBILITY_PARAMETERS),
    )
    selected = rows[:200]
    prefetched = _prefetch_asset_face_views(catalog, selected)
    return {"faces": [_face_view(catalog, row, prefetched) for row in selected], "has_more": len(rows) > 200}
