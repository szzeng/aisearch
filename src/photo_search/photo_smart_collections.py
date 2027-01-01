"""Dynamic smart photo collections and their bounded, rebuildable ranked snapshots."""

from __future__ import annotations

import base64
import binascii
import hashlib
import json
import logging
import secrets
import threading
import unicodedata
from concurrent.futures import Future, ThreadPoolExecutor, wait
from typing import Any

from photo_search.api.errors import INVALID_CURSOR, VALIDATION_ERROR, ApiError
from photo_search.runtime.resource_lifecycle import close_owned_resource

logger = logging.getLogger("photo_search.photo_smart_collections")

MAX_NAME = 80
MAX_CANDIDATES = 5000
MAX_PAGE = 50
SMART_REFRESH_LEASE_MS = 600_000
SMART_REFRESH_QUEUE_LIMIT = 3
SMART_REFRESH_HEARTBEAT_SECONDS = 60
SMART_RANKING_CONTRACT_VERSION = "photo-search-ranking-v1"
SMART_QUERY_PLANNING_VERSION = "unified-query-plan-v1"
SMART_STRONG_MATCH_POLICY_VERSION = "photo-smart-strong-match-v1"
STRONG_MATCH_REBUILD_REQUIRED = "STRONG_MATCH_REBUILD_REQUIRED"


def _fail(message: str, *, status: int = 422, code: str = VALIDATION_ERROR) -> ApiError:
    return ApiError(code, message, status=status)


def _name(value: Any) -> tuple[str, str]:
    if not isinstance(value, str):
        raise _fail("合集名称必须是文本")
    display = unicodedata.normalize("NFC", " ".join(value.split()))
    if not display or len(display) > MAX_NAME:
        raise _fail("合集名称不能为空且最多 80 个字符")
    return display, "nfc1:" + display.casefold()


def _cursor_encode(prefix: str, binding: list[Any], position: Any) -> str:
    raw = json.dumps([prefix, *binding, position], separators=(",", ":")).encode()
    return base64.urlsafe_b64encode(raw).decode().rstrip("=")


def _cursor_decode(token: str | None, prefix: str, binding: list[Any]) -> Any:
    if token is None:
        return None
    try:
        if len(token) > 2048:
            raise ValueError
        value = json.loads(base64.urlsafe_b64decode(token + "=" * (-len(token) % 4)))
        if not isinstance(value, list) or value[:-1] != [prefix, *binding]:
            raise ValueError
        return value[-1]
    except (ValueError, TypeError, UnicodeError, binascii.Error) as error:
        raise _fail("智能合集内容已变化，请刷新", status=409, code=INVALID_CURSOR) from error


def rule_from_search(source: dict[str, Any]) -> dict[str, Any]:
    """Freeze only server-registered, Pydantic-validated search fields as the rule."""
    from photo_search.api.models import PlaceAwareSearchRequestModel

    submitted = source.get("payload")
    confirmed = source.get("confirmed_execution")
    if not isinstance(submitted, dict) or not isinstance(confirmed, dict):
        raise _fail("无法恢复服务端确认的搜索规则，请重新搜索后保存", code="PHOTO_SMART_RULE_UNRECOVERABLE")
    payload = PlaceAwareSearchRequestModel.model_validate(submitted)
    if payload.tag_filter is not None and not payload.tag_filter.fingerprint:
        raise _fail("标签条件缺少已确认版本，请重新搜索", code="PHOTO_SMART_RULE_UNRECOVERABLE")
    tag_filter = payload.tag_filter
    execution_mode = confirmed.get("mode")
    retrieval_mode = confirmed.get("retrieval_mode")
    confirmed_plan = confirmed.get("intent_plan")
    confirmed_query = confirmed.get("content_query")
    if execution_mode == "all_filter_matches":
        kind, query = "FILTER", None
    elif execution_mode == "ranked_candidates" and retrieval_mode == "text":
        # The text endpoint searches original_query even when the submitted payload
        # leaves both `text` and `content_query` empty.
        query = payload.original_query.strip()
        if not query:
            raise _fail("文字搜索缺少可恢复的原始查询，不能保存智能合集", code="PHOTO_SMART_RULE_UNRECOVERABLE")
        kind = "TEXT"
    elif execution_mode == "ranked_candidates" and retrieval_mode == "combined":
        query = str(confirmed_query or (confirmed_plan or {}).get("content_query") or "").strip()
        if not query:
            raise _fail("综合搜索缺少服务端确认的内容查询，不能保存智能合集", code="PHOTO_SMART_RULE_UNRECOVERABLE")
        kind = "COMBINED"
    else:
        raise _fail("搜索执行路径无法恢复，请重新搜索后保存", code="PHOTO_SMART_RULE_UNRECOVERABLE")

    values = payload.model_dump(exclude={"request_id", "search_session_id", "cursor", "tag_filter"})
    if retrieval_mode == "combined":
        if confirmed_plan is not None:
            if not isinstance(confirmed_plan, dict):
                raise _fail("服务端确认的搜索计划无效，不能保存智能合集", code="PHOTO_SMART_RULE_UNRECOVERABLE")
            values["intent_plan"] = confirmed_plan
        elif kind == "COMBINED":
            # A ranked combined query without a frozen structured plan cannot be
            # replayed safely. Do not fall back to parsing original_query later.
            raise _fail("综合搜索缺少已确认计划，不能保存智能合集", code="PHOTO_SMART_RULE_UNRECOVERABLE")
    if query is not None:
        values["content_query"] = query
        if retrieval_mode == "text":
            values["text"] = query
    values["request_id"] = "photo-smart-frozen-rule"
    payload = PlaceAwareSearchRequestModel.model_validate(values)
    values = payload.model_dump(exclude={"request_id", "search_session_id", "cursor", "tag_filter"})
    # Keep only the normalized stable scope, never the source session fingerprint.
    if tag_filter is not None:
        values["tag_filter"] = tag_filter.model_dump(exclude={"fingerprint"})
    # Re-evaluation always follows the confirmed structured request, never a browser SQL fragment.
    return {
        "version": 1,
        "execution_kind": kind,
        "request": values,
        "display_query": payload.original_query,
        "content_query": query,
        "confirmed_execution_mode": execution_mode,
        "confirmed_scope": source.get("search_scope"),
        "confirmed_place_scope": source.get("place_scope"),
        "confirmed_person_scope": source.get("collection_scope"),
        "confirmed_filter_revision": source.get("catalog_filter_revision"),
        "confirmed_suggestion_revision": source.get("suggestion_revision"),
        "confirmed_favorites_revision": source.get("favorites_revision"),
        "search_binding": source.get("search_binding"),
    }


