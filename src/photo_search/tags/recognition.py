"""Trusted, opt-in recognition controls over the existing C1 and C2 engines."""

from __future__ import annotations

import hashlib
import json

from photo_search.tags import (
    TagConflict,
    _check_library,
    _replay,
    _request_payload,
    library_identity,
    preview_enabled,
    trial_allowed,
    trial_requested,
)
from photo_search.tags.incremental import IncrementalRunner, _plan
from photo_search.tags.runs import Rule, TagRunner, _space


def approved_rules(space) -> tuple[Rule, ...]:
    """Offer the trial for explicit manual start only. No production defaults."""
    if not trial_requested():
        return ()
    from photo_search.tags.trial_rules import rules_for

    return rules_for(space)


def incremental_allowed(db) -> bool:
    """Respect trial withdrawal on restart, without changing legacy library settings."""
    if not db.execute(
        """SELECT 1 FROM tag_rules r JOIN tag_run_rules rr
           ON rr.batch_id=r.published_batch_id AND rr.tag_id=r.tag_id
           WHERE r.enabled=1 AND json_extract(rr.rule_json,'$.trial_pack') IS NOT NULL LIMIT 1"""
    ).fetchone():
        return True
    try:
        space = _space(db)
        allowed = _approved(db, space)
        if not allowed:
            return False
        published = _plan(db, space)
        keys = dict(db.execute("SELECT tag_id,system_key FROM tags WHERE kind='SYSTEM'"))
        return len(published) == len(allowed) and all(
            allowed.get(keys.get(tag)) == recipe for tag, (_, recipe) in published.items()
        )
    except (TagConflict, ValueError):
        return False


def _approved(db, space):
    rules = approved_rules(space)
    if not isinstance(rules, tuple) or len(rules) > 128:
        raise TagConflict("invalid approved rules")
    if any(r.trial_pack for r in rules) and not trial_allowed(db):
        return {}
    result = {r.system_key: r.serialize() for r in rules}
    if len(result) != len(rules) or sum(len(r.prompts) for r in rules) > 512:
        raise TagConflict("invalid approved rules")
    return result


def can_drive(db, batch_id):
    """Permit only a currently trusted, space-bound staged C1 plan."""
    if not preview_enabled():
        return False
    try:
        space = _space(db)
        approved = _approved(db, space)
        row = db.execute(
            """SELECT x.library_id,x.dimension,b.generation_id,b.space_id,b.processor_id
            FROM tag_runs x JOIN tag_batches b USING(batch_id) WHERE x.batch_id=?""",
            (batch_id,),
        ).fetchone()
        if not row or tuple(row) != (
            library_identity(db),
            space.dimension,
            space.generation_id,
            space.space_id,
            space.processor_id,
        ):
            return False
        rows = db.execute(
            """SELECT t.system_key,rr.rule_json FROM tag_run_rules rr
            JOIN tags t ON t.tag_id=rr.tag_id WHERE rr.batch_id=?""",
            (batch_id,),
        ).fetchall()
        return bool(approved and rows and all(approved.get(key) == recipe for key, recipe in rows))
    except (TagConflict, ValueError):
        return False


