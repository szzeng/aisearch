"""The frozen ``p2-contracts.v1`` search envelopes, as executable dataclasses.

The architecture §9.5/§10.2 query surface and ADR-0003 §8/§9 are authoritative; this module
does not redefine them. It validates the exact closed shapes they freeze (unknown fields
are refused, ids are non-empty strings, times are UTC epoch milliseconds) and converts
them to and from plain JSON, so the HTTP layer, the service layer and a diagnostic fixture
all speak the same protocol.

Deliberately *shape only*: the envelope never parses a natural language query, never turns
``text`` into conditions and never invents a filter. ``text`` is handed to P2-04's
``build_match`` exactly as the caller wrote it, and every refusal below is a structured
``VALIDATION_ERROR`` (HTTP 422) instead of a Python traceback.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from photo_search.catalog.errors import INVALID_PERSON_FILTER, CatalogError
from photo_search.scheduler.contracts import CONTRACT_VERSION
from photo_search.search.rerank import RERANK_STATES
from photo_search.search.retrieval import (
    DEFAULT_TOP_K,
    MAX_PERSON_IDS,
    MAX_TOP_K,
    PERSON_MATCH_VALUES,
)
from photo_search.search.tokens import VALIDATION_ERROR
from photo_search.taken_time.contract import CaptureRange, parse_capture_range

#: The availability spellings the asset listing and the retrieval scope already accept.
AVAILABILITY_VALUES = ("present", "missing", "any")
#: ADR-0005 §10 / P2-03A: the place states a caller may filter by.
PLACE_STATE_VALUES = ("any", "assigned", "unassigned", "manual_unassigned", "suggested")
#: The per-request page bound. One page is a slice of the session's ordered candidates.
DEFAULT_PAGE_SIZE = 20
MAX_PAGE_SIZE = 100
#: ``state`` of one answered page. ``FILTER_REVISION_CHANGED`` means an authoritative place
#: fact moved while this query ran: the hits are re-verified, but the caller is told that a
#: fresher answer may exist (P2-05 semantics, carried through the protocol unchanged).
RESULT_STATES = ("OK", "FILTER_REVISION_CHANGED")

#: P2-06B explicit relevance feedback. Two stable verdicts only: "relevant" and "not
#: relevant" are what a user can honestly say about one result, and neither hides the asset.
RELEVANCE_VALUES = ("RELEVANT", "NOT_RELEVANT")
#: The audit note is bounded free text; the API and the DDL enforce the same ceiling.
MAX_NOTE_CHARS = 500
#: The two identifier ceilings of the feedback log. The envelope, the pydantic model and the
#: DDL all use the same numbers so a value that fits the protocol always fits storage.
MAX_FEEDBACK_REQUEST_ID_CHARS = 64
MAX_FEEDBACK_SESSION_CHARS = 128
#: One page of the feedback log. It is a plain keyset page over an append-only table.
DEFAULT_FEEDBACK_PAGE_SIZE = 50
MAX_FEEDBACK_PAGE_SIZE = 200

_REQUEST_REQUIRED = ("contract_version", "request_id")
_REQUEST_OPTIONAL = (
    "text",
    "retrieval_mode",
    "profile_id",
    "space_id",
    "image_generation_id",
    "dimension",
    "source_id",
    "availability",
    "place_ids",
    "include_descendants",
    "place_state",
    "person_ids",
    "person_match",
    "capture_from",
    "capture_to_exclusive",
    "media_type", "video_codec", "duration_min_ms", "duration_max_ms", "resolution",
    "top_k",
    "page_size",
    "rerank",
    "search_session_id",
    "cursor",
)
_HIT_FIELDS = (
    "asset_id",
    "rank",
    "score",
    "matched_by",
    "hit_reason",
    "matched_text",
    "semantic_ready",
)
_RESULT_FIELDS = (
    "contract_version",
    "request_id",
    "search_session_id",
    "profile_id",
    "image_generation_id",
    "space_id",
    "dimension",
    "catalog_filter_revision",
    "suggestion_revision",
    "fusion_config",
    "query",
    "filters",
    "hits",
    "page_size",
    "page_offset",
    "next_cursor",
    "has_more",
    "total_candidates",
    "candidates_truncated",
    "channels",
    "pending_semantic",
    "search_projection",
    "rerank_state",
    "reranked",
    "state",
)
#: ADR-0011 §8.1/§8.2: the honesty block is a *sibling* of the frozen result fields and only
#: appears when the request carried at least one capture bound, so it is an optional key
#: rather than a new required one. The frozen fields themselves are untouched.
_RESULT_OPTIONAL = ("taken_time", "retrieval_mode")


def fail(message: str, **details: Any) -> CatalogError:
    """One structured caller-shape refusal (HTTP 422), with no local path in the detail."""
    return CatalogError(
        VALIDATION_ERROR, message, details={key: value for key, value in details.items()}
    )


def _object(value: Any, *, where: str) -> dict[str, Any]:
    if not isinstance(value, Mapping):
        raise fail(f"{where} must be a JSON object", where=where)
    return dict(value)


def _closed(
    payload: Mapping[str, Any],
    *,
    where: str,
    required: Sequence[str],
    optional: Sequence[str] = (),
) -> None:
    """Refuse a missing required field and any field this contract does not define."""
    missing = [name for name in required if name not in payload]
    unexpected = [name for name in payload if name not in required and name not in optional]
    if missing or unexpected:
        raise fail(
            f"{where} does not match the frozen contract shape",
            where=where,
            missing=sorted(missing),
            unexpected=sorted(unexpected),
        )


def _text(value: Any, *, where: str) -> str:
    if not isinstance(value, str) or not value:
        raise fail(f"{where} must be a non-empty string", where=where)
    return value


def _optional_text(value: Any, *, where: str) -> str | None:
    return None if value is None else _text(value, where=where)


def _bounded_text(value: Any, *, where: str, maximum: int) -> str:
    """A non-empty string with an explicit ceiling (never silently truncated)."""
    text = _text(value, where=where)
    if len(text) > int(maximum):
        raise fail(f"{where} must be at most {maximum} characters", where=where)
    return text


def _integer(value: Any, *, where: str, minimum: int = 0, maximum: int | None = None) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise fail(f"{where} must be an integer", where=where)
    number = int(value)
    if number < int(minimum):
        raise fail(f"{where} must be at least {minimum}", where=where)
    if maximum is not None and number > int(maximum):
        raise fail(f"{where} must be at most {maximum}", where=where)
    return number


def _optional_integer(value: Any, *, where: str, minimum: int = 0) -> int | None:
    return None if value is None else _integer(value, where=where, minimum=minimum)


def _boolean(value: Any, *, where: str) -> bool:
    if not isinstance(value, bool):
        raise fail(f"{where} must be a boolean", where=where)
    return value


def _enum(value: Any, allowed: Sequence[str], *, where: str) -> str:
    if value not in allowed:
        raise fail(f"{where} is outside {list(allowed)}", where=where, value=str(value))
    return str(value)


def _integer_list(value: Any, *, where: str) -> tuple[int, ...]:
    if not isinstance(value, Sequence) or isinstance(value, (str, bytes)):
        raise fail(f"{where} must be a JSON array", where=where)
    items: list[int] = []
    for index, item in enumerate(value):
        number = _integer(item, where=f"{where}[{index}]", minimum=1)
        if number not in items:
            items.append(number)
    return tuple(items)


def _person_id_list(value: Any, *, where: str) -> tuple[int, ...]:
    """The raw ``person_ids`` array: shape only, never silently de-duplicated.

    ADR-0009 §2.2 separates two events that look alike. A *repeated raw id* is a caller
    contradicting itself and is refused here, exactly like a non-integer, a boolean or a
    value below 1. Two *different* ids that the catalog has since merged into one person are
    a legitimate condition and are folded later, on the resolved canonical ids.
    """
    if isinstance(value, (str, bytes)) or not isinstance(value, Sequence):
        raise fail(f"{where} must be a JSON array", where=where)
    items: list[int] = []
    for index, item in enumerate(value):
        number = _integer(item, where=f"{where}[{index}]", minimum=1)
        if number in items:
            raise fail(f"{where} must not repeat a person id", where=where, person_id=number)
        items.append(number)
    return tuple(items)


def _number_or_none(value: Any, *, where: str) -> float | None:
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise fail(f"{where} must be a number", where=where)
    return float(value)


@dataclass(frozen=True)
class SearchRequest:
    """One search request: the query, the explicit conditions and the continuation token."""

    request_id: str
    text: str | None = None
    retrieval_mode: str = "combined"
    profile_id: str | None = None
    space_id: str | None = None
    image_generation_id: str | None = None
    dimension: int | None = None
    source_id: int | None = None
    availability: str = "any"
    place_ids: tuple[int, ...] = ()
    include_descendants: bool = True
    place_state: str = "any"
    #: P3-07B (ADR-0009 §2): the additive person condition. ``person_ids`` is the *raw*
    #: caller list - each element >= 1, no repeats, at most :data:`MAX_PERSON_IDS` - and the
    #: canonical/de-duplicated/ascending form is resolved by the service in one read-only
    #: snapshot. An empty tuple means "no person condition", never "a photo without people".
    person_ids: tuple[int, ...] = ()
    person_match: str = "any"
    #: ADR-0011 §6: the optional capture-time range. ``None`` (the default) means "no time
    #: condition"; the two canonical spellings are what the echo and the continuation digest
    #: carry, so two spellings of one interval can never split into two sessions.
    capture_from: str | None = None
    capture_to_exclusive: str | None = None
    media_type: str = "all"
    video_codec: str = "all"
    duration_min_ms: int | None = None
    duration_max_ms: int | None = None
    resolution: str = "all"
    top_k: int = DEFAULT_TOP_K
    page_size: int = DEFAULT_PAGE_SIZE
    #: P2-06B: ask for the optional rerank of the returned candidates. It is additive and
    #: off by default, so a P2-06A caller keeps exactly the P2-05 answer it used to get.
    rerank: bool = False
    search_session_id: str | None = None
    cursor: str | None = None
    contract_version: str = CONTRACT_VERSION

    def validate_retrieval_mode(self, *, image_query: bool = False) -> None:
        """Keep literal retrieval independent of all semantic model bindings."""
        _enum(self.retrieval_mode, ("combined", "text"), where="retrieval_mode")
        if self.retrieval_mode != "text":
            return
        conflicts = [name for name in (
            "profile_id", "space_id", "image_generation_id", "dimension"
        ) if getattr(self, name) is not None]
        if self.rerank:
            conflicts.append("rerank")
        if image_query:
            conflicts.append("image_query")
        if conflicts:
            raise fail(
                "text retrieval cannot use embedding bindings, reranking or an image query",
                field="retrieval_mode", conflicting_fields=conflicts,
            )

    @classmethod
    def from_envelope(cls, payload: Mapping[str, Any]) -> SearchRequest:
        body = _object(payload, where="SearchRequest")
        _closed(
            body,
            where="SearchRequest",
            required=_REQUEST_REQUIRED,
            optional=_REQUEST_OPTIONAL,
        )
        version = _text(body["contract_version"], where="contract_version")
        if version != CONTRACT_VERSION:
            raise fail(
                "the request declares a different contract version",
                contract_version=version,
                expected=CONTRACT_VERSION,
            )
        dimension = _optional_integer(body.get("dimension"), where="dimension", minimum=1)
        person_ids = _person_id_list(body.get("person_ids", ()), where="person_ids")
        if len(person_ids) > MAX_PERSON_IDS:
            # ADR-0009 §2.2: over the frozen ceiling is its own code, with the bound named,
            # so a caller can tell "too many" from "that value is not a person id".
            raise CatalogError(
                INVALID_PERSON_FILTER,
                f"a person filter carries at most {MAX_PERSON_IDS} person ids",
                details={
                    "reason": "person_filter_too_large",
                    "max_person_ids": MAX_PERSON_IDS,
                },
            )
        person_match = _enum(
            body.get("person_match", "any"), PERSON_MATCH_VALUES, where="person_match"
        )
        if person_match == "all" and not person_ids:
            # ``all`` over an empty set would silently widen to "no condition"; ADR-0009
            # §2.2 fixes that input as an explicit refusal instead.
            raise CatalogError(
                INVALID_PERSON_FILTER,
                "person_match all needs at least one person id",
                details={"reason": "person_match_all_requires_ids", "person_match": "all"},
            )
        # ADR-0011 §6.2/§6.3: both capture bounds are parsed and normalized here, so a
        # malformed bound, a timezone suffix, an out-of-range year and a non-ascending
        # interval are the frozen 422 ``INVALID_TIME_RANGE`` (reason + field) - never a
        # Python traceback and never a silently widened query.
        capture = parse_capture_range(
            body.get("capture_from"), body.get("capture_to_exclusive")
        )
        request = cls(
            request_id=_text(body["request_id"], where="request_id"),
            text=_optional_text(body.get("text"), where="text"),
            retrieval_mode=_enum(
                body.get("retrieval_mode", "combined"), ("combined", "text"),
                where="retrieval_mode",
            ),
            profile_id=_optional_text(body.get("profile_id"), where="profile_id"),
            space_id=_optional_text(body.get("space_id"), where="space_id"),
            image_generation_id=_optional_text(
                body.get("image_generation_id"), where="image_generation_id"
            ),
            dimension=dimension,
            source_id=_optional_integer(body.get("source_id"), where="source_id", minimum=1),
            availability=_enum(
                body.get("availability", "any"), AVAILABILITY_VALUES, where="availability"
            ),
            place_ids=_integer_list(body.get("place_ids", ()), where="place_ids"),
            include_descendants=_boolean(
                body.get("include_descendants", True), where="include_descendants"
            ),
            place_state=_enum(
                body.get("place_state", "any"), PLACE_STATE_VALUES, where="place_state"
            ),
            person_ids=person_ids,
            person_match=person_match,
            capture_from=None if capture is None else capture.from_text,
            capture_to_exclusive=None if capture is None else capture.to_text,
            media_type=_enum(body.get("media_type", "all"), ("all", "photo", "video"), where="media_type"),
            video_codec=_enum(body.get("video_codec", "all"), ("all", "h264", "hevc"), where="video_codec"),
            duration_min_ms=_optional_integer(body.get("duration_min_ms"), where="duration_min_ms", minimum=0),
            duration_max_ms=_optional_integer(body.get("duration_max_ms"), where="duration_max_ms", minimum=0),
            resolution=_enum(body.get("resolution", "all"), ("all", "sd", "hd", "fhd", "4k"), where="resolution"),
            top_k=_integer(body.get("top_k", DEFAULT_TOP_K), where="top_k", minimum=1, maximum=MAX_TOP_K),
            page_size=_integer(
                body.get("page_size", DEFAULT_PAGE_SIZE),
                where="page_size",
                minimum=1,
                maximum=MAX_PAGE_SIZE,
            ),
            rerank=_boolean(body.get("rerank", False), where="rerank"),
            search_session_id=_optional_text(
                body.get("search_session_id"), where="search_session_id"
            ),
            cursor=_optional_text(body.get("cursor"), where="cursor"),
            contract_version=version,
        )
        request.validate_retrieval_mode()
        if (request.duration_min_ms is not None and request.duration_max_ms is not None
                and request.duration_min_ms > request.duration_max_ms):
            raise fail("duration minimum exceeds maximum", field="duration_min_ms")
        return request

    def to_envelope(self) -> dict[str, Any]:
        return {
            "contract_version": self.contract_version,
            "request_id": self.request_id,
            "text": self.text,
            "retrieval_mode": self.retrieval_mode,
            "profile_id": self.profile_id,
            "space_id": self.space_id,
            "image_generation_id": self.image_generation_id,
            "dimension": self.dimension,
            "source_id": self.source_id,
            "availability": self.availability,
            "place_ids": list(self.place_ids),
            "include_descendants": self.include_descendants,
            "place_state": self.place_state,
            "person_ids": list(self.person_ids),
            "person_match": self.person_match,
            "capture_from": self.capture_from,
            "capture_to_exclusive": self.capture_to_exclusive,
            "media_type": self.media_type, "video_codec": self.video_codec,
            "duration_min_ms": self.duration_min_ms, "duration_max_ms": self.duration_max_ms,
            "resolution": self.resolution,
            "top_k": self.top_k,
            "page_size": self.page_size,
            "rerank": bool(self.rerank),
            "search_session_id": self.search_session_id,
            "cursor": self.cursor,
        }

    @property
    def capture_range(self) -> CaptureRange | None:
        """The parsed (and normalized) capture condition of this request, if any."""
        if self.capture_from is None and self.capture_to_exclusive is None:
            return None
        return parse_capture_range(self.capture_from, self.capture_to_exclusive)

    @property
    def explicit_binding(self) -> tuple[str, str, int] | None:
        """The explicitly bound ``(space_id, generation_id, dimension)`` triple, or ``None``.

        A partially bound triple is refused here exactly as P2-05 refuses it: the encoder,
        the space, the generation and the dimension are bound together or not at all.
        """
        given = {
            "space_id": self.space_id,
            "image_generation_id": self.image_generation_id,
            "dimension": self.dimension,
        }
        present = [name for name, value in given.items() if value is not None]
        if not present:
            return None
        if len(present) != 3:
            raise fail(
                "the vector channel binds space_id, image_generation_id and dimension together",
                missing=sorted(name for name in given if name not in present),
            )
        return (str(self.space_id), str(self.image_generation_id), int(self.dimension))


@dataclass(frozen=True)
class SearchHit:
    """One row of one page: what the asset is, why it is here and how it was ranked."""

    asset_id: int
    rank: int
    score: float | None
    matched_by: dict[str, int]
    hit_reason: str
    matched_text: tuple[str, ...] = ()
    semantic_ready: bool = False
    match_time_ms: int | None = None
    media_type: str | None = None
    duration_ms: int | None = None

    @classmethod
    def from_envelope(cls, payload: Mapping[str, Any]) -> SearchHit:
        body = _object(payload, where="SearchHit")
        _closed(body, where="SearchHit", required=_HIT_FIELDS,
                optional=("match_time_ms", "media_type", "duration_ms"))
        matched_by = _object(body["matched_by"], where="matched_by")
        return cls(
            asset_id=_integer(body["asset_id"], where="asset_id", minimum=1),
            rank=_integer(body["rank"], where="rank", minimum=1),
            score=_number_or_none(body["score"], where="score"),
            matched_by={
                _text(name, where="matched_by key"): _integer(
                    value, where=f"matched_by[{name}]", minimum=1
                )
                for name, value in matched_by.items()
            },
            hit_reason=_text(body["hit_reason"], where="hit_reason"),
            matched_text=_text_list(body["matched_text"]),
            semantic_ready=_boolean(body["semantic_ready"], where="semantic_ready"),
            match_time_ms=(None if body.get("match_time_ms") is None else
                           _integer(body["match_time_ms"], where="match_time_ms", minimum=0)),
            media_type=_optional_text(body.get("media_type"), where="media_type"),
            duration_ms=(None if body.get("duration_ms") is None else
                         _integer(body["duration_ms"], where="duration_ms", minimum=0)),
        )

    def to_envelope(self) -> dict[str, Any]:
        result = {
            "asset_id": int(self.asset_id),
            "rank": int(self.rank),
            "score": None if self.score is None else float(self.score),
            "matched_by": {str(name): int(rank) for name, rank in self.matched_by.items()},
            "hit_reason": str(self.hit_reason),
            "matched_text": list(self.matched_text),
            "semantic_ready": bool(self.semantic_ready),
        }
        if self.match_time_ms is not None:
            result["match_time_ms"] = int(self.match_time_ms)
        if self.media_type is not None:
            result["media_type"] = self.media_type
        if self.duration_ms is not None:
            result["duration_ms"] = int(self.duration_ms)
        return result


def _text_list(value: Any) -> tuple[str, ...]:
    """A non-empty strings array (``matched_text`` names derived columns, never a path)."""
    if not isinstance(value, Sequence) or isinstance(value, (str, bytes)):
        raise fail("matched_text must be a JSON array", where="matched_text")
    return tuple(_text(item, where=f"matched_text[{index}]") for index, item in enumerate(value))


@dataclass(frozen=True)
class SearchResult:
    """One answered page, bound to the session, profile, generation and filter revision."""

    request_id: str
    search_session_id: str
    profile_id: str | None
    image_generation_id: str | None
    space_id: str | None
    dimension: int | None
    catalog_filter_revision: int
    suggestion_revision: int
    fusion_config: dict[str, Any]
    query: dict[str, Any] | None
    filters: dict[str, Any]
    hits: tuple[SearchHit, ...]
    page_size: int
    page_offset: int
    next_cursor: str | None
    has_more: bool
    total_candidates: int
    candidates_truncated: bool
    channels: dict[str, Any]
    pending_semantic: dict[str, Any] | None
    search_projection: dict[str, Any]
    state: str
    #: P2-06B rerank block. ``rerank_state`` is one of the frozen rerank states and
    #: ``reranked`` carries the candidate-score rows (or ``None`` when nobody asked). The
    #: scores inside it are never added to ``hits[].score``: they are a different kind of
    #: number and the envelope keeps them apart on purpose.
    rerank_state: str = "NOT_REQUESTED"
    reranked: dict[str, Any] | None = None
    #: ADR-0011 §8.1: the honesty block that accompanies a capture-conditioned query. It is
    #: a sibling of the frozen fields (never merged into ``search_projection``) and is present
    #: only when the request really carried a time condition.
    taken_time: dict[str, Any] | None = None
    retrieval_mode: str = "combined"
    contract_version: str = CONTRACT_VERSION

    @classmethod
    def from_envelope(cls, payload: Mapping[str, Any]) -> SearchResult:
        body = _object(payload, where="SearchResult")
        _closed(
            body,
            where="SearchResult",
            required=_RESULT_FIELDS,
            optional=_RESULT_OPTIONAL,
        )
        hits = body["hits"]
        if not isinstance(hits, Sequence) or isinstance(hits, (str, bytes)):
            raise fail("hits must be a JSON array", where="hits")
        version = _text(body["contract_version"], where="contract_version")
        if version != CONTRACT_VERSION:
            raise fail(
                "the result declares a different contract version",
                contract_version=version,
                expected=CONTRACT_VERSION,
            )
        return cls(
            request_id=_text(body["request_id"], where="request_id"),
            search_session_id=_text(body["search_session_id"], where="search_session_id"),
            profile_id=_optional_text(body["profile_id"], where="profile_id"),
            image_generation_id=_optional_text(
                body["image_generation_id"], where="image_generation_id"
            ),
            space_id=_optional_text(body["space_id"], where="space_id"),
            dimension=_optional_integer(body["dimension"], where="dimension", minimum=1),
            catalog_filter_revision=_integer(
                body["catalog_filter_revision"], where="catalog_filter_revision"
            ),
            suggestion_revision=_integer(
                body["suggestion_revision"], where="suggestion_revision"
            ),
            fusion_config=_object(body["fusion_config"], where="fusion_config"),
            query=None
            if body["query"] is None
            else _object(body["query"], where="query"),
            filters=_object(body["filters"], where="filters"),
            hits=tuple(SearchHit.from_envelope(row) for row in hits),
            page_size=_integer(body["page_size"], where="page_size", minimum=1),
            page_offset=_integer(body["page_offset"], where="page_offset"),
            next_cursor=_optional_text(body["next_cursor"], where="next_cursor"),
            has_more=_boolean(body["has_more"], where="has_more"),
            total_candidates=_integer(body["total_candidates"], where="total_candidates"),
            candidates_truncated=_boolean(
                body["candidates_truncated"], where="candidates_truncated"
            ),
            channels=_object(body["channels"], where="channels"),
            pending_semantic=None
            if body["pending_semantic"] is None
            else _object(body["pending_semantic"], where="pending_semantic"),
            search_projection=_object(body["search_projection"], where="search_projection"),
            state=_enum(body["state"], RESULT_STATES, where="state"),
            rerank_state=_enum(body["rerank_state"], RERANK_STATES, where="rerank_state"),
            reranked=None if body["reranked"] is None else _object(body["reranked"], where="reranked"),
            taken_time=None
            if body.get("taken_time") is None
            else _object(body["taken_time"], where="taken_time"),
            retrieval_mode=_enum(
                body.get("retrieval_mode", "combined"), ("combined", "text"),
                where="retrieval_mode",
            ),
            contract_version=version,
        )

    def to_envelope(self) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "contract_version": self.contract_version,
            "request_id": str(self.request_id),
            "retrieval_mode": self.retrieval_mode,
            "search_session_id": str(self.search_session_id),
            "profile_id": self.profile_id,
            "image_generation_id": self.image_generation_id,
            "space_id": self.space_id,
            "dimension": self.dimension,
            "catalog_filter_revision": int(self.catalog_filter_revision),
            "suggestion_revision": int(self.suggestion_revision),
            "fusion_config": dict(self.fusion_config),
            "query": None if self.query is None else dict(self.query),
            "filters": dict(self.filters),
            "hits": [hit.to_envelope() for hit in self.hits],
            "page_size": int(self.page_size),
            "page_offset": int(self.page_offset),
            "next_cursor": self.next_cursor,
            "has_more": bool(self.has_more),
            "total_candidates": int(self.total_candidates),
            "candidates_truncated": bool(self.candidates_truncated),
            "channels": dict(self.channels),
            "pending_semantic": None
            if self.pending_semantic is None
            else dict(self.pending_semantic),
            "search_projection": dict(self.search_projection),
            "rerank_state": str(self.rerank_state),
            "reranked": None if self.reranked is None else dict(self.reranked),
            "state": str(self.state),
        }
        if self.taken_time is not None:
            # Conditional on purpose: ADR-0011 §8.1 publishes this block only for a query
            # that carried at least one capture bound.
            payload["taken_time"] = dict(self.taken_time)
        return payload


# ------------------------------------------------------------------- P2-06B feedback

_FEEDBACK_REQUEST_REQUIRED = (
    "contract_version",
    "request_id",
    "search_session_id",
    "asset_id",
    "rank",
    "relevance",
)
_FEEDBACK_REQUEST_OPTIONAL = ("note",)
_FEEDBACK_FIELDS = (
    "feedback_id",
    "request_id",
    "search_session_id",
    "asset_id",
    "rank",
    "relevance",
    "note",
    "created_at",
)
_FEEDBACK_RESPONSE_FIELDS = ("contract_version", "replayed", "feedback")
_FEEDBACK_PAGE_FIELDS = ("contract_version", "feedback", "limit", "next_cursor", "has_more")


def _note(value: Any) -> str | None:
    """The one free-text field of the feedback log: bounded, never silently truncated."""
    if value is None:
        return None
    if not isinstance(value, str):
        raise fail("note must be a string", where="note")
    if len(value) > MAX_NOTE_CHARS:
        raise fail(f"note must be at most {MAX_NOTE_CHARS} characters", where="note")
    return value


@dataclass(frozen=True)
class FeedbackRequest:
    """One explicit relevance verdict on one result of one search session.

    ``request_id`` is the idempotency key: replaying the same key with the same payload
    returns the recorded verdict, and replaying it with a different payload is a structured
    conflict instead of an overwrite.
    """

    request_id: str
    search_session_id: str
    asset_id: int
    rank: int
    relevance: str
    note: str | None = None
    contract_version: str = CONTRACT_VERSION

    @classmethod
    def from_envelope(cls, payload: Mapping[str, Any]) -> FeedbackRequest:
        body = _object(payload, where="FeedbackRequest")
        _closed(
            body,
            where="FeedbackRequest",
            required=_FEEDBACK_REQUEST_REQUIRED,
            optional=_FEEDBACK_REQUEST_OPTIONAL,
        )
        version = _text(body["contract_version"], where="contract_version")
        if version != CONTRACT_VERSION:
            raise fail(
                "the request declares a different contract version",
                contract_version=version,
                expected=CONTRACT_VERSION,
            )
        return cls(
            request_id=_bounded_text(
                body["request_id"],
                where="request_id",
                maximum=MAX_FEEDBACK_REQUEST_ID_CHARS,
            ),
            search_session_id=_bounded_text(
                body["search_session_id"],
                where="search_session_id",
                maximum=MAX_FEEDBACK_SESSION_CHARS,
            ),
            asset_id=_integer(body["asset_id"], where="asset_id", minimum=1),
            rank=_integer(body["rank"], where="rank", minimum=1),
            relevance=_enum(body["relevance"], RELEVANCE_VALUES, where="relevance"),
            note=_note(body.get("note")),
            contract_version=version,
        )

    def to_envelope(self) -> dict[str, Any]:
        return {
            "contract_version": self.contract_version,
            "request_id": str(self.request_id),
            "search_session_id": str(self.search_session_id),
            "asset_id": int(self.asset_id),
            "rank": int(self.rank),
            "relevance": str(self.relevance),
            "note": self.note,
        }

    def payload_identity(self) -> tuple[Any, ...]:
        """The recorded facts a repeated ``request_id`` has to reproduce exactly."""
        return (
            str(self.search_session_id),
            int(self.asset_id),
            int(self.rank),
            str(self.relevance),
            self.note,
        )


@dataclass(frozen=True)
class FeedbackRecord:
    """One stored verdict. It carries no place, coordinate, path or query text."""

    feedback_id: int
    request_id: str
    search_session_id: str
    asset_id: int
    rank: int
    relevance: str
    note: str | None
    created_at: int

    @classmethod
    def from_row(cls, row: Mapping[str, Any]) -> FeedbackRecord:
        return cls(
            feedback_id=int(row["feedback_id"]),
            request_id=str(row["request_id"]),
            search_session_id=str(row["search_session_id"]),
            asset_id=int(row["asset_id"]),
            rank=int(row["rank"]),
            relevance=str(row["relevance"]),
            note=None if row["note"] is None else str(row["note"]),
            created_at=int(row["created_at"]),
        )

    @classmethod
    def from_envelope(cls, payload: Mapping[str, Any]) -> FeedbackRecord:
        body = _object(payload, where="FeedbackRecord")
        _closed(body, where="FeedbackRecord", required=_FEEDBACK_FIELDS)
        return cls(
            feedback_id=_integer(body["feedback_id"], where="feedback_id", minimum=1),
            request_id=_text(body["request_id"], where="request_id"),
            search_session_id=_text(body["search_session_id"], where="search_session_id"),
            asset_id=_integer(body["asset_id"], where="asset_id", minimum=1),
            rank=_integer(body["rank"], where="rank", minimum=1),
            relevance=_enum(body["relevance"], RELEVANCE_VALUES, where="relevance"),
            note=_note(body["note"]),
            created_at=_integer(body["created_at"], where="created_at"),
        )

    def to_envelope(self) -> dict[str, Any]:
        return {
            "feedback_id": int(self.feedback_id),
            "request_id": str(self.request_id),
            "search_session_id": str(self.search_session_id),
            "asset_id": int(self.asset_id),
            "rank": int(self.rank),
            "relevance": str(self.relevance),
            "note": self.note,
            "created_at": int(self.created_at),
        }


@dataclass(frozen=True)
class FeedbackResponse:
    """The result of one ``POST /search/feedback``: the stored verdict, honestly replayed."""

    feedback: FeedbackRecord
    replayed: bool = False
    contract_version: str = CONTRACT_VERSION

    @classmethod
    def from_envelope(cls, payload: Mapping[str, Any]) -> FeedbackResponse:
        body = _object(payload, where="FeedbackResponse")
        _closed(body, where="FeedbackResponse", required=_FEEDBACK_RESPONSE_FIELDS)
        version = _text(body["contract_version"], where="contract_version")
        if version != CONTRACT_VERSION:
            raise fail(
                "the response declares a different contract version",
                contract_version=version,
                expected=CONTRACT_VERSION,
            )
        return cls(
            feedback=FeedbackRecord.from_envelope(_object(body["feedback"], where="feedback")),
            replayed=_boolean(body["replayed"], where="replayed"),
            contract_version=version,
        )

    def to_envelope(self) -> dict[str, Any]:
        return {
            "contract_version": self.contract_version,
            "replayed": bool(self.replayed),
            "feedback": self.feedback.to_envelope(),
        }


@dataclass(frozen=True)
class FeedbackPage:
    """One read-only keyset page of the feedback log."""

    feedback: tuple[FeedbackRecord, ...]
    limit: int
    next_cursor: str | None = None
    has_more: bool = False
    contract_version: str = CONTRACT_VERSION

    @classmethod
    def from_envelope(cls, payload: Mapping[str, Any]) -> FeedbackPage:
        body = _object(payload, where="FeedbackPage")
        _closed(body, where="FeedbackPage", required=_FEEDBACK_PAGE_FIELDS)
        rows = body["feedback"]
        if not isinstance(rows, Sequence) or isinstance(rows, (str, bytes)):
            raise fail("feedback must be a JSON array", where="feedback")
        version = _text(body["contract_version"], where="contract_version")
        if version != CONTRACT_VERSION:
            raise fail(
                "the page declares a different contract version",
                contract_version=version,
                expected=CONTRACT_VERSION,
            )
        return cls(
            feedback=tuple(FeedbackRecord.from_envelope(row) for row in rows),
            limit=_integer(body["limit"], where="limit", minimum=1),
            next_cursor=_optional_text(body["next_cursor"], where="next_cursor"),
            has_more=_boolean(body["has_more"], where="has_more"),
            contract_version=version,
        )

    def to_envelope(self) -> dict[str, Any]:
        return {
            "contract_version": self.contract_version,
            "feedback": [row.to_envelope() for row in self.feedback],
            "limit": int(self.limit),
            "next_cursor": self.next_cursor,
            "has_more": bool(self.has_more),
        }


__all__ = [
    "AVAILABILITY_VALUES",
    "DEFAULT_FEEDBACK_PAGE_SIZE",
    "DEFAULT_PAGE_SIZE",
    "FeedbackPage",
    "FeedbackRecord",
    "FeedbackRequest",
    "FeedbackResponse",
    "MAX_FEEDBACK_PAGE_SIZE",
    "MAX_NOTE_CHARS",
    "MAX_PAGE_SIZE",
    "PLACE_STATE_VALUES",
    "RELEVANCE_VALUES",
    "RESULT_STATES",
    "SearchHit",
    "SearchRequest",
    "SearchResult",
    "fail",
]