def _rule_hash(rule: dict[str, Any]) -> tuple[str, str]:
    raw = json.dumps(rule, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return raw, hashlib.sha256(raw.encode()).hexdigest()


def _directory_revision(connection: Any) -> int:
    row = connection.execute(
        "SELECT value FROM metadata WHERE key='photo_smart_collections_revision'"
    ).fetchone()
    if row is None:
        raise _fail("智能合集目录版本缺失", status=500)
    return int(row[0])


def strong_match_policy_identity(rule: dict[str, Any]) -> str | None:
    """Identity of the existing model-bound cutoff used by COMBINED caches."""
    if str(rule.get("execution_kind") or "") != "COMBINED":
        return None
    binding = rule.get("search_binding")
    if not isinstance(binding, dict):
        return None
    space_id = binding.get("space_id")
    from photo_search.search.service import strong_match_max_distance

    threshold = strong_match_max_distance(space_id)
    if threshold is None:
        return None
    return f"{SMART_STRONG_MATCH_POLICY_VERSION}:{space_id}:{float(threshold):.12g}"


def select_strong_match_candidates(session: Any) -> list[int]:
    """Validate same-search vector-distance evidence and retain fused order."""
    evidence = (getattr(session, "extra", None) or {}).get("strong_match_evidence")
    if not isinstance(evidence, dict):
        raise _fail("高度匹配距离证据不可用，请重新搜索", status=409,
                    code="PHOTO_SMART_MATCH_EVIDENCE_UNAVAILABLE")
    from photo_search.search.service import strong_match_max_distance

    threshold = strong_match_max_distance(getattr(session, "space_id", None))
    try:
        evidence_threshold = float(evidence.get("threshold", -1))
    except (TypeError, ValueError):
        evidence_threshold = -1.0
    if (
        threshold is None
        or evidence.get("session_id") != getattr(session, "session_id", None)
        or evidence.get("profile_id") != getattr(session, "profile_id", None)
        or evidence.get("generation_id") != getattr(session, "image_generation_id", None)
        or evidence.get("space_id") != getattr(session, "space_id", None)
        or evidence.get("dimension") != getattr(session, "dimension", None)
        or evidence_threshold != float(threshold)
    ):
        raise _fail("高度匹配模型身份或阈值证据已变化，请重新搜索", status=409,
                    code="PHOTO_SMART_MATCH_EVIDENCE_UNAVAILABLE")
    try:
        matches = {int(asset_id) for asset_id in evidence.get("asset_ids", [])}
    except (TypeError, ValueError) as error:
        raise _fail("高度匹配距离证据无效，请重新搜索", status=409,
                    code="PHOTO_SMART_MATCH_EVIDENCE_UNAVAILABLE") from error
    if len(matches) > MAX_CANDIDATES or len(session.entries) > MAX_CANDIDATES:
        raise _fail("高度匹配候选超过 5000 上限", status=409,
                    code="PHOTO_SMART_MATCH_EVIDENCE_UNAVAILABLE")
    return [int(entry.asset_id) for entry in session.entries if int(entry.asset_id) in matches]


def dependency_signature(connection: Any, rule: dict[str, Any], *, tag_cache: Any = None,
                         tag_before: Any = None, tag_echo: dict[str, Any] | None = None) -> tuple[str, bool, dict[str, Any] | None]:
    from photo_search.places.revision import read_filter_revision, read_suggestion_revision
    from photo_search.search.tokens import FTS_GENERATION_ID, TOKENIZER_VERSION

    kind = str(rule.get("execution_kind") or "")
    active_profile = connection.execute(
        "SELECT p.profile_id,p.space_id,p.image_generation_id,p.fts_generation_id,g.dimension,"
        "p.embedding_processor_id,p.query_preprocess_version,p.query_parser_version,"
        "p.fts_tokenizer_version,p.reranker_processor_id,p.fusion_config_json,p.runtime_package_id "
        "FROM active_search_profile a JOIN search_profiles p USING(profile_id) "
        "JOIN index_generations g ON g.generation_id=p.image_generation_id WHERE a.state_id=1"
    ).fetchone()
    active_binding = None if active_profile is None else dict(active_profile)
    pinned_binding = rule.get("search_binding") if kind == "COMBINED" else None
    profile = pinned_binding or active_binding
    generation = None if profile is None else str(profile.get("image_generation_id") or "")
    vector_revision = 0 if not generation else int(connection.execute(
        "SELECT COALESCE((SELECT revision FROM photo_smart_vector_publish_revisions WHERE generation_id=?),0)",
        (generation,),
    ).fetchone()[0])
    pending_vectors = False if not generation else bool(connection.execute(
        "SELECT EXISTS(SELECT 1 FROM index_outbox o WHERE generation_id=? AND state<>'CONFIRMED' "
        "AND NOT (event_type='UPSERT_VECTOR' AND EXISTS ("
        "SELECT 1 FROM asset_retention_barriers b WHERE b.asset_id=o.asset_id)))",
        (generation,),
    ).fetchone()[0])
    pending_text = bool(
        connection.execute(
            "SELECT EXISTS(SELECT 1 FROM search_projection_queue q WHERE NOT EXISTS ("
            "SELECT 1 FROM asset_retention_barriers b WHERE b.asset_id=q.asset_id))"
        ).fetchone()[0]
    )
    fts_revision = int(connection.execute(
        "SELECT value FROM metadata WHERE key='photo_smart_fts_publish_revision'"
    ).fetchone()[0])
    taken_revision = int(connection.execute(
        "SELECT value FROM metadata WHERE key='taken_time_rules_version'"
    ).fetchone()[0])
    active_place_dataset = connection.execute(
        "SELECT a.dataset_id,d.content_sha256,a.revision FROM active_geo_dataset a "
        "LEFT JOIN geo_datasets d USING(dataset_id) WHERE a.singleton=1"
    ).fetchone()
    map_revision_row = connection.execute(
        "SELECT revision FROM map_member_revision WHERE singleton=1"
    ).fetchone()
    place_identity = {
        "suggestion_revision": read_suggestion_revision(connection),
        "active_dataset": None if active_place_dataset is None else list(active_place_dataset),
        "map_member_revision": None if map_revision_row is None else int(map_revision_row[0]),
        "confirmed_scope": rule.get("confirmed_scope"),
        "confirmed_place_scope": rule.get("confirmed_place_scope"),
        "confirmed_person_scope": rule.get("confirmed_person_scope"),
    }
    binding = None if profile is None else profile
    text_profile_semantics = None if active_binding is None else {
        key: active_binding[key] for key in
        ("query_preprocess_version", "query_parser_version", "fts_tokenizer_version", "fts_generation_id")
    }
    identity = [read_filter_revision(connection), fts_revision if kind in {"TEXT", "COMBINED"} else 0,
                FTS_GENERATION_ID if kind in {"TEXT", "COMBINED"} else None,
                TOKENIZER_VERSION if kind in {"TEXT", "COMBINED"} else None,
                SMART_QUERY_PLANNING_VERSION if kind in {"TEXT", "COMBINED"} else None,
                SMART_RANKING_CONTRACT_VERSION if kind in {"TEXT", "COMBINED"} else None,
                vector_revision if kind == "COMBINED" else 0,
                binding if kind == "COMBINED" else None,
                active_binding if kind == "COMBINED" else None,
                text_profile_semantics if kind == "TEXT" else None, taken_revision,
                place_identity, strong_match_policy_identity(rule), rule.get("execution_kind")]
    tag_filter = (rule.get("request") or {}).get("tag_filter")
    if tag_filter is not None:
        from photo_search.tags.search import resolve

        if tag_echo is None:
            _, _, tag_echo = resolve(connection, tag_filter, dependency=True,
                                      cache=tag_cache, before=tag_before)
        identity.append(["tag_filter", tag_echo["fingerprint"]])
    signature = hashlib.sha256(json.dumps(identity, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
    return signature, bool((pending_text if kind in {"TEXT", "COMBINED"} else False) or
                           (pending_vectors if kind == "COMBINED" else False)), active_binding


def session_coverage(session: Any) -> tuple[bool, bool]:
    """Return persisted cache coverage flags from the actual frozen search session."""
    channels = getattr(session, "channels", {}) or {}
    projection = getattr(session, "search_projection", {}) or {}
    truncated = bool(
        getattr(session, "candidates_truncated", False)
        or (channels.get("fts") or {}).get("truncated", False)
        or (channels.get("vector") or {}).get("truncated", False)
    )
    indexing = bool(
        getattr(session, "pending_semantic", None)
        or str(projection.get("state", "SYNCED")) != "SYNCED"
    )
    return indexing, truncated


def _freshness(collection: Any, cache: Any, current_signature: str | None = None) -> str:
    if cache is None or not cache["build_id"]:
        return "NO_CACHE"
    if int(cache["cache_rule_revision"] or 0) != int(collection["rule_revision"]):
        return "STALE"
    if current_signature is not None and str(cache["dependency_signature"] or "") != current_signature:
        return "STALE"
    if cache["refresh_status"] in {"QUEUED", "RUNNING"}:
        return "REFRESHING"
    return "CURRENT"


def _strong_match_rebuild_required(collection: Any, cache: Any) -> bool:
    if (str(collection["execution_kind"]) != "COMBINED" or cache is None
            or not cache["build_id"]):
        return False
    rule = json.loads(collection["rule_json"])
    required = strong_match_policy_identity(rule)
    columns = cache.keys() if hasattr(cache, "keys") else ()
    stored = cache["cache_policy_identity"] if "cache_policy_identity" in columns else None
    return required is None or str(stored or "") != required


def _summary(collection: Any, cache: Any, current_signature: str | None = None) -> dict[str, Any]:
    freshness = _freshness(collection, cache, current_signature)
    policy_mismatch = _strong_match_rebuild_required(collection, cache)
    if policy_mismatch:
        freshness = ("REFRESHING" if cache["refresh_status"] in {"QUEUED", "RUNNING"}
                     else STRONG_MATCH_REBUILD_REQUIRED)
    rule = json.loads(collection["rule_json"])
    stale_tags = freshness != "CURRENT" and (rule.get("request") or {}).get("tag_filter") is not None
    return {
        "smart_id": int(collection["smart_id"]),
        "instance_token": str(collection["instance_token"]),
        "name": str(collection["name"]),
        "execution_kind": str(collection["execution_kind"]),
        "revision": int(collection["revision"]),
        "rule_revision": int(collection["rule_revision"]),
        "exclusions_revision": int(collection["exclusions_revision"]),
        "build_id": None if cache is None else cache["build_id"],
        "rule_summary": str(rule.get("display_query") or "筛选条件"),
        "candidate_count": (None if policy_mismatch or stale_tags else
                            0 if cache is None else int(cache["candidate_count"])),
        "truncated": False if cache is None or stale_tags else bool(cache["truncated"]),
        "indexing": False if cache is None else bool(cache["indexing"]),
        "refreshed_at_ms": None if cache is None or cache["refreshed_at_ms"] is None else int(cache["refreshed_at_ms"]),
        "freshness": freshness,
        "strong_match_rebuild_required": policy_mismatch,
        "refresh_status": "NO_CACHE" if cache is None else str(cache["refresh_status"]),
        "last_error_code": ("PHOTO_SMART_STRONG_MATCH_REBUILD_REQUIRED"
                             if policy_mismatch and freshness == STRONG_MATCH_REBUILD_REQUIRED else
                             None if cache is None else cache["last_error_code"]),
    }


def _get(catalog: Any, smart_id: int, instance_token: str | None = None) -> Any:
    row = catalog.read_one("SELECT * FROM photo_smart_collections WHERE smart_id=?", (int(smart_id),))
    if row is None:
        raise _fail("智能合集不存在", status=404, code="PHOTO_SMART_COLLECTION_NOT_FOUND")
    if instance_token is not None and str(row["instance_token"]) != str(instance_token):
        raise _fail("智能合集实例已变化，请刷新", status=409, code="PHOTO_SMART_COLLECTION_STALE")
    return row


def _cache(catalog: Any, smart_id: int) -> Any:
    return catalog.read_one("SELECT * FROM photo_smart_cache_state WHERE smart_id=?", (int(smart_id),))


def list_collections(catalog: Any, *, limit: int = 20, cursor: str | None = None) -> dict[str, Any]:
    limit = max(1, min(int(limit), 50))
    with catalog.read_snapshot():
        revision = _directory_revision(catalog.connection)
        after = _cursor_decode(cursor, "psc1", [revision])
        if after is not None and (not isinstance(after, list) or len(after) != 2):
            raise _fail("智能合集目录游标无效", status=409, code=INVALID_CURSOR)
        where = "WHERE c.updated_at_ms < ? OR (c.updated_at_ms=? AND c.smart_id<?)" if after else ""
        params = (*([int(after[0]), int(after[0]), int(after[1])] if after else []), limit + 1)
        rows = catalog.read_all(
            "SELECT c.*,s.build_id,s.dependency_signature,s.cache_rule_revision,s.cache_policy_identity,"
            "s.candidate_count,"
            "s.truncated,s.indexing,s.refreshed_at_ms,s.last_error_code,s.refresh_status, "
            "(SELECT e.asset_id FROM photo_smart_cache_entries e "
            "JOIN assets a ON a.asset_id=e.asset_id AND a.state='ACTIVE' "
            "WHERE e.smart_id=c.smart_id AND e.build_id=s.build_id AND e.rank=1 "
            "AND NOT EXISTS (SELECT 1 FROM photo_smart_exclusions x "
            "WHERE x.smart_id=e.smart_id AND x.asset_id=e.asset_id)) AS cached_cover_asset_id "
            "FROM photo_smart_collections c LEFT JOIN photo_smart_cache_state s USING(smart_id) "
            + where + " ORDER BY c.updated_at_ms DESC,c.smart_id DESC LIMIT ?", params
        )
        more = len(rows) > limit
        rows = rows[:limit]
        items = [_summary(row, row if row["refresh_status"] is not None else None) for row in rows]
        # The directory is deliberately metadata-only; exact environment freshness is
        # checked once on detail entry, never via one signature query per listed rule.
        for item, row in zip(items, rows, strict=True):
            # The directory does not resolve every tag scope, so it cannot prove a
            # cached member or count is still valid after a label correction.
            has_tags = (json.loads(row["rule_json"]).get("request") or {}).get("tag_filter") is not None
            if has_tags:
                item.update(candidate_count=None, truncated=False)
            item["cover_asset_id"] = (
                int(row["cached_cover_asset_id"])
                if row["cached_cover_asset_id"] is not None and not has_tags
                and item["freshness"] not in {"STALE", STRONG_MATCH_REBUILD_REQUIRED}
                and row["cache_rule_revision"] == row["rule_revision"]
                else None
            )
            if item["freshness"] == "CURRENT":
                item["freshness"] = "CHECK_ON_OPEN"
        return {"collections": items, "photo_smart_collections_revision": revision,
                "has_more": more,
                "next_cursor": _cursor_encode("psc1", [revision], [int(rows[-1]["updated_at_ms"]), int(rows[-1]["smart_id"])]) if more and rows else None}


def create_collection(catalog: Any, name: Any, request_id: str, rule: dict[str, Any],
                      *, request_hash: str, auth_hash: str, source_hash: str,
                      expected_tag_filter: dict[str, Any] | None = None) -> dict[str, Any]:
    display, key = _name(name)
    rule_json, digest = _rule_hash(rule)
    if len(request_id) > 128 or not request_id.strip():
        raise _fail("create_request_id 无效")
    with catalog.write() as connection:
        old = connection.execute("SELECT * FROM photo_smart_collections WHERE create_request_id=?", (request_id,)).fetchone()
        if old is not None:
            if str(old["create_request_hash"]) != request_hash or str(old["create_auth_hash"]) != auth_hash or str(old["create_source_hash"]) != source_hash:
                raise _fail("同一创建请求键不能用于不同内容", status=409, code="PHOTO_SMART_IDEMPOTENCY_CONFLICT")
            return {"collection": _summary(old, _cache(catalog, int(old["smart_id"]))), "reused": True}
        from photo_search.tags.search import verify_source

        verify_source(connection, expected_tag_filter)
        now = catalog.now_ms()
        token = secrets.token_hex(16)
        try:
            cur = connection.execute(
                "INSERT INTO photo_smart_collections(instance_token,name,name_key,rule_version,rule_json,rule_hash,execution_kind,create_request_id,create_request_hash,create_auth_hash,create_source_hash,created_at_ms,updated_at_ms) "
                "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (token, display, key, 1, rule_json, digest, rule["execution_kind"], request_id, request_hash, auth_hash, source_hash, now, now),
            )
        except Exception as error:
            if "UNIQUE constraint failed" in str(error):
                raise _fail("智能合集中已存在同名合集", status=409, code="PHOTO_SMART_NAME_CONFLICT") from error
            raise
        smart_id = int(cur.lastrowid)
        connection.execute("INSERT INTO photo_smart_cache_state(smart_id) VALUES(?)", (smart_id,))
        connection.execute("UPDATE metadata SET value=CAST(value AS INTEGER)+1 WHERE key='photo_smart_collections_revision'")
        row = connection.execute("SELECT * FROM photo_smart_collections WHERE smart_id=?", (smart_id,)).fetchone()
        return {"collection": _summary(row, None), "reused": False}


def detail(catalog: Any, smart_id: int, *, instance_token: str | None = None,
           tag_cache: Any = None) -> dict[str, Any]:
    tag_before = tag_cache.before_snapshot() if tag_cache is not None else None
    with catalog.read_snapshot():
        row = _get(catalog, smart_id, instance_token)
        cache = _cache(catalog, smart_id)
        rule = json.loads(row["rule_json"])
        tag_items = []
        try:
            tag_echo = None
            tag_filter = (rule.get("request") or {}).get("tag_filter")
            if tag_filter is not None:
                from photo_search.tags.search import resolve

                _, _, tag_echo = resolve(catalog.connection, tag_filter, dependency=True,
                                         cache=tag_cache, before=tag_before)
                tag_items = tag_echo["items"]
            signature, indexing, current_profile = dependency_signature(
                catalog.connection, rule, tag_cache=tag_cache, tag_before=tag_before, tag_echo=tag_echo)
            summary = _summary(row, cache, signature)
        except ApiError as error:
            if error.code != "TAG_FILTER_STALE":
                raise
            from photo_search.tags import library_identity, preview_enabled

            if tag_filter and preview_enabled() and tag_filter["library_id"] == library_identity(catalog.connection):
                ids = sorted(set(tag_filter["include_ids"] + tag_filter["exclude_ids"] +
                                 ([tag_filter["fixed_id"]] if tag_filter["fixed_id"] else [])))
                marks = ",".join("?" for _ in ids)
                tag_items = [dict(item) for item in catalog.read_all(
                    f"SELECT tag_id,name,kind FROM tags WHERE tag_id IN ({marks}) ORDER BY tag_id", ids)]
            summary = _summary(row, cache)
            summary.update(freshness="TAG_UNAVAILABLE", candidate_count=None,
                           tag_notice=error.message + "。请恢复标签或重新搜索后替换规则。")
            indexing, current_profile = False, None
        pinned = rule.get("search_binding") if str(row["execution_kind"]) == "COMBINED" else None
        if summary["freshness"] != "TAG_UNAVAILABLE" and pinned and (current_profile is None or any(
                pinned.get(key) != current_profile.get(key) for key in
                ("profile_id", "space_id", "image_generation_id", "dimension"))):
            summary["freshness"] = "MODEL_REBIND_REQUIRED"
        if tag_filter and summary["freshness"] != "CURRENT":
            summary.update(candidate_count=None, truncated=False)
        return {"collection": summary, "rule": {
            "version": int(row["rule_version"]), "execution_kind": str(row["execution_kind"]),
            "display_query": rule.get("display_query"), "content_query": rule.get("content_query"),
            "request": rule.get("request"), "confirmed_scope": rule.get("confirmed_scope"),
            "tag_items": tag_items,
        }, "build_id": None if cache is None else cache["build_id"],
        "current_search_binding": current_profile, "indexing": indexing}


def rename_collection(catalog: Any, smart_id: int, *, instance_token: str,
                      expected_revision: int, name: Any) -> dict[str, Any]:
    display, key = _name(name)
    with catalog.write() as connection:
        row = _get(catalog, smart_id, instance_token)
        if int(row["revision"]) != int(expected_revision):
            raise _fail("智能合集已变化，请刷新", status=409, code="PHOTO_SMART_REVISION_CONFLICT")
        if display == str(row["name"]):
            return {"collection": _summary(row, _cache(catalog, smart_id)), "changed": False}
        try:
            connection.execute("UPDATE photo_smart_collections SET name=?,name_key=?,revision=revision+1,updated_at_ms=? WHERE smart_id=?",
                               (display, key, catalog.now_ms(), int(smart_id)))
        except Exception as error:
            if "UNIQUE constraint failed" in str(error):
                raise _fail("智能合集中已存在同名合集", status=409, code="PHOTO_SMART_NAME_CONFLICT") from error
            raise
        connection.execute("UPDATE metadata SET value=CAST(value AS INTEGER)+1 WHERE key='photo_smart_collections_revision'")
        row = connection.execute("SELECT * FROM photo_smart_collections WHERE smart_id=?", (int(smart_id),)).fetchone()
        return {"collection": _summary(row, _cache(catalog, smart_id)), "changed": True}


def delete_collection(catalog: Any, smart_id: int, *, instance_token: str, expected_revision: int) -> dict[str, Any]:
    with catalog.write() as connection:
        row = _get(catalog, smart_id, instance_token)
        if int(row["revision"]) != int(expected_revision):
            raise _fail("智能合集已变化，请刷新", status=409, code="PHOTO_SMART_REVISION_CONFLICT")
        connection.execute("DELETE FROM photo_smart_collections WHERE smart_id=?", (int(smart_id),))
        connection.execute("UPDATE metadata SET value=CAST(value AS INTEGER)+1 WHERE key='photo_smart_collections_revision'")
        return {"deleted": True, "smart_id": int(smart_id)}


def replay_rule_replacement(catalog: Any, request_id: str, *, smart_id: int,
                            auth_hash: str, request_hash: str) -> dict[str, Any] | None:
    row = catalog.read_one("SELECT smart_id,auth_hash,request_hash,result_json FROM photo_smart_rule_replacements WHERE request_id=?",
                           (str(request_id),))
    if row is None:
        return None
    if int(row["smart_id"]) != int(smart_id) or str(row["auth_hash"]) != auth_hash or str(row["request_hash"]) != request_hash:
        raise _fail("同一替换请求键不能用于不同内容", status=409, code="PHOTO_SMART_IDEMPOTENCY_CONFLICT")
    return json.loads(row["result_json"])


def replace_rule(catalog: Any, smart_id: int, *, instance_token: str, expected_revision: int,
                 rule: dict[str, Any], request_id: str, auth_hash: str,
                 request_hash: str, expected_tag_filter: dict[str, Any] | None = None) -> dict[str, Any]:
    rule_json, digest = _rule_hash(rule)
    with catalog.write() as connection:
        existing = connection.execute("SELECT smart_id,auth_hash,request_hash,result_json FROM photo_smart_rule_replacements WHERE request_id=?",
                                      (str(request_id),)).fetchone()
        if existing is not None:
            if int(existing["smart_id"]) != int(smart_id) or str(existing["auth_hash"]) != auth_hash or str(existing["request_hash"]) != request_hash:
                raise _fail("同一替换请求键不能用于不同内容", status=409, code="PHOTO_SMART_IDEMPOTENCY_CONFLICT")
            return json.loads(existing["result_json"])
        from photo_search.tags.search import verify_source

        verify_source(connection, expected_tag_filter)
        collection = _get(catalog, smart_id, instance_token)
        if int(collection["revision"]) != int(expected_revision):
            raise _fail("智能合集已变化，请刷新", status=409, code="PHOTO_SMART_REVISION_CONFLICT")
        changed = str(collection["rule_hash"]) != digest
        now = catalog.now_ms()
        if changed:
            connection.execute(
                "UPDATE photo_smart_collections SET rule_version=1,rule_json=?,rule_hash=?,execution_kind=?,revision=revision+1,rule_revision=rule_revision+1,updated_at_ms=? WHERE smart_id=?",
                (rule_json, digest, rule["execution_kind"], now, int(smart_id)))
            connection.execute("UPDATE metadata SET value=CAST(value AS INTEGER)+1 WHERE key='photo_smart_collections_revision'")
        row = connection.execute("SELECT * FROM photo_smart_collections WHERE smart_id=?", (int(smart_id),)).fetchone()
        cache = connection.execute("SELECT * FROM photo_smart_cache_state WHERE smart_id=?", (int(smart_id),)).fetchone()
        result = {"collection": _summary(row, cache), "changed": changed,
                  "exclusions_preserved": int(row["exclusions_revision"]) > 0}
        connection.execute("INSERT INTO photo_smart_rule_replacements(request_id,smart_id,auth_hash,request_hash,result_json,created_at_ms) VALUES(?,?,?,?,?,?)",
                           (str(request_id), int(smart_id), auth_hash, request_hash,
                            json.dumps(result, ensure_ascii=False, separators=(",", ":")), now))
        return result


def publish_candidates(catalog: Any, smart_id: int, asset_ids: list[int], *, signature: str,
                       truncated: bool = False, indexing: bool = False,
                       expected_rule_revision: int | None = None,
                       lease_owner: str | None = None,
                       refresh_id: str | None = None,
                       expected_tag_fingerprint: str | None = None,
                       match_session: Any | None = None) -> dict[str, Any]:
    """Atomically replace one bounded derived snapshot; no long computation holds this write."""
    if len(asset_ids) > MAX_CANDIDATES or len(set(asset_ids)) != len(asset_ids):
        raise _fail("智能合集候选快照超过 5000 或含重复照片", code="PHOTO_SMART_CACHE_INVALID")
    from photo_search.catalog.video import photo_asset_sql

    build_id = secrets.token_hex(16)
    photo_sql, photo_params = photo_asset_sql(asset_alias="a")
    with catalog.write() as connection:
        collection = _get(catalog, smart_id)
        rule = json.loads(collection["rule_json"])
        cache_policy_identity = strong_match_policy_identity(rule)
        if str(collection["execution_kind"]) == "COMBINED" and cache_policy_identity is None:
            raise _fail("当前模型没有可用的高度匹配阈值，结果未发布", status=409,
                        code="PHOTO_SMART_MATCH_POLICY_UNAVAILABLE")
        if str(collection["execution_kind"]) == "COMBINED":
            if match_session is None:
                raise _fail("综合搜索缓存缺少已确认的距离证据，结果未发布", status=409,
                            code="PHOTO_SMART_MATCH_EVIDENCE_UNAVAILABLE")
            pinned = rule.get("search_binding") or {}
            session_binding = {
                "profile_id": getattr(match_session, "profile_id", None),
                "space_id": getattr(match_session, "space_id", None),
                "image_generation_id": getattr(match_session, "image_generation_id", None),
                "dimension": getattr(match_session, "dimension", None),
            }
            selected = select_strong_match_candidates(match_session)
            if any(pinned.get(key) != value for key, value in session_binding.items()) or selected != asset_ids:
                raise _fail("综合搜索缓存候选与已确认的高度匹配证据不一致", status=409,
                            code="PHOTO_SMART_MATCH_EVIDENCE_UNAVAILABLE")
        if expected_rule_revision is not None and int(collection["rule_revision"]) != int(expected_rule_revision):
            raise _fail("智能合集规则在刷新期间已变化，旧结果未发布", status=409,
                        code="PHOTO_SMART_RULE_CHANGED")
        tag_filter = (rule.get("request") or {}).get("tag_filter")
        tag_echo = None
        if tag_filter is not None:
            from photo_search.tags.search import resolve

            _, _, tag_echo = resolve(connection, tag_filter, dependency=True)
        current_signature, current_indexing, _ = dependency_signature(connection, rule, tag_echo=tag_echo)
        if (current_signature != signature or
                (tag_echo is not None and tag_echo["source_fingerprint"] != expected_tag_fingerprint)):
            raise _fail("搜索依赖在刷新期间已变化，旧结果未发布", status=409,
                        code="PHOTO_SMART_DEPENDENCY_CHANGED")
        indexing = bool(indexing or current_indexing)
        if asset_ids:
            marks = ",".join("?" for _ in asset_ids)
            blocked = {
                int(row[0])
                for row in connection.execute(
                    f"SELECT asset_id FROM asset_retention_barriers WHERE asset_id IN ({marks})",
                    tuple(asset_ids),
                )
            }
            if blocked:
                raise _fail(
                    "清理屏障中的照片不能发布到智能合集缓存",
                    status=409,
                    code="ASSET_RETENTION_BLOCKED",
                )
            valid = {int(row[0]) for row in connection.execute(
                f"SELECT a.asset_id FROM assets a WHERE a.asset_id IN ({marks}) AND a.state='ACTIVE' AND {photo_sql}",
                (*asset_ids, *photo_params))}
            if valid != set(asset_ids):
                raise _fail("候选包含不存在或不合格的照片", status=409, code="PHOTO_SMART_CACHE_INVALID")
        state = connection.execute("SELECT * FROM photo_smart_cache_state WHERE smart_id=?", (int(smart_id),)).fetchone()
        if lease_owner is not None and (
            state is None
            or str(state["lease_owner"] or "") != str(lease_owner)
            or int(state["lease_until_ms"] or 0) <= catalog.now_ms()
            or state["refresh_status"] != "RUNNING"
            or (refresh_id is not None and str(state["refresh_request_id"] or "") != refresh_id)
            or (expected_rule_revision is not None
                and int(collection["rule_revision"]) != int(expected_rule_revision))
        ):
            raise _fail("刷新租约已失效，旧工作未发布", status=409, code="PHOTO_SMART_LEASE_EXPIRED")
        connection.execute("DELETE FROM photo_smart_cache_entries WHERE smart_id=?", (int(smart_id),))
        connection.executemany(
            "INSERT INTO photo_smart_cache_entries(smart_id,build_id,rank,asset_id) VALUES(?,?,?,?)",
            [(int(smart_id), build_id, rank, int(asset_id)) for rank, asset_id in enumerate(asset_ids, 1)],
        )
        connection.execute(
            "UPDATE photo_smart_cache_state SET build_id=?,dependency_signature=?,cache_rule_revision=?,"
            "cache_policy_identity=?,candidate_count=?,truncated=?,indexing=?,refreshed_at_ms=?,"
            "last_error_code=NULL,lease_owner=NULL,lease_until_ms=NULL,refresh_status='NO_CACHE' "
            "WHERE smart_id=?",
            (build_id, signature, int(collection["rule_revision"]), cache_policy_identity,
             len(asset_ids), int(truncated), int(indexing), catalog.now_ms(), int(smart_id)),
        )
        return {"build_id": build_id, "candidate_count": len(asset_ids), "truncated": bool(truncated),
                "indexing": bool(indexing), "cache_policy_identity": cache_policy_identity,
                "previous_build_id": None if state is None else state["build_id"]}


def exclusions_page(catalog: Any, smart_id: int, *, instance_token: str, limit: int = 50,
                    cursor: str | None = None, before_cursor: str | None = None,
                    anchor: str | None = None, before_anchor: str | None = None) -> dict[str, Any]:
    limit = max(1, min(int(limit), MAX_PAGE))
    with catalog.read_snapshot():
        row = _get(catalog, smart_id, instance_token)
        revision = int(row["exclusions_revision"])
        binding = [int(smart_id), str(instance_token), revision]
        supplied = [value for value in (cursor, before_cursor, anchor, before_anchor) if value is not None]
        if len(supplied) > 1:
            raise _fail("不能同时使用多个游标", status=409, code=INVALID_CURSOR)
        reverse = before_cursor is not None or before_anchor is not None
        position = _cursor_decode(supplied[0] if supplied else None, "pse1", binding)
        if position is not None and (not isinstance(position, list) or len(position) != 2 or
                any(not isinstance(value, int) or isinstance(value, bool) or value < 0 or value > 9223372036854775807
                    for value in position)):
            raise _fail("已排除游标无效", status=409, code=INVALID_CURSOR)
        where = "WHERE e.smart_id=?"
        params: list[Any] = [int(smart_id)]
        if position is not None:
            operator = (">=" if before_anchor is not None else ">") if reverse else ("<=" if anchor is not None else "<")
            where += f" AND (e.created_at_ms,e.asset_id){operator}(?,?)"
            params.extend(position)
        params.append(limit + 1)
        rows = catalog.read_all(
            "SELECT e.asset_id,e.created_at_ms,a.sha256,a.state,"
            "(SELECT l.relative_path FROM file_locations l WHERE l.asset_id=e.asset_id ORDER BY l.availability='PRESENT' DESC,l.location_id LIMIT 1) display_name,"
            "EXISTS(SELECT 1 FROM file_locations lp WHERE lp.asset_id=e.asset_id AND lp.availability='PRESENT') has_present_location "
            "FROM photo_smart_exclusions e LEFT JOIN assets a ON a.asset_id=e.asset_id " + where +
            (" ORDER BY e.created_at_ms ASC,e.asset_id ASC LIMIT ?" if reverse else
             " ORDER BY e.created_at_ms DESC,e.asset_id DESC LIMIT ?"), tuple(params))
        more = len(rows) > limit
        rows = rows[:limit]
        if reverse:
            rows.reverse()
        from photo_search.api.queries import location_summaries_by_asset

        locations = location_summaries_by_asset(catalog, [int(x["asset_id"]) for x in rows])
        return {"assets": [{"asset_id": int(x["asset_id"]), **locations[int(x["asset_id"])],
                            "created_at_ms": int(x["created_at_ms"]),
                            "available": bool(x["has_present_location"]), "filename": x["display_name"] or "照片当前不可用",
                            # The web shell prefixes API to this endpoint-relative path.
                            "thumbnail_url": f"/assets/{int(x['asset_id'])}/thumbnail" if x["has_present_location"] else None}
                           for x in rows], "has_more": (bool(rows) if reverse else more),
                "next_cursor": _cursor_encode("pse1", binding, [int(rows[-1]["created_at_ms"]), int(rows[-1]["asset_id"])]) if rows and (reverse or more) else None,
                "start_cursor": _cursor_encode("pse1", binding, [int(rows[0]["created_at_ms"]), int(rows[0]["asset_id"])]) if rows else None,
                "end_cursor": _cursor_encode("pse1", binding, [int(rows[-1]["created_at_ms"]), int(rows[-1]["asset_id"])]) if rows else None,
                "exclusions_revision": revision}


def set_exclusion(catalog: Any, smart_id: int, asset_id: int, *, instance_token: str,
                  expected_revision: int, excluded: bool) -> dict[str, Any]:
    from photo_search.catalog.video import photo_asset_sql

    photo_sql, photo_params = photo_asset_sql(asset_alias="a")
    with catalog.write() as connection:
        collection = _get(catalog, smart_id, instance_token)
        if int(collection["revision"]) != int(expected_revision):
            raise _fail("智能合集已变化，请刷新", status=409, code="PHOTO_SMART_REVISION_CONFLICT")
        if excluded:
            valid = connection.execute(
                f"SELECT 1 FROM assets a WHERE a.asset_id=? AND a.state='ACTIVE' AND {photo_sql}",
                (int(asset_id), *photo_params)).fetchone()
            if valid is None:
                raise _fail("照片不存在或不符合图片资格", status=404, code="PHOTO_SMART_ASSET_NOT_FOUND")
            cur = connection.execute(
                "INSERT OR IGNORE INTO photo_smart_exclusions(smart_id,asset_id,created_at_ms) VALUES(?,?,?)",
                (int(smart_id), int(asset_id), catalog.now_ms()))
        else:
            cur = connection.execute("DELETE FROM photo_smart_exclusions WHERE smart_id=? AND asset_id=?",
                                     (int(smart_id), int(asset_id)))
        changed = cur.rowcount > 0
        if changed:
            connection.execute("UPDATE photo_smart_collections SET exclusions_revision=exclusions_revision+1,revision=revision+1,updated_at_ms=? WHERE smart_id=?",
                               (catalog.now_ms(), int(smart_id)))
            connection.execute("UPDATE metadata SET value=CAST(value AS INTEGER)+1 WHERE key='photo_smart_collections_revision'")
        current = connection.execute("SELECT * FROM photo_smart_collections WHERE smart_id=?", (int(smart_id),)).fetchone()
        return {"changed": changed, "excluded": bool(excluded), "revision": int(current["revision"]),
                "exclusions_revision": int(current["exclusions_revision"])}


def _ranked_assets_query(catalog: Any, cache: Any, smart_id: int, *, instance_token: str,
                         limit: int, cursor: str | None, order: str,
                         eligible_asset_ids: list[int] | None, limit_ceiling: int,
                         before_cursor: str | None = None, anchor: str | None = None,
                         before_anchor: str | None = None, seek_date: str | None = None,
                         navigation_range: bool = False, position_summary: bool = False,
                         position_metadata: bool = False, seek_position: int | None = None,
                         position_revision: str | None = None, tag_cache: Any = None) -> dict[str, Any]:
    from photo_search.api.queries import (
        locations_by_asset,
        summarize_asset,
        summarize_registered_locations,
    )
    from photo_search.catalog.video import photo_asset_sql

    limit = max(1, min(int(limit), int(limit_ceiling)))
    if order not in {"rank", "capture_desc", "effective_desc"}:
        raise _fail("智能合集排序无效")
    tag_before = tag_cache.before_snapshot() if tag_cache is not None else None
    with catalog.read_snapshot():
        collection = _get(catalog, smart_id, instance_token)
        state = _cache(catalog, smart_id)
        if state is None or not state["build_id"]:
            return {"collection": _summary(collection, state), "assets": [], "has_more": False,
                    "next_cursor": None, "freshness": "NO_CACHE", "coverage": "BOUNDED"}
        rule = json.loads(collection["rule_json"])
        signature, indexing, _ = dependency_signature(catalog.connection, rule, tag_cache=tag_cache,
                                                      tag_before=tag_before)
        freshness = _freshness(collection, state, signature)
        if _strong_match_rebuild_required(collection, state):
            return {"collection": _summary(collection, state, signature), "assets": [],
                    "has_more": False, "next_cursor": None,
                    "freshness": STRONG_MATCH_REBUILD_REQUIRED, "coverage": "BOUNDED",
                    "refresh_required": True}
        tagged = (rule.get("request") or {}).get("tag_filter") is not None
        if freshness != "CURRENT" and (eligible_asset_ids is None or tagged):
            summary = _summary(collection, state, signature)
            return {"collection": summary, "assets": [], "has_more": False,
                    "next_cursor": None, "freshness": freshness,
                    "coverage": "INDEXING" if indexing else ("TRUNCATED" if summary["truncated"] else "BOUNDED"),
                    "refresh_required": True}
        build_id = str(state["build_id"])
        eligible = None if eligible_asset_ids is None else sorted({int(value) for value in eligible_asset_ids})
        eligible_hash = None if eligible is None else hashlib.sha256(
            json.dumps(eligible, separators=(",", ":")).encode()
        ).hexdigest()
        binding = [int(smart_id), str(instance_token), int(collection["rule_revision"]),
                   int(collection["exclusions_revision"]), build_id, signature, order, eligible_hash]
        if order == "effective_desc":
            from photo_search.taken_time import effective_catalog
            binding.extend([effective_catalog.VIDEO_RULES_VERSION,
                            effective_catalog.video_migration_complete(catalog.connection)])
        supplied = [value for value in (cursor, before_cursor, anchor, before_anchor) if value is not None]
        if len(supplied) > 1:
            raise _fail("不能同时使用多个游标", status=409, code=INVALID_CURSOR)
        if (seek_date is not None or navigation_range) and (order == "rank" or supplied or (seek_date is not None and navigation_range)):
            raise _fail("日期导航需要时间排序且不能与游标同时使用")
        if seek_position is not None and (order != "effective_desc" or supplied or seek_date is not None or navigation_range or not position_revision):
            raise _fail("位置导航需要稳定时间排序和范围版本")
        reverse = before_cursor is not None or before_anchor is not None
        inclusive = anchor is not None or before_anchor is not None
        after = _cursor_decode(supplied[0] if supplied else None, "psr1", binding)
        if after is not None and (not isinstance(after, list) or len(after) != (2 if order == "rank" else 4) or
                any(not isinstance(value, int) or isinstance(value, bool) or
                    value < -9223372036854775808 or value > 9223372036854775807 for value in after) or
                (order in {"capture_desc", "effective_desc"} and after[0] not in (0, 1))):
            raise _fail("智能合集游标无效，请刷新", status=409, code=INVALID_CURSOR)
        photo_sql, photo_params = photo_asset_sql(asset_alias="a")
        where = ["e.smart_id=?", "e.build_id=?", "a.state='ACTIVE'", photo_sql,
                 "NOT EXISTS(SELECT 1 FROM photo_smart_exclusions x WHERE x.smart_id=e.smart_id AND x.asset_id=e.asset_id)"]
        params: list[Any] = [int(smart_id), build_id, *photo_params]
        if eligible is not None:
            if eligible:
                where.append("e.asset_id IN (" + ",".join("?" for _ in eligible) + ")")
                params.extend(eligible)
            else:
                where.append("0")
        from photo_search.taken_time import effective_catalog

        effective_ready = order == "effective_desc" and effective_catalog.is_ready(catalog.connection)
        position_supported = effective_ready and effective_catalog.video_migration_complete(catalog.connection) and freshness == "CURRENT" and eligible is None
        position_token = hashlib.sha256(json.dumps(binding, separators=(",", ":"), ensure_ascii=True).encode()).hexdigest()
        if seek_position is not None and (not position_supported or position_revision != position_token):
            raise _fail("智能合集范围已变化，请重新加载", status=409, code=INVALID_CURSOR)
        position_relation = None
        position_values: list[Any] = []
        if position_supported and (position_summary or position_metadata or seek_position is not None):
            from photo_search.api.timeline import _position_relation
            position_relation, position_values = _position_relation(catalog.connection,
                f"a.state='ACTIVE' AND ({photo_sql}) AND EXISTS (SELECT 1 FROM photo_smart_cache_entries ce WHERE ce.smart_id=? AND ce.build_id=? AND ce.asset_id=a.asset_id AND NOT EXISTS (SELECT 1 FROM photo_smart_exclusions x WHERE x.smart_id=ce.smart_id AND x.asset_id=ce.asset_id))",
                [*photo_params, int(smart_id), build_id], None, "effective")
        time_source = ("et.effective_time_source" if effective_ready else
                       "CASE WHEN v.asset_id IS NOT NULL THEN v.time_source ELSE m.time_source END")
        time_sort = ("et.effective_time_sort" if effective_ready else
                     "CASE WHEN v.asset_id IS NOT NULL THEN v.capture_time_sort ELSE m.taken_at_sort END")
        seek_asset_id = None
        seek_has_previous = False
        position_extra: dict[str, Any] = {}
        if seek_date is not None or navigation_range or seek_position is not None:
            if order == "effective_desc" and not effective_ready:
                raise _fail("照片时间正在整理，请稍后再定位", status=409, code="EFFECTIVE_TIME_PENDING")
            from photo_search.api.timeline import _navigation_date
            from photo_search.taken_time.contract import normalize_bound
            trusted = (f"({time_sort}) IS NOT NULL" if effective_ready else
                       f"({time_source}) IN ('EXIF_ORIGINAL','EXIF_DIGITIZED','VIDEO_CONTAINER') AND ({time_sort}) IS NOT NULL")
            nav_source = (" FROM photo_smart_cache_entries e JOIN assets a ON a.asset_id=e.asset_id " +
                ("JOIN " + effective_catalog.published_relation(catalog.connection, "et") + " ON et.asset_id=a.asset_id " if effective_ready else "") +
                "LEFT JOIN asset_metadata m ON m.asset_id=a.asset_id "
                "LEFT JOIN asset_video_metadata v ON v.asset_id=a.asset_id AND v.input_revision=a.sha256 "
                "AND v.probe_status IN ('READY','UNSUPPORTED') WHERE " + " AND ".join(where) + f" AND ({trusted})")
            bounds = catalog.read_one(f"SELECT MIN({time_sort}) AS earliest,MAX({time_sort}) AS latest" + nav_source, tuple(params))
            if navigation_range:
                if position_summary and position_relation is not None:
                    from photo_search.api.timeline import _position_months
                    months = _position_months(catalog.connection, position_relation, position_values, catalog, ("smart-position", position_token), "effective")
                    position_extra = {"position_months": months, "position_total": sum(item["count"] for item in months), "position_revision": position_token}
                return {"collection": _summary(collection, state, signature), "assets": [], "has_more": False,
                        "freshness": freshness, "coverage": "TRUNCATED" if state["truncated"] else "BOUNDED",
                        "earliest": normalize_bound(int(bounds["earliest"]))[:10] if bounds["earliest"] is not None else None,
                        "latest": normalize_bound(int(bounds["latest"]))[:10] if bounds["latest"] is not None else None, **position_extra}
            if seek_position is not None and position_relation is not None:
                from photo_search.api.timeline import _position_months, _position_target
                months = _position_months(catalog.connection, position_relation, position_values, catalog, ("smart-position", position_token), "effective")
                target_key = _position_target(catalog.connection, position_relation, position_values, seek_position, months, catalog,
                                              ("smart-position-day", position_token), "effective")
                if target_key is None:
                    raise _fail("智能合集位置超出范围", status=409, code=INVALID_CURSOR)
                target = catalog.read_one(f"SELECT a.asset_id,e.rank,({time_sort}) AS nav_sort" + nav_source +
                    f" AND ({time_sort})=? AND a.asset_id=?", (*params, *target_key))
                if target is None:
                    raise _fail("智能合集范围已变化，请重新加载", status=409, code=INVALID_CURSOR)
                position_extra = {"position_start": seek_position, "position_total": sum(item["count"] for item in months), "position_revision": position_token}
            else:
                wanted, boundary = _navigation_date(catalog.connection, seek_date, "effective")
                candidates = []
                for operator, direction in (("<", "DESC"), (">=", "ASC")):
                    candidate = catalog.read_one(f"SELECT a.asset_id,e.rank,({time_sort}) AS nav_sort" + nav_source +
                        f" AND ({time_sort}) {operator} ? ORDER BY ({time_sort}) {direction},a.asset_id {direction} LIMIT 1",
                        (*params, boundary))
                    if candidate is not None:
                        candidates.append(candidate)
                if not candidates:
                    return {"collection": _summary(collection, state, signature), "assets": [], "has_more": False,
                            "freshness": freshness, "coverage": "BOUNDED", "seek_asset_id": None}
                from datetime import date
                target = min(candidates, key=lambda row: (abs((date.fromisoformat(normalize_bound(int(row["nav_sort"]))[:10]) - wanted).days),
                                                          -int(row["nav_sort"]), -int(row["asset_id"])))
                if position_metadata and position_relation is not None:
                    position_extra = {"position_start": int(catalog.connection.execute(f"SELECT count(*) {position_relation} AND (e.effective_time_sort,e.asset_id) > (?,?)", [*position_values, int(target["nav_sort"]), int(target["asset_id"])]).fetchone()[0]),
                        "position_total": int(catalog.connection.execute(f"SELECT count(*) {position_relation}", position_values).fetchone()[0]), "position_revision": position_token}
            seek_asset_id = int(target["asset_id"])
            after = [1, int(target["nav_sort"]), seek_asset_id, int(target["rank"])]
            inclusive = True
            seek_has_previous = bool(catalog.read_one("SELECT 1" + nav_source +
                f" AND (({time_sort}),a.asset_id) > (?,?) LIMIT 1", (*params, after[1], after[2])))
        if order == "rank":
            if after is not None:
                operator = ("<=" if inclusive else "<") if reverse else (">=" if inclusive else ">")
                where.append(f"e.rank{operator}?")
                params.append(after[0])
            sort = "e.rank DESC" if reverse else "e.rank ASC"
            selected = "e.rank AS smart_rank,NULL AS capture_sort"
        else:
            trusted_capture = (f"(({time_sort}) IS NOT NULL)" if effective_ready else (
                f"COALESCE((({time_source}) IN ('EXIF_ORIGINAL','EXIF_DIGITIZED','VIDEO_CONTAINER') "
                f"AND ({time_sort}) IS NOT NULL), 0)"
            ))
            if after is not None:
                known, sort_key, asset_id, _rank = after
                operator = (">=" if inclusive else ">") if reverse else ("<=" if inclusive else "<")
                if reverse and known:
                    where.append(f"{trusted_capture} AND (({time_sort}),a.asset_id){operator}(?,?)")
                    params.extend([sort_key, asset_id])
                elif reverse:
                    where.append(f"({trusted_capture} OR (NOT {trusted_capture} AND a.asset_id{operator}?))")
                    params.append(asset_id)
                elif known:
                    where.append(f"(({trusted_capture} AND (({time_sort}),a.asset_id){operator}(?,?)) OR NOT {trusted_capture})")
                    params.extend([sort_key, asset_id])
                else:
                    where.append(f"NOT {trusted_capture} AND a.asset_id{operator}?")
                    params.append(asset_id)
            direction = "ASC" if reverse else "DESC"
            sort = (f"({trusted_capture}) {direction}, "
                    f"CASE WHEN {trusted_capture} THEN ({time_sort}) END {direction}, a.asset_id {direction}")
            selected = f"e.rank AS smart_rank,({time_sort}) AS capture_sort"
        rows = catalog.read_all(
            f"SELECT a.asset_id,a.sha256,a.byte_size,a.created_at,e.rank,({time_sort}) AS taken_at_sort,({time_source}) AS time_source,"
            "v.asset_id AS video_asset_id,v.duration_ms,v.poster_time_ms,v.processor_id,"
            + selected + " FROM photo_smart_cache_entries e JOIN assets a ON a.asset_id=e.asset_id "
            + ("JOIN " + effective_catalog.published_relation(catalog.connection, "et") + " ON et.asset_id=a.asset_id " if effective_ready else "") +
            "LEFT JOIN asset_metadata m ON m.asset_id=a.asset_id "
            "LEFT JOIN asset_video_metadata v ON v.asset_id=a.asset_id AND v.input_revision=a.sha256 "
            "AND v.probe_status IN ('READY','UNSUPPORTED') WHERE " + " AND ".join(where) +
            " ORDER BY " + sort + " LIMIT ?", (*params, limit + 1))
        more = len(rows) > limit
        rows = rows[:limit]
        if reverse:
            rows.reverse()
        if position_metadata and position_relation is not None and not position_extra:
            dated = next((row for row in rows if row["taken_at_sort"] is not None), None)
            position_extra = {
                "position_start": (int(catalog.connection.execute(
                    f"SELECT count(*) {position_relation} AND (e.effective_time_sort,e.asset_id) > (?,?)",
                    [*position_values, int(dated["taken_at_sort"]), int(dated["asset_id"])],
                ).fetchone()[0]) if dated is not None else None),
                "position_total": int(catalog.connection.execute(
                    f"SELECT count(*) {position_relation}", position_values,
                ).fetchone()[0]),
                "position_revision": position_token,
            }
        if position_extra:
            position_extra["position_count"] = sum(row["taken_at_sort"] is not None for row in rows)
        ids = [int(row["asset_id"]) for row in rows]
        locations = locations_by_asset(catalog, ids)
        assets = [summarize_asset(cache, asset_id=int(row["asset_id"]), sha256=str(row["sha256"]),
            byte_size=int(row["byte_size"]), created_at=int(row["created_at"]),
            locations=locations.get(int(row["asset_id"]), []),
            video=row if row["video_asset_id"] is not None else None) for row in rows]
        from photo_search.taken_time import read as time_read
        time_views = time_read.asset_views(catalog.connection, ids)
        effective_views = effective_catalog.published_views_batched(catalog.connection, ids)
        time_pending = not time_read.rules_version_matches(catalog.connection)
        for asset in assets:
            asset.update(summarize_registered_locations(locations.get(int(asset["asset_id"]), [])))
            asset["taken_time"] = time_views.get(int(asset["asset_id"]))
            asset["effective_time"] = effective_views.get(int(asset["asset_id"]))
            asset["time_pending"] = time_pending
        for asset, row in zip(assets, rows, strict=True):
            asset["smart_rank"] = int(row["rank"])
        first = rows[0] if rows else None
        last = rows[-1] if rows else None
        def row_cursor(row: Any) -> str | None:
            if row is None:
                return None
            position = ([int(row["rank"]), int(row["asset_id"])] if order == "rank" else
                        [int((effective_ready or row["time_source"] in {"EXIF_ORIGINAL", "EXIF_DIGITIZED", "VIDEO_CONTAINER"})
                             and row["taken_at_sort"] is not None), int(row["taken_at_sort"] or 0),
                         int(row["asset_id"]), int(row["rank"])])
            return _cursor_encode("psr1", binding, position)
        return {"collection": _summary(collection, state, signature), "assets": assets,
                "has_more": bool(last) if reverse else more,
                "next_cursor": row_cursor(last) if last and (reverse or more) else None,
                "start_cursor": row_cursor(first), "end_cursor": row_cursor(last),
                **({"seek_asset_id": seek_asset_id,
                    "previous_cursor": row_cursor(first) if seek_has_previous else None} if seek_date is not None or seek_position is not None else {}),
                **position_extra,
                "freshness": freshness,
                "coverage": "INDEXING" if indexing else ("TRUNCATED" if state["truncated"] else "BOUNDED")}



def ranked_assets_page(catalog: Any, cache: Any, smart_id: int, *, instance_token: str,
                       limit: int = 50, cursor: str | None = None,
                       order: str = "rank", eligible_asset_ids: list[int] | None = None,
                       before_cursor: str | None = None, anchor: str | None = None,
                       before_anchor: str | None = None, seek_date: str | None = None,
                       navigation_range: bool = False, position_summary: bool = False, position_metadata: bool = False,
                       seek_position: int | None = None, position_revision: str | None = None,
                       tag_cache: Any = None) -> dict[str, Any]:
    """Read one UI page; the public browsing contract is capped at 50 assets."""
    return _ranked_assets_query(catalog, cache, smart_id, instance_token=instance_token,
        limit=limit, cursor=cursor, order=order, eligible_asset_ids=eligible_asset_ids,
        limit_ceiling=MAX_PAGE, before_cursor=before_cursor, anchor=anchor, before_anchor=before_anchor,
        seek_date=seek_date, navigation_range=navigation_range, position_summary=position_summary,
        position_metadata=position_metadata, seek_position=seek_position, position_revision=position_revision,
        tag_cache=tag_cache)


def ranked_assets_for_static_save(catalog: Any, cache: Any, smart_id: int, *, instance_token: str,
                                  order: str, eligible_asset_ids: list[int], tag_cache: Any = None) -> dict[str, Any]:
    """Read one validated published snapshot for save-static, bounded by cache capacity."""
    result = _ranked_assets_query(catalog, cache, smart_id, instance_token=instance_token,
        limit=MAX_CANDIDATES, cursor=None, order=order, eligible_asset_ids=eligible_asset_ids,
        limit_ceiling=MAX_CANDIDATES, tag_cache=tag_cache)
    if result.get("has_more"):
        raise _fail("智能合集候选超过可保存上限，请刷新后重试", status=409,
                    code="PHOTO_SMART_STATIC_TOO_LARGE")
    return result


def request_refresh(catalog: Any, smart_id: int, *, instance_token: str,
                    manual: bool = False) -> dict[str, Any]:
    """Check freshness and mark work QUEUED without leasing ahead of execution."""
    refresh_id = secrets.token_urlsafe(18)
    with catalog.write() as connection:
        collection = _get(catalog, smart_id, instance_token)
        if str(collection["execution_kind"]) == "FILTER":
            return {"status": "ALREADY_CURRENT", "refresh_id": None, "execution_kind": "FILTER"}
        rule = json.loads(collection["rule_json"])
        signature, indexing, active = dependency_signature(connection, rule)
        if str(collection["execution_kind"]) == "COMBINED":
            if strong_match_policy_identity(rule) is None:
                raise _fail("当前模型没有可用的高度匹配阈值，不能刷新", status=409,
                            code="PHOTO_SMART_MATCH_POLICY_UNAVAILABLE")
            pinned = rule.get("search_binding")
            if pinned and (active is None or any(
                    pinned.get(key) != active.get(key) for key in
                    ("profile_id", "space_id", "image_generation_id", "dimension"))):
                cache = connection.execute("SELECT * FROM photo_smart_cache_state WHERE smart_id=?", (int(smart_id),)).fetchone()
                state = connection.execute(
                    "SELECT refresh_status,refresh_request_id,lease_owner,last_error_code "
                    "FROM photo_smart_cache_state WHERE smart_id=?", (int(smart_id),),
                ).fetchone()
                if state is not None:
                    status = str(state["refresh_status"])
                    request_id = state["refresh_request_id"]
                    owner = state["lease_owner"]
                    if status == "RUNNING" and owner and request_id:
                        # The frozen model is no longer active, so this exact refresh
                        # may not publish. Clear only the owner/request observed here;
                        # a later owner or queued request must remain untouched.
                        connection.execute(
                            "UPDATE photo_smart_cache_state SET refresh_status='FAILED',"
                            "last_error_code='MODEL_REBIND_REQUIRED',lease_owner=NULL,lease_until_ms=NULL "
                            "WHERE smart_id=? AND refresh_status='RUNNING' AND lease_owner=? "
                            "AND refresh_request_id=?",
                            (int(smart_id), owner, request_id),
                        )
                    elif (status == "FAILED" and state["last_error_code"] == "MODEL_REBIND_REQUIRED"
                          and owner and request_id):
                        # Repair the split state written by older versions of this branch.
                        connection.execute(
                            "UPDATE photo_smart_cache_state SET lease_owner=NULL,lease_until_ms=NULL "
                            "WHERE smart_id=? AND refresh_status='FAILED' "
                            "AND last_error_code='MODEL_REBIND_REQUIRED' AND lease_owner=? "
                            "AND refresh_request_id=?",
                            (int(smart_id), owner, request_id),
                        )
                    elif status not in {"RUNNING", "QUEUED"} and owner is None:
                        connection.execute(
                            "UPDATE photo_smart_cache_state SET refresh_status='FAILED',"
                            "last_error_code='MODEL_REBIND_REQUIRED',lease_until_ms=NULL "
                            "WHERE smart_id=? AND refresh_status=? AND lease_owner IS NULL "
                            "AND refresh_request_id IS ?",
                            (int(smart_id), status, request_id),
                        )
                return {"status": "DEFERRED", "refresh_id": None, "reason": "MODEL_REBIND_REQUIRED",
                        "cached": bool(cache and cache["build_id"])}
        state = connection.execute("SELECT * FROM photo_smart_cache_state WHERE smart_id=?", (int(smart_id),)).fetchone()
        now = catalog.now_ms()
        if (state is not None and state["build_id"] and state["dependency_signature"] == signature
                and not indexing and int(state["cache_rule_revision"] or 0) == int(collection["rule_revision"])
                and not manual):
            return {"status": "ALREADY_CURRENT", "refresh_id": None,
                    "candidate_count": int(state["candidate_count"])}
        if state is not None and state["lease_owner"] and int(state["lease_until_ms"] or 0) > now:
            return {"status": "RUNNING", "refresh_id": state["refresh_request_id"],
                    "lease_until_ms": int(state["lease_until_ms"])}
        if (state is not None and state["refresh_status"] == "QUEUED"
                and state["refresh_request_id"]):
            return {"status": "QUEUED", "refresh_id": state["refresh_request_id"],
                    "rule_revision": int(collection["rule_revision"])}
        connection.execute(
            "UPDATE photo_smart_cache_state SET lease_owner=NULL,lease_until_ms=NULL,refresh_request_id=?,refresh_status='QUEUED',last_error_code=NULL WHERE smart_id=?",
            (refresh_id, int(smart_id)),
        )
        return {"status": "QUEUED", "refresh_id": refresh_id,
                "rule_revision": int(collection["rule_revision"]),
                "signature": signature}


def claim_refresh_lease(catalog: Any, smart_id: int, *, refresh_id: str,
                        rule_revision: int) -> dict[str, Any] | None:
    """Claim only when queued work actually reaches the head of the local executor."""
    owner = secrets.token_hex(16)
    with catalog.write() as connection:
        state = connection.execute(
            "SELECT refresh_request_id,refresh_status FROM photo_smart_cache_state WHERE smart_id=?",
            (int(smart_id),),
        ).fetchone()
        collection = connection.execute(
            "SELECT rule_revision FROM photo_smart_collections WHERE smart_id=?", (int(smart_id),)
        ).fetchone()
        if (state is None or collection is None or state["refresh_status"] != "QUEUED"
                or str(state["refresh_request_id"] or "") != refresh_id
                or int(collection["rule_revision"]) != int(rule_revision)):
            return None
        now = catalog.now_ms()
        lease_until = now + SMART_REFRESH_LEASE_MS
        cursor = connection.execute(
            "UPDATE photo_smart_cache_state SET lease_owner=?,lease_until_ms=?,refresh_status='RUNNING' "
            "WHERE smart_id=? AND refresh_status='QUEUED' AND refresh_request_id=? "
            "AND EXISTS(SELECT 1 FROM photo_smart_collections c WHERE c.smart_id=? AND c.rule_revision=?)",
            (owner, lease_until, int(smart_id), refresh_id, int(smart_id), int(rule_revision)),
        )
        if cursor.rowcount != 1:
            return None
    return {"lease_owner": owner, "lease_until_ms": lease_until}


def renew_refresh_lease(catalog: Any, smart_id: int, *, owner: str, refresh_id: str,
                        rule_revision: int) -> bool:
    """Extend only a still-live RUNNING lease for the same owner and frozen rule."""
    now = catalog.now_ms()
    with catalog.write() as connection:
        cursor = connection.execute(
            "UPDATE photo_smart_cache_state SET lease_until_ms=? "
            "WHERE smart_id=? AND lease_owner=? AND refresh_request_id=? "
            "AND refresh_status='RUNNING' AND lease_until_ms>? "
            "AND EXISTS(SELECT 1 FROM photo_smart_collections c "
            "WHERE c.smart_id=? AND c.rule_revision=?)",
            (now + SMART_REFRESH_LEASE_MS, int(smart_id), owner, refresh_id, now,
             int(smart_id), int(rule_revision)),
        )
        return cursor.rowcount == 1


def recover_interrupted_refreshes(catalog: Any) -> int:
    """Reset refreshes left by a prior process after the OS data-root lock is acquired."""
    with catalog.write() as connection:
        cursor = connection.execute(
            "UPDATE photo_smart_cache_state SET refresh_status='FAILED',"
            "last_error_code='PHOTO_SMART_REFRESH_INTERRUPTED',lease_owner=NULL,lease_until_ms=NULL "
            "WHERE refresh_status IN ('QUEUED','RUNNING')"
        )
        return int(cursor.rowcount)


class SmartRefreshRunner:
    """One process-local, bounded worker; the catalog lease coordinates other processes."""

    def __init__(self, context: Any) -> None:
        self.context = context
        self._executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="photo-smart-refresh")
        self._lock = threading.Lock()
        self._closed = False
        self._tasks: dict[int, dict[str, Any]] = {}
        self._shutdown_futures: list[Future[Any]] = []

    def submit(self, smart_id: int, *, instance_token: str, manual: bool = False,
               catalog: Any = None) -> dict[str, Any]:
        smart_id = int(smart_id)
        if catalog is None:
            catalog = self.context.service().catalog
        # Validate ownership before exposing an existing task or queue saturation.
        # The request is validated again inside request_refresh before state changes.
        _get(catalog, smart_id, instance_token)
        with self._lock:
            if self._closed:
                return {"status": "BUSY", "retryable": True, "reason": "WORKER_CLOSED"}
            existing = self._tasks.get(smart_id)
            if existing is not None:
                return {"status": existing["status"], "refresh_id": existing["refresh_id"]}
            if len(self._tasks) >= SMART_REFRESH_QUEUE_LIMIT:
                return {"status": "BUSY", "retryable": True,
                        "queue_limit": SMART_REFRESH_QUEUE_LIMIT, "queue_depth": len(self._tasks)}
            self._tasks[smart_id] = {"status": "RESERVING", "refresh_id": None, "future": None}
            try:
                claim = request_refresh(catalog, smart_id, instance_token=instance_token,
                                        manual=manual)
                if claim["status"] != "QUEUED":
                    self._tasks.pop(smart_id, None)
                    return claim
                refresh_id = str(claim["refresh_id"])
                rule_revision = int(claim["rule_revision"])
                self._tasks[smart_id].update(status="QUEUED", refresh_id=refresh_id)
                future = self._executor.submit(self._run, smart_id, refresh_id, rule_revision)
                self._tasks[smart_id]["future"] = future
            except Exception:
                self._tasks.pop(smart_id, None)
                refresh_id = locals().get("refresh_id")
                if refresh_id:
                    try:
                        with catalog.write() as connection:
                            connection.execute(
                                "UPDATE photo_smart_cache_state SET refresh_status='FAILED',"
                                "last_error_code='PHOTO_SMART_WORKER_UNAVAILABLE',refresh_request_id=NULL "
                                "WHERE smart_id=? AND refresh_request_id=? AND refresh_status='QUEUED'",
                                (smart_id, refresh_id),
                            )
                    except Exception:
                        pass
                raise
        # add_done_callback may invoke synchronously for an already-finished Future.
        # Register only after dropping _lock so that this path cannot self-deadlock.
        future.add_done_callback(lambda completed, sid=smart_id: self._finished(sid, completed))
        return {"status": "QUEUED", "refresh_id": refresh_id}

    def _finished(self, smart_id: int, future: Future[Any]) -> None:
        with self._lock:
            task = self._tasks.get(smart_id)
            if task is not None and task.get("future") is future:
                self._tasks.pop(smart_id, None)

    def _run(self, smart_id: int, refresh_id: str, rule_revision: int) -> None:
        service = None
        catalog = None
        owns_service = False
        owner: str | None = None
        heartbeat_stop = threading.Event()
        heartbeat_thread: threading.Thread | None = None
        try:
            service = self.context._service_factory()
            owns_service = True
            catalog = service.catalog
            lease = claim_refresh_lease(catalog, smart_id, refresh_id=refresh_id,
                                        rule_revision=rule_revision)
            if lease is None:
                with catalog.write() as connection:
                    connection.execute(
                        "UPDATE photo_smart_cache_state SET refresh_status='FAILED',"
                        "last_error_code='PHOTO_SMART_REFRESH_SUPERSEDED',refresh_request_id=NULL "
                        "WHERE smart_id=? AND refresh_status='QUEUED' AND refresh_request_id=?",
                        (smart_id, refresh_id),
                    )
                return
            owner = str(lease["lease_owner"])
            with self._lock:
                task = self._tasks.get(smart_id)
                if task is not None and task["refresh_id"] == refresh_id:
                    task["status"] = "RUNNING"

            def heartbeat() -> None:
                while not heartbeat_stop.wait(SMART_REFRESH_HEARTBEAT_SECONDS):
                    heartbeat_service = None
                    try:
                        heartbeat_service = self.context._service_factory()
                        heartbeat_catalog = heartbeat_service.catalog
                        if not renew_refresh_lease(heartbeat_catalog, smart_id, owner=owner,
                                                   refresh_id=refresh_id, rule_revision=rule_revision):
                            return
                    except Exception:
                        # Retry on the next interval; publish still checks the current lease.
                        pass
                    finally:
                        if heartbeat_service is not None:
                            close_owned_resource(
                                heartbeat_service,
                                on_failure=lambda error: logger.warning(
                                    "closing the smart-refresh heartbeat catalog failed; "
                                    "retaining it for retry: %s",
                                    error,
                                ),
                            )

            heartbeat_thread = threading.Thread(target=heartbeat,
                name="photo-smart-refresh-lease", daemon=True)
            heartbeat_thread.start()
            collection = _get(catalog, smart_id)
            if int(collection["rule_revision"]) != rule_revision:
                raise _fail("智能合集规则已变化", status=409, code="PHOTO_SMART_RULE_CHANGED")
            rule = json.loads(collection["rule_json"])
            from photo_search.api.models import PlaceAwareSearchRequestModel
            from photo_search.api.routes import _place_aware_search_worker

            seed_values = dict(rule["request"])
            seed_values.update({"request_id": "smart-refresh-" + secrets.token_hex(12),
                                "cursor": None, "search_session_id": None})
            seed = PlaceAwareSearchRequestModel.model_validate(seed_values)
            if str(collection["execution_kind"]) == "COMBINED":
                pinned = rule.get("search_binding") or {}
                current = catalog.read_one(
                    "SELECT p.profile_id,p.space_id,p.image_generation_id,p.fts_generation_id,g.dimension "
                    "FROM active_search_profile a JOIN search_profiles p USING(profile_id) "
                    "JOIN index_generations g ON g.generation_id=p.image_generation_id WHERE a.state_id=1")
                if current is None or any(pinned.get(key) != current[key] for key in
                                          ("profile_id", "space_id", "image_generation_id")):
                    raise _fail("当前搜索模型已变化，请重新搜索后替换规则", status=409,
                                code="MODEL_REBIND_REQUIRED")
                seed = seed.model_copy(update={
                    "profile_id": pinned.get("profile_id"), "space_id": pinned.get("space_id"),
                    "image_generation_id": pinned.get("image_generation_id"),
                    "dimension": pinned.get("dimension"),
                })
            with catalog.read_snapshot() as connection:
                signature_before, _, _ = dependency_signature(connection, rule)
            result = _place_aware_search_worker(catalog, seed, context=self.context,
                                                data_root=service.data_root)
            session = self.context.search_sessions.get(str(result.get("search_session_id") or ""))
            ids = [] if session is None else [int(entry.asset_id) for entry in session.entries]
            if session is None or len(ids) > MAX_CANDIDATES:
                raise _fail("检索没有返回可发布的候选快照", status=409, code="PHOTO_SMART_REFRESH_EMPTY")
            if str(collection["execution_kind"]) == "COMBINED":
                ids = select_strong_match_candidates(session)
            with catalog.read_snapshot() as connection:
                signature_after, indexing, _ = dependency_signature(connection, rule)
            if signature_after != signature_before:
                raise _fail("搜索依赖在刷新期间已变化，旧结果未发布", status=409,
                            code="PHOTO_SMART_DEPENDENCY_CHANGED")
            session_indexing, session_truncated = session_coverage(session)
            publish_candidates(catalog, smart_id, ids, signature=signature_before,
                                truncated=session_truncated, indexing=bool(indexing or session_indexing),
                                expected_tag_fingerprint=(result.get("tag_filter") or {}).get("fingerprint"),
                                expected_rule_revision=rule_revision, lease_owner=owner,
                                refresh_id=refresh_id,
                                match_session=session if str(collection["execution_kind"]) == "COMBINED" else None)
        except Exception as error:  # keep the prior published build intact on every failure
            code = str(getattr(error, "code", "PHOTO_SMART_REFRESH_FAILED"))
            try:
                if catalog is None:
                    # The request path has already opened the shared service before it
                    # submits this worker. Use it only to release this task's own lease
                    # when worker initialization itself fails.
                    service = self.context.service()
                    catalog = service.catalog
                with catalog.write() as connection:
                    if owner is None:
                        connection.execute(
                            "UPDATE photo_smart_cache_state SET refresh_status='FAILED',last_error_code=?,"
                            "refresh_request_id=NULL WHERE smart_id=? AND refresh_request_id=? "
                            "AND refresh_status='QUEUED'",
                            (code[:80], smart_id, refresh_id),
                        )
                    else:
                        connection.execute(
                            "UPDATE photo_smart_cache_state SET refresh_status='FAILED',last_error_code=?,"
                            "lease_owner=NULL,lease_until_ms=NULL WHERE smart_id=? AND lease_owner=? "
                            "AND refresh_request_id=? AND refresh_status='RUNNING'",
                            (code[:80], smart_id, owner, refresh_id),
                        )
            except Exception:
                pass
        finally:
            heartbeat_stop.set()
            if heartbeat_thread is not None:
                # The future stays active until the heartbeat stops touching the data root.
                # Application shutdown is bounded and retains its lease while this waits.
                heartbeat_thread.join()
            if service is not None and owns_service:
                close_owned_resource(
                    service,
                    on_failure=lambda error: logger.warning(
                        "closing the smart-refresh worker catalog failed; retaining it "
                        "for retry: %s",
                        error,
                    ),
                )

    def close(self) -> bool:
        with self._lock:
            self._closed = True
            pending = [(smart_id, dict(task)) for smart_id, task in self._tasks.items()
                       if task.get("future") is not None]
            known = {id(future): future for future in self._shutdown_futures}
            known.update({id(task["future"]): task["future"] for _, task in pending})
            self._shutdown_futures = list(known.values())
        # Future.cancel() can synchronously invoke callbacks. Never call it under _lock.
        for smart_id, task in pending:
            future = task["future"]
            future.cancel()
            if future.cancelled():
                try:
                    catalog = self.context.service().catalog
                    with catalog.write() as connection:
                        connection.execute(
                            "UPDATE photo_smart_cache_state SET refresh_status='FAILED',"
                            "last_error_code='PHOTO_SMART_REFRESH_CANCELLED',refresh_request_id=NULL "
                            "WHERE smart_id=? AND refresh_request_id=? AND refresh_status='QUEUED'",
                            (smart_id, task["refresh_id"]),
                        )
                except Exception:
                    pass
        self._executor.shutdown(wait=False, cancel_futures=True)
        active = [future for future in self._shutdown_futures if not future.done()]
        if active:
            wait(active, timeout=5.0)
        return all(future.done() for future in self._shutdown_futures)
