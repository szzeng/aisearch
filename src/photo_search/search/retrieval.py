"""Authoritative scope, the two recall channels and the pending-projection top-up.

Architecture §9.2 asks for two bounded channels in parallel, §9.3 fixes how they are
constrained, and ADR-0005 §10 fixes the place semantics. The rule this module implements
is the strict one:

* SQLite decides *membership*. The place/source/availability condition is applied as a
  restriction of the channel query, never as a filter on a global Top-K ("禁止全库 Top-K
  后过滤", architecture §9.3 item 4).
* The vector channel only ranks inside the ids whose ``index_entries`` row is CONFIRMED for
  the bound generation, in blocks of :data:`SCOPE_BLOCK_SIZE` (architecture §9.3 item 3,
  the documented "correct but slower" fallback). The per-block top-k merge is exact.
* Assets whose semantic projection is not confirmed yet are reported by
  :func:`pending_projection_page` instead of being silently dropped: a text hit, a
  re-classified asset or a freshly added photo must never disappear because the vector row
  is late (ADR-0005 §10, architecture §7.2).

Nothing here writes: no query moves ``created_at``, re-encodes an image or changes a
``space_id``.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Sequence
from concurrent.futures import CancelledError
from dataclasses import dataclass
from typing import Any

from photo_search.catalog.errors import (
    INVALID_PERSON_FILTER,
    PROCESSOR_MISMATCH,
    SPACE_MISMATCH,
    CatalogError,
)
from photo_search.catalog.image_policy import image_location_sql
from photo_search.catalog.video import media_asset_sql, media_filter_sql
from photo_search.indexing.store import LanceVectorIndex
from photo_search.media.video import POSTER_PROCESSOR_ID
from photo_search.persons.collection_sql import collection_condition
from photo_search.persons.members import MEMBER_PREDICATE
from photo_search.places.filter import place_condition, place_filter_summary
from photo_search.search import query as search_query
from photo_search.search.documents import TEXT_COLUMNS
from photo_search.search.sessions import MAX_SESSION_IDS
from photo_search.search.tokens import VALIDATION_ERROR, MatchQuery
from photo_search.taken_time import contract as time_contract
from photo_search.taken_time import read as time_read

#: Fixed per-channel candidate bound for the personal-trial product (architecture §9.2).
DEFAULT_TOP_K = 5000
#: Hard ceiling of one request's candidate list, shared by the service and the protocol
#: envelope so the two can never disagree about what "too large" means.
MAX_TOP_K = 5000
#: How many authoritative candidates one vector block covers. Every block costs one engine
#: query and each of those scans the generation, so the vector channel costs
#: ``ceil(candidates / block)`` whole-generation scans. P4-01 measured a 300 000-row
#: generation at 92 s per search with a 1 000-row block and 19.8 s with a 5 000-row block
#: (3.6 s once the ``asset_id`` scalar index exists). The merged answer is *identical*
#: either way - :func:`vector_channel` merges the per-block top-k exactly, so every global
#: top-k member is found in its own block's top-k - which is why this bound is an
#: access-path parameter and never a recall parameter.
#: P4-02M then cut each block's *transfer* to ``top_k + 1`` rows (the engine reports
#: ``resolved=False`` when a block's boundary tie group was cut, and exactly that block
#: falls back to the exhaustive one-row-per-candidate call), and P4-02X raised this bound
#: from 5 000 to 15 000: on the frozen 300 000-row fixture the vector channel goes from
#: ~60 to ~20 engine calls while every final ``(asset_id, distance)`` row stays identical
#: (paired service ratio ~0.86 - see docs/reports/P4-02M-bounded-block-size-retest.md).
#: The one cost that grows with this bound is a fallback block, which then materialises
#: that whole block; 15 000 was chosen over the marginally faster 30 000 for exactly that
#: reason (a tie-heavy corpus can only ever hit the fallback path).
SCOPE_BLOCK_SIZE = 15000
#: Safety valve for a runaway scan; an incomplete scan is reported, never hidden.
MAX_VECTOR_BLOCKS = 1000
#: A search session and its authoritative FILTER_ONLY candidate list share one bound. Keep
#: the compatibility name because diagnostics and contract tests import it directly.
AUTHORITY_PAGE_LIMIT = MAX_SESSION_IDS
#: How many "semantic projection still pending" entries the response carries.
TOPUP_LIMIT = 200
#: The availability spellings the asset listing already accepts (P1-04).
AVAILABILITY_VALUES = ("present", "missing", "any")
#: ADR-0009 §2.2: the frozen ceiling of one ``person_ids`` condition. It lives beside the
#: other retrieval bounds so the envelope, the pydantic model and the predicate all quote
#: the same number.
MAX_PERSON_IDS = 100
#: ADR-0009 §2.1: the two spellings of ``person_match``.
PERSON_MATCH_VALUES = ("all", "any")

_VIDEO_VECTOR_CURRENT = (
    "(NOT EXISTS (SELECT 1 FROM asset_video_metadata v WHERE v.asset_id=a.asset_id "
    "AND v.input_revision=a.sha256 AND v.probe_status IN ('READY','UNSUPPORTED')) OR "
    "EXISTS (SELECT 1 FROM asset_video_metadata v JOIN artifacts va ON va.artifact_id=e.artifact_id "
    "WHERE v.asset_id=a.asset_id AND v.input_revision=a.sha256 AND v.probe_status='READY' "
    f"AND v.processor_id='{POSTER_PROCESSOR_ID}' AND va.artifact_revision='embedding.v1:{POSTER_PROCESSOR_ID}'))"
)
_CONFIRMED_CANDIDATES_SQL = (
    "SELECT e.asset_id FROM index_entries AS e JOIN assets AS a ON a.asset_id = e.asset_id "
    "WHERE e.generation_id = ? AND e.space_id = ? AND e.state = 'CONFIRMED' "
    f"AND {_VIDEO_VECTOR_CURRENT} AND ({{scope}}) AND e.asset_id > 0 ORDER BY e.asset_id"
)
_READY_ENTRY_SQL = (
    "EXISTS (SELECT 1 FROM index_entries AS e JOIN index_generations AS g "
    "ON g.generation_id = e.generation_id WHERE e.space_id = ? AND e.asset_id = a.asset_id "
    "AND e.generation_id = ? AND e.state = 'CONFIRMED' AND g.state = 'READY' "
    f"AND {_VIDEO_VECTOR_CURRENT})"
)


@dataclass(frozen=True)
class SearchScope:
    """The authoritative conditions every channel has to respect."""

    source_id: int | None = None
    availability: str = "any"
    place_ids: tuple[int, ...] = ()
    include_descendants: bool = True
    place_state: str = "any"
    #: ADR-0009 §3: the *canonical* person ids of the request, already de-duplicated and
    #: sorted by the caller, plus how they combine. An empty tuple means "no person
    #: condition at all" - it never means "a photo without people".
    person_ids: tuple[int, ...] = ()
    person_match: str = "any"
    #: ADR-0011 §6: the optional capture-time range. It is one more authoritative condition
    #: of the same AND set, applied by every channel, the authoritative page and the pre-page
    #: re-check - and it may only ever match a ``label = capture`` row.
    capture: time_contract.CaptureRange | None = None
    #: P4-PLACE-SEARCH-A: effective personal album membership, resolved from the shared
    #: album reader before retrieval. None means unrestricted; an empty tuple means empty.
    album_asset_ids: tuple[int, ...] | None = None
    #: A single parameterized person-collection scope. None means unrestricted.
    collection_id: int | None = None
    #: Internal, catalog-generated authoritative membership predicate for a selected
    #: place. Unlike ``album_asset_ids`` this keeps large albums out of Python memory.
    album_membership_sql: str | None = None
    album_membership_parameters: tuple[Any, ...] = ()
    additional_condition_sql: str | None = None
    additional_condition_parameters: tuple[Any, ...] = ()
    favorites_only: bool = False
    media_type: str = "all"
    video_codec: str = "all"
    duration_min_ms: int | None = None
    duration_max_ms: int | None = None
    resolution: str = "all"

    @classmethod
    def build(
        cls,
        *,
        source_id: int | None = None,
        availability: str = "any",
        place_ids: Sequence[int] | None = None,
        include_descendants: bool = True,
        place_state: str = "any",
        person_ids: Sequence[int] | None = None,
        person_match: str = "any",
        capture: time_contract.CaptureRange | None = None,
        album_asset_ids: Sequence[int] | None = None,
        collection_id: int | None = None,
        album_membership_sql: str | None = None,
        album_membership_parameters: Sequence[Any] = (),
        additional_condition_sql: str | None = None,
        additional_condition_parameters: Sequence[Any] = (),
        favorites_only: bool = False,
        media_type: str = "all", video_codec: str = "all", duration_min_ms: int | None = None,
        duration_max_ms: int | None = None, resolution: str = "all",
    ) -> SearchScope:
        value = str(availability or "any")
        if value not in AVAILABILITY_VALUES:
            raise CatalogError(
                VALIDATION_ERROR,
                "availability must be present, missing or any",
                details={"availability": value},
            )
        people = tuple(sorted({int(item) for item in (person_ids or ())}))
        mode = str(person_match or "any")
        if mode not in PERSON_MATCH_VALUES:
            raise CatalogError(
                VALIDATION_ERROR,
                "person_match must be all or any",
                details={"person_match": mode},
            )
        if len(people) > MAX_PERSON_IDS:
            raise CatalogError(
                INVALID_PERSON_FILTER,
                f"a person condition carries at most {MAX_PERSON_IDS} person ids",
                details={
                    "reason": "person_filter_too_large",
                    "max_person_ids": MAX_PERSON_IDS,
                },
            )
        if mode == "all" and not people:
            # ``all`` over an empty set would silently widen to "no condition"; ADR-0009
            # §2.2 fixes that input as an explicit refusal instead.
            raise CatalogError(
                INVALID_PERSON_FILTER,
                "person_match all needs at least one person id",
                details={"reason": "person_match_all_requires_ids", "person_match": "all"},
            )
        return cls(
            source_id=None if source_id is None else int(source_id),
            availability=value,
            place_ids=tuple(int(item) for item in (place_ids or ())),
            include_descendants=bool(include_descendants),
            place_state=str(place_state or "any"),
            person_ids=people,
            person_match=mode,
            capture=capture,
            album_asset_ids=(
                None if album_asset_ids is None else tuple(sorted({int(v) for v in album_asset_ids}))
            ),
            collection_id=None if collection_id is None else int(collection_id),
            album_membership_sql=None if album_membership_sql is None else str(album_membership_sql),
            album_membership_parameters=tuple(album_membership_parameters),
            additional_condition_sql=None if additional_condition_sql is None else str(additional_condition_sql),
            additional_condition_parameters=tuple(additional_condition_parameters),
            favorites_only=bool(favorites_only),
            media_type=media_type, video_codec=video_codec, duration_min_ms=duration_min_ms,
            duration_max_ms=duration_max_ms, resolution=resolution,
        )


@dataclass(frozen=True)
class VectorBinding:
    """One explicitly bound generation: the space a query vector is allowed to rank in."""

    generation_id: str
    space_id: str
    dimension: int
    processor_id: str
    state: str
    is_active: bool

    @property
    def semantic_complete(self) -> bool:
        """Whether every asset of this generation is expected to be projected."""
        return self.state == "READY"

    def to_dict(self) -> dict[str, Any]:
        return {
            "generation_id": str(self.generation_id),
            "space_id": str(self.space_id),
            "dimension": int(self.dimension),
            "processor_id": str(self.processor_id),
            "generation_state": str(self.state),
            "is_active": bool(self.is_active),
            "semantic_complete": bool(self.semantic_complete),
        }


def resolve_binding(
    catalog: Any,
    *,
    generation_id: str,
    space_id: str,
    dimension: int,
) -> VectorBinding:
    """Bind one query to a generation, or refuse it structurally.

    A missing or retired generation and a space/dimension that does not match are
    structured refusals: the caller never gets a silently different space (ADR-0003 §8).
    """
    row = catalog.read_one(
        "SELECT * FROM index_generations WHERE generation_id = ?", (str(generation_id),)
    )
    if row is None:
        raise CatalogError(
            PROCESSOR_MISMATCH,
            "the bound index generation does not exist",
            details={"generation_id": str(generation_id), "reason": "GENERATION_NOT_FOUND"},
        )
    if str(row["space_id"]) != str(space_id):
        raise CatalogError(
            SPACE_MISMATCH,
            "the bound generation holds a different embedding space",
            details={
                "generation_id": str(generation_id),
                "requested_space_id": str(space_id),
                "generation_space_id": str(row["space_id"]),
            },
        )
    if int(row["dimension"]) != int(dimension):
        raise CatalogError(
            SPACE_MISMATCH,
            "the bound generation has a different dimension",
            details={
                "generation_id": str(generation_id),
                "requested_dimension": int(dimension),
                "generation_dimension": int(row["dimension"]),
            },
        )
    state = str(row["state"])
    if state == "RETIRED":
        raise CatalogError(
            PROCESSOR_MISMATCH,
            "a retired index generation is not served",
            details={"generation_id": str(generation_id), "reason": "GENERATION_RETIRED"},
        )
    return VectorBinding(
        generation_id=str(row["generation_id"]),
        space_id=str(row["space_id"]),
        dimension=int(row["dimension"]),
        processor_id=str(row["processor_id"]),
        state=state,
        is_active=bool(row["is_active"]),
    )


def scope_condition(
    connection: sqlite3.Connection,
    scope: SearchScope,
    *,
    alias: str = "a",
    bounded_candidates: bool = False,
) -> tuple[str, list[Any]]:
    """One SQL predicate over ``<alias>.asset_id`` plus its bound parameters.

    ``bounded_candidates`` is only for rechecking an explicit, small asset-ID list.
    Recall and whole-library counts retain the set-based access path by default.
    """
    conditions: list[str] = []
    parameters: list[Any] = []
    if scope.album_asset_ids is not None:
        if not scope.album_asset_ids:
            conditions.append("0")
        else:
            placeholders = ", ".join("?" for _ in scope.album_asset_ids)
            conditions.append(f"{alias}.asset_id IN ({placeholders})")
            parameters.extend(scope.album_asset_ids)
    if scope.album_membership_sql is not None:
        conditions.append(f"({scope.album_membership_sql})")
        parameters.extend(scope.album_membership_parameters)
    if scope.additional_condition_sql is not None:
        if "timeline_video_time_valid" in scope.additional_condition_sql:
            time_read.install_video_time_validator(connection)
        conditions.append(f"({scope.additional_condition_sql})")
        parameters.extend(scope.additional_condition_parameters)
    if scope.collection_id is not None:
        collection_sql, collection_parameters = collection_condition(
            scope.collection_id, alias=alias, bounded_candidates=bounded_candidates
        )
        conditions.append(collection_sql)
        parameters.extend(collection_parameters)
    if scope.favorites_only:
        if bounded_candidates:
            conditions.append(
                "EXISTS (SELECT 1 FROM asset_favorites AS favorite "
                f"WHERE favorite.asset_id = {alias}.asset_id)"
            )
        else:
            conditions.append(
                f"{alias}.asset_id IN (SELECT favorite.asset_id FROM asset_favorites AS favorite)"
            )
    if scope.source_id is not None:
        # Set membership instead of a correlated ``EXISTS``: P4-01B measured the correlated
        # form at 19.4 s for ONE block of a 20 000-row generation (and >60 s at 300 000),
        # because SQLite drove the sub-query from ``source_id`` and re-scanned every
        # location of that source per asset. Both forms select exactly the assets that have
        # a location in that source, and ``file_locations.asset_id`` may be NULL, which
        # ``IN`` treats the same way ``EXISTS ... = `` does (a NULL never matches).
        if bounded_candidates:
            # Force an asset probe: selecting source_id first would rescan a potentially
            # large source for every candidate, even when rechecking only one page.
            conditions.append(
                "EXISTS (SELECT 1 FROM file_locations AS l INDEXED BY idx_file_locations_asset "
                f"WHERE l.asset_id = {alias}.asset_id AND l.source_id = ?)"
            )
        else:
            conditions.append(
                f"{alias}.asset_id IN (SELECT l.asset_id FROM file_locations AS l "
                "WHERE l.source_id = ?)"
            )
        parameters.append(int(scope.source_id))
    # A removed source leaves valid catalog history but can no longer contribute
    # a search hit. Registered missing positions retain their availability filters.
    photo_sql, photo_parameters = media_asset_sql(
        source_id=scope.source_id, asset_alias=alias,
        require_location=True,
    )
    conditions.append(photo_sql)
    parameters.extend(photo_parameters)
    try:
        media_sql, media_parameters = media_filter_sql(
            asset_alias=alias, media_type=scope.media_type, codec=scope.video_codec,
            duration_min_ms=scope.duration_min_ms, duration_max_ms=scope.duration_max_ms,
            resolution=scope.resolution,
        )
    except ValueError as error:
        raise CatalogError(VALIDATION_ERROR, str(error)) from error
    if media_sql != "1":
        conditions.append(media_sql)
        parameters.extend(media_parameters)
    if scope.availability == "present":
        conditions.append(
            "EXISTS (SELECT 1 FROM file_locations AS l WHERE l.asset_id = "
            f"{alias}.asset_id AND l.availability = 'PRESENT')"
        )
    elif scope.availability == "missing":
        conditions.append(
            "NOT EXISTS (SELECT 1 FROM file_locations AS l WHERE l.asset_id = "
            f"{alias}.asset_id AND l.availability = 'PRESENT')"
        )
    person_sql, person_parameters = person_condition(
        scope, alias=alias, bounded_candidates=bounded_candidates
    )
    if person_sql != "1":
        conditions.append(person_sql)
        parameters.extend(person_parameters)
    capture_sql, capture_parameters = capture_condition(connection, scope, alias=alias)
    if capture_sql != "1":
        conditions.append(capture_sql)
        parameters.extend(capture_parameters)
    place_sql, place_parameters = place_condition(
        connection,
        place_ids=scope.place_ids,
        include_descendants=scope.include_descendants,
        place_state=scope.place_state,
        alias=alias,
    )
    if place_sql != "1":
        conditions.append(place_sql)
        parameters.extend(place_parameters)
    return (" AND ".join(conditions) if conditions else "1"), parameters


def capture_condition(
    connection: sqlite3.Connection, scope: SearchScope, *, alias: str = "a"
) -> tuple[str, list[Any]]:
    """ADR-0011 §6.4: the half-open capture range over ``<alias>.asset_id``.

    The condition is the *authoritative* SQLite predicate of a time query, never a filter on
    a ranked list: it is pushed into the text channel's MATCH, the vector channel's candidate
    walk and the authoritative page alike. The fragment itself is
    ``taken_time.read.capture_predicate`` - the very same one ``GET /api/v1/assets`` applies -
    so the listing and the search can never drift into two interpretations.
    """
    return time_read.capture_predicate(connection, scope.capture, alias=alias)


def person_condition(
    scope: SearchScope, *, alias: str = "a", bounded_candidates: bool = False
) -> tuple[str, list[Any]]:
    """ADR-0009 §3: the photo-level person predicate over ``<alias>.asset_id``.

    A photo belongs to a person exactly when it has at least one *effective member face* of
    that person, so the fragment reused here is ``persons/members.py``'s single
    ``MEMBER_PREDICATE`` - the same one ``GET /api/v1/persons/{id}`` counts with. There is no
    second copy of "which face counts as assigned" in the retrieval layer.

    ``any`` is one sub-query over the requested people; ``all`` is one sub-query per person,
    ANDed. Both are authoritative SQLite predicates that every channel and the pre-page
    re-check apply, never a derived projection.

    They are written as ``asset_id IN (SELECT f.asset_id ...)`` rather than as a correlated
    ``EXISTS``: P4-01B measured the correlated form at 143 s for ONE block of a 20 000-row
    generation (and >60 s at 300 000), because SQLite drove it from ``person_id`` and
    re-scanned that person's faces per asset. The selected photo set is identical - a photo
    matches exactly when it has at least one effective member face of that person - and
    ``faces.asset_id`` is ``NOT NULL``, so ``IN`` and ``EXISTS`` cannot disagree.
    A bounded result recheck instead pins the asset-first indexes and join order; it
    never materialises a person's whole photo set just to validate a page of IDs.
    """
    if not scope.person_ids:
        return "1", []

    def exists(person_parameter: str) -> str:
        if bounded_candidates:
            # The caller restricts outer assets to a small ID list. Probe their faces
            # first, then the unique effective link, rather than materialising all
            # photographs of the requested people again for every result page.
            return (
                "EXISTS (SELECT 1 FROM faces AS f INDEXED BY idx_faces_asset "
                "CROSS JOIN face_person_links AS l INDEXED BY ux_face_person_links_effective "
                f"WHERE f.asset_id = {alias}.asset_id AND l.face_id = f.face_id AND "
                f"l.person_id {person_parameter} AND {MEMBER_PREDICATE})"
            )
        return (
            f"{alias}.asset_id IN (SELECT f.asset_id FROM face_person_links AS l "
            "JOIN faces AS f ON f.face_id = l.face_id WHERE "
            f"l.person_id {person_parameter} AND {MEMBER_PREDICATE})"
        )

    if scope.person_match == "all":
        return (
            " AND ".join(exists("= ?") for _ in scope.person_ids),
            [int(person_id) for person_id in scope.person_ids],
        )
    placeholders = ", ".join("?" for _ in scope.person_ids)
    return exists(f"IN ({placeholders})"), [int(person_id) for person_id in scope.person_ids]


def scope_view(connection: sqlite3.Connection, scope: SearchScope) -> dict[str, Any]:
    """The echo of the applied conditions, including the two revisions they bind."""
    summary = place_filter_summary(
        connection,
        place_ids=scope.place_ids,
        include_descendants=scope.include_descendants,
        place_state=scope.place_state,
    )
    return {
        "source_id": scope.source_id,
        "availability": scope.availability,
        "place_ids": summary["place_ids"],
        "include_descendants": summary["include_descendants"],
        "place_state": summary["place_state"],
        "expanded_place_ids": summary["expanded_place_ids"],
        "catalog_filter_revision": summary["catalog_filter_revision"],
        "suggestion_revision": summary["suggestion_revision"],
        # ADR-0009 §7.1: the two person keys are always present; without a person condition
        # they are ``[]``/``"any"``. The ids echoed are the canonical, ascending ones.
        "person_ids": [int(value) for value in scope.person_ids],
        "person_match": str(scope.person_match),
        # ADR-0011 §8.1/§6.3: the two capture keys are always present too, as the normalized
        # fixed-width wall-clock spelling or ``null`` when no condition was given.
        **time_contract.capture_echo(scope.capture),
    }


def authoritative_page(
    catalog: Any, scope: SearchScope, *, limit: int = AUTHORITY_PAGE_LIMIT, include_ids: bool = True,
) -> dict[str, Any]:
    """The bounded authoritative candidate list, in ``asset_id`` order.

    Pure filters use this list as their answer. Ranked sessions may omit the IDs and
    retain only the exact count and the metadata of the bounded page.
    """
    where, parameters = scope_condition(catalog.connection, scope)
    if scope == SearchScope():
        # Group qualifying positions once for the unfiltered count. A registered
        # duplicate of the same asset must contribute exactly one hit.
        image_sql = f"({image_location_sql('count_location')} OR LOWER(SUBSTR(count_location.relative_path,-4))='.mp4')"
        count_sql = (
            "SELECT COUNT(DISTINCT count_location.asset_id) AS value "
            f"FROM file_locations AS count_location WHERE {image_sql}"
        )
    else:
        count_sql = f"SELECT COUNT(*) AS value FROM assets AS a WHERE {where}"
    total = int(catalog.read_one(count_sql, tuple(parameters))["value"])
    # Ranked sessions expose the page size but recheck their own fused IDs separately.
    limit = int(limit)
    count = min(total, limit) if limit >= 0 else total
    page = {}
    if include_ids:
        rows = catalog.read_all(
            f"SELECT a.asset_id FROM assets AS a WHERE {where} ORDER BY a.asset_id LIMIT ?",
            (*parameters, limit),
        )
        page["asset_ids"] = [int(row["asset_id"]) for row in rows]
        count = len(rows)
    return {
        **page,
        "count": count,
        "total": total,
        "limit": limit,
        "truncated": total > count,
        "order": "asset_id",
    }


def fts_channel(
    catalog: Any, match: MatchQuery, scope: SearchScope, *, top_k: int = DEFAULT_TOP_K
) -> list[dict[str, Any]]:
    """The text channel: one bounded MATCH, restricted by the authoritative predicate.

    The predicate is pushed into the same statement, so the FTS ranking only ever sees
    authoritative rows; ``bm25()`` is rank evidence and is never mixed with a vector
    distance.
    """
    where, parameters = scope_condition(catalog.connection, scope)
    sql = (
        "SELECT search_documents_fts.rowid AS asset_id, "
        "bm25(search_documents_fts) AS score FROM search_documents_fts "
        "JOIN assets AS a ON a.asset_id = search_documents_fts.rowid "
        f"WHERE search_documents_fts MATCH ? AND ({where}) "
        "ORDER BY score, asset_id LIMIT ?"
    )
    rows = catalog.read_all(sql, (match.expression, *parameters, int(top_k)))
    return [
        {"asset_id": int(row["asset_id"]), "score": float(row["score"])} for row in rows
    ]


def text_column_matches(
    catalog: Any, match: MatchQuery, asset_ids: Sequence[int]
) -> dict[int, list[str]]:
    """Report every column contributing to an actual full-query match.

    A query may match its terms across columns (for example a file name and OCR).
    Require the full query globally, then look for any of its operands in each column;
    quoted phrases remain indivisible operands. SQLite evaluates both using the same
    FTS index as retrieval, without re-tokenising large OCR documents in Python.
    """
    ids = sorted({int(value) for value in asset_ids})
    if not ids:
        return {}
    placeholders = ", ".join("?" for _ in ids)
    hits: dict[int, list[str]] = {}
    operands = " OR ".join(term.render() for term in match.terms)
    for column in TEXT_COLUMNS:
        expression = f"({match.expression}) AND ({{{column}}} : ({operands}))"
        rows = catalog.read_all(
            "SELECT rowid AS asset_id FROM search_documents_fts "
            # Unary + preserves integer rowid membership but disqualifies an FTS
            # rowid lookup plan: otherwise SQLite may restart MATCH for every ID.
            # Scan the matching posting list once, then restrict to the requested IDs.
            f"WHERE search_documents_fts MATCH ? AND +rowid IN ({placeholders})",
            (expression, *ids),
        )
        for row in rows:
            hits.setdefault(int(row["asset_id"]), []).append(column)
    return {asset_id: sorted(columns) for asset_id, columns in hits.items()}



def _confirmed_candidate_cursor(
    catalog: Any, binding: VectorBinding, where: str, parameters: Sequence[Any]
) -> sqlite3.Cursor:
    """Open one authoritative stream; complex IN members are evaluated only once.

    The statement's read snapshot lasts until the cursor is exhausted/closed. No
    explicit transaction is opened or committed, and the service's final live
    membership/revision checks still run after the cursor has closed.
    """
    return catalog.connection.execute(
        _CONFIRMED_CANDIDATES_SQL.format(scope=where),
        (binding.generation_id, binding.space_id, *parameters),
    )


def check_search_cancelled(catalog: Any) -> None:
    """Cooperate with the HTTP worker between non-interruptible model/index calls."""
    event = getattr(catalog, "_catalog_cancel_event", None)
    if event is not None and event.is_set():
        raise CancelledError()


def _confirmed_candidate_batch(cursor: sqlite3.Cursor, size: int) -> list[sqlite3.Row]:
    """Fetch one bounded block; kept separate so diagnostics include actual SQL work."""
    return cursor.fetchmany(size)


def vector_channel(
    catalog: Any,
    *,
    index: LanceVectorIndex,
    binding: VectorBinding,
    query_vector: Sequence[float],
    scope: SearchScope,
    top_k: int = DEFAULT_TOP_K,
    block_size: int = SCOPE_BLOCK_SIZE,
    max_blocks: int = MAX_VECTOR_BLOCKS,
) -> dict[str, Any]:
    """The image-text channel: top-k inside the *confirmed* authoritative candidates.

    The candidate stream is one ordered cursor over ``index_entries`` (CONFIRMED) joined with
    the authority, so the merge of the per-block top-k is exactly the global top-k of that
    candidate set - no global Top-K is ever fetched and then filtered.
    """
    if int(block_size) < 1:
        # sqlite3.fetchmany(0/-1) may fetch all rows; never let an invalid diagnostic
        # override silently turn the bounded candidate stream into an unbounded list.
        raise ValueError("block_size must be positive")
    where, parameters = scope_condition(catalog.connection, scope)
    merged: dict[int, dict[str, Any]] = {}
    blocks = scanned = 0
    truncated = False
    cursor = _confirmed_candidate_cursor(catalog, binding, where, parameters)
    try:
        while True:
            check_search_cancelled(catalog)
            rows = _confirmed_candidate_batch(cursor, int(block_size))
            ids = [int(row["asset_id"]) for row in rows]
            if not ids:
                break
            blocks += 1
            scanned += len(ids)
            # P4-02M: one bounded call per block - the engine returns its ``top_k + 1`` nearest
            # candidates and reports whether that answer is already complete for the caller's
            # ``(distance, asset_id)`` order. Only a block whose boundary tie group was cut falls
            # back to the exhaustive one-row-per-candidate call, so the merged result is exactly
            # the exhaustive path's while a resolved block transfers ``top_k + 1`` rows instead of
            # one row per candidate id.
            # The bounded access path is an *optimization*, not a new contract: a substitute index
            # that offers only the exhaustive ``search_candidates`` (the A3 contract test's stub,
            # diagnostics) keeps working and produces byte-identical rows, because the exhaustive
            # call *is* the documented behaviour. Only a resolved bounded answer is trusted.
            bounded = getattr(index, "search_candidates_bounded", None)
            hits: list[dict[str, Any]]
            if bounded is None:
                hits = index.search_candidates(
                    generation_id=binding.generation_id,
                    dimension=binding.dimension,
                    query_vector=query_vector,
                    asset_ids=ids,
                    limit=int(top_k),
                    space_id=binding.space_id,
                )
            else:
                hits, resolved = bounded(
                    generation_id=binding.generation_id,
                    dimension=binding.dimension,
                    query_vector=query_vector,
                    asset_ids=ids,
                    top_k=int(top_k),
                    space_id=binding.space_id,
                )
                if not resolved:
                    check_search_cancelled(catalog)
                    hits = index.search_candidates(
                        generation_id=binding.generation_id,
                        dimension=binding.dimension,
                        query_vector=query_vector,
                        asset_ids=ids,
                        limit=int(top_k),
                        space_id=binding.space_id,
                    )
            check_search_cancelled(catalog)
            for row in hits:
                merged[int(row["asset_id"])] = row
            # Candidate ids are unique across the streamed blocks. Once a row falls below
            # the best K of the blocks already seen, future blocks cannot promote it.
            # Retain that exact prefix instead of accumulating K rows for every block.
            # The secondary asset-id order is essential when distances tie.
            if len(merged) > int(top_k):
                best = sorted(
                    merged.values(), key=lambda item: (item["distance"], item["asset_id"])
                )[: int(top_k)]
                merged = {int(item["asset_id"]): item for item in best}
            if len(ids) < int(block_size):
                break
            if blocks >= int(max_blocks):
                truncated = True
                break
    finally:
        cursor.close()
    ranked = sorted(merged.values(), key=lambda item: (item["distance"], item["asset_id"]))
    return {
        "hits": ranked[: int(top_k)],
        "blocks": blocks,
        "scanned_assets": scanned,
        "truncated": truncated,
    }


def pending_projection_page(
    catalog: Any,
    *,
    binding: VectorBinding,
    scope: SearchScope,
    match: MatchQuery | None = None,
    limit: int = TOPUP_LIMIT,
) -> dict[str, Any]:
    """Authoritative candidates whose semantic projection is not confirmed yet.

    ADR-0005 §10: "只过滤旧结果只能移除失效命中，不能补回刚归类、刚改名或刚改父级的
    资产". This page is the opposite direction - it names the assets the vector channel
    cannot represent yet, so a text hit or a fresh classification is never lost just
    because its vector row is late, and a caller can say "语义索引仍在追赶".
    """
    where, parameters = scope_condition(catalog.connection, scope)
    conditions = [f"({where})", "NOT " + _READY_ENTRY_SQL]
    # The two SELECT-list sub-queries bind first, then the WHERE clause in text order.
    select_parameters: list[Any] = [
        binding.space_id,
        binding.generation_id,
        binding.space_id,
        binding.generation_id,
    ]
    where_parameters: list[Any] = [*parameters, binding.space_id, binding.generation_id]
    if match is not None:
        text_sql, text_parameters = search_query.text_condition(match, alias="a")
        conditions.append(text_sql)
        where_parameters.extend(text_parameters)
    sql = (
        "SELECT a.asset_id, "
        "(SELECT e.state FROM index_entries AS e WHERE e.space_id = ? AND "
        "e.asset_id = a.asset_id AND e.generation_id = ?) AS entry_state, "
        "(SELECT COUNT(*) FROM index_outbox AS o WHERE o.space_id = ? AND "
        "o.asset_id = a.asset_id AND o.generation_id = ? AND o.state <> 'CONFIRMED') "
        "AS pending_events "
        "FROM assets AS a "
        f"WHERE {' AND '.join(conditions)} ORDER BY a.asset_id LIMIT ?"
    )
    rows = catalog.read_all(sql, (*select_parameters, *where_parameters, int(limit) + 1))
    truncated = len(rows) > int(limit)
    entries = [
        {
            "asset_id": int(row["asset_id"]),
            "entry_state": row["entry_state"],
            "pending_events": int(row["pending_events"]),
            "generation_state": binding.state,
            "semantic_ready": False,
        }
        for row in rows[: int(limit)]
    ]
    return {
        "entries": entries,
        "count": len(entries),
        "limit": int(limit),
        "truncated": truncated,
        "generation_id": binding.generation_id,
        "generation_state": binding.state,
        "reason": (
            "GENERATION_NOT_READY" if not binding.semantic_complete else "ENTRY_NOT_CONFIRMED"
        ),
    }