def _snapshot(db):
    identity = library_identity(db)
    enabled, paused = db.execute(
        "SELECT enabled,paused FROM tag_incremental_state WHERE singleton=1"
    ).fetchone()
    row = db.execute(
        """SELECT batch_id,state,phase,processed,missing,failed,
        (SELECT COUNT(*) FROM tag_run_rules rr WHERE rr.batch_id=x.batch_id) AS rule_count
        FROM tag_runs x WHERE library_id=? AND state NOT IN ('CANCELLED','PUBLISHED')""",
        (identity,),
    ).fetchone()
    run = dict(row) if row else None
    space = None
    approved = {}
    published = {}
    try:
        space = _space(db)
        approved = _approved(db, space)
        published = _plan(db, space)
    except (TagConflict, ValueError):
        pass
    eligible = {}
    if approved:
        for tag_id, key in db.execute(
            "SELECT tag_id,system_key FROM tags WHERE kind='SYSTEM' AND active=1"
        ):
            if key in approved:
                eligible[tag_id] = approved[key]
    matching = (
        bool(eligible)
        and len(eligible) == len(approved)
        and len(published) == len(eligible)
        and all(
            tag in published and published[tag][1] == recipe for tag, recipe in eligible.items()
        )
    )
    # Include the trusted recipes and bindings in the version, but not changing progress counters.
    last_request = db.execute("SELECT COALESCE(MAX(rowid),0) FROM tag_requests").fetchone()[0]
    version_data = [
        last_request,
        identity,
        bool(enabled),
        bool(paused),
        [space.generation_id, space.space_id, space.processor_id, space.dimension]
        if space
        else None,
        sorted(approved.items()),
        sorted((k, *v) for k, v in published.items()),
        sorted(eligible.items()),
        [run["batch_id"], "ACTIVE" if run["state"] in ("READY", "RUNNING") else run["state"]]
        if run
        else None,
    ]
    revision = hashlib.sha256(
        json.dumps(version_data, ensure_ascii=False, sort_keys=True).encode()
    ).hexdigest()
    actions = []
    usable = bool(eligible) and len(eligible) == len(approved)
    if run:
        state = run["state"]
        if state in ("READY", "RUNNING", "RETRY"):
            actions.append("pause")
        if state == "PAUSED" and can_drive(db, run["batch_id"]):
            actions.append("resume")
        if state in ("BLOCKED", "RETRY") and can_drive(db, run["batch_id"]):
            actions.append("retry")
        actions.append("cancel")
    elif usable:
        if not matching:
            actions.append("start")
        actions.append("rebuild")
    if enabled:
        actions.append("disable")
        if paused and matching:
            actions.append("resume_incremental")
        elif not paused:
            actions.append("pause_incremental")
        if (
            matching
            and db.execute(
                "SELECT 1 FROM tag_incremental_queue WHERE run_after>0 AND error IS NOT NULL LIMIT 1"
            ).fetchone()
        ):
            actions.append("retry_incremental")
    elif matching:
        actions.append("enable")
    reason = (
        "当前没有可用的图片索引"
        if space is None
        else "当前没有可用的已批准识别规则"
        if not usable
        else "当前任务规则或图片索引已变化，请取消后重新整理"
        if run and not can_drive(db, run["batch_id"])
        else "已发布规则与当前批准规则不一致，请重新整理"
        if published and not matching
        else "请先完成首次整理"
        if not matching
        else ""
    )
    return dict(
        library_id=identity,
        revision=revision,
        indexed=space is not None,
        approved_count=len(eligible),
        published_count=len(published),
        enabled=bool(enabled),
        paused=bool(paused),
        run=run,
        actions=actions,
        reason=reason,
    )


def status(catalog):
    if not preview_enabled():
        raise TagConflict("tags disabled")
    with catalog.read_snapshot() as db:
        return _snapshot(db)


def control(catalog, *, library_id, revision, request_id, action, batch_id=None):
    if not preview_enabled():
        raise TagConflict("tags disabled")
    actions_with_batch = {"pause", "resume", "retry", "cancel"}
    all_actions = actions_with_batch | {
        "start",
        "rebuild",
        "enable",
        "disable",
        "pause_incremental",
        "resume_incremental",
        "retry_incremental",
    }
    if not isinstance(action, str) or action not in all_actions or not isinstance(revision, str):
        raise ValueError("invalid recognition action")
    if (action in actions_with_batch) != (isinstance(batch_id, str) and bool(batch_id)):
        raise ValueError("invalid batch id")
    if action not in actions_with_batch and batch_id is not None:
        raise ValueError("unexpected batch id")
    payload = _request_payload(request_id, ["recognition", library_id, revision, action, batch_id])
    with catalog.write() as db:
        _check_library(db, library_id)
        if _replay(db, request_id, payload) is not None:
            return {"ok": True}
        state = _snapshot(db)
        if revision != state["revision"] or action not in state["actions"]:
            raise TagConflict("recognition state changed or action unavailable")
        if action in actions_with_batch and (
            not state["run"] or state["run"]["batch_id"] != batch_id
        ):
            raise TagConflict("run changed")
        if action in ("start", "rebuild"):
            space = _space(db)
            TagRunner(catalog, library_id)._start(
                db, space, list(approved_rules(space)), force=action == "rebuild"
            )
        elif action in actions_with_batch:
            target = {
                "pause": "PAUSED",
                "resume": "READY",
                "retry": "READY",
                "cancel": "CANCELLED",
            }[action]
            allowed = {
                "pause": {"READY", "RETRY", "RUNNING"},
                "resume": {"PAUSED"},
                "retry": {"BLOCKED", "RETRY"},
                "cancel": {"READY", "PAUSED", "RETRY", "BLOCKED", "RUNNING"},
            }[action]
            TagRunner(catalog, library_id)._control_in(db, batch_id, allowed, target)
        elif action in ("enable", "disable", "pause_incremental", "resume_incremental"):
            IncrementalRunner(catalog)._configure_in(
                db, enabled=action != "disable", paused=action == "pause_incremental"
            )
        else:
            IncrementalRunner(catalog)._retry_in(db)
        db.execute("INSERT INTO tag_requests VALUES (?,?,?)", (request_id, payload, 1))
    return {"ok": True}
