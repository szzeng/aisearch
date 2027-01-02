"""Trusted, opt-in recognition controls over the existing C1 and C2 engines."""

from __future__ import annotations

import hashlib
import json

from photo_search.tags import (
    TRIAL_ENABLED_KEY,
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
from photo_search.tags.trial_rules import (
    AVAILABLE_KEYS,
    manual_trial_512,
    rules_for,
    supported_keys,
)

_SELECTION_KEY = "tag_trial_selected_keys"


def _parse_selection(value):
    if (
        type(value) is not list
        or any(type(key) is not str for key in value)
        or len(value) != len(set(value))
        or not set(value) <= AVAILABLE_KEYS
    ):
        raise ValueError("invalid trial selection")
    return frozenset(value)


def _selection(db):
    row = db.execute("SELECT value FROM metadata WHERE key=?", (_SELECTION_KEY,)).fetchone()
    if row is None:
        return AVAILABLE_KEYS
    try:
        return _parse_selection(json.loads(row[0]))
    except (TypeError, ValueError) as exc:
        raise TagConflict("invalid trial selection") from exc


def _selected_rules(db, space, selected=None):
    if selected is None:
        selected = _selection(db)
    rules = approved_rules(space, db)
    if (
        not isinstance(rules, tuple)
        or len(rules) > 128
        or len({r.system_key for r in rules}) != len(rules)
        or sum(len(r.prompts) for r in rules) > 512
    ):
        raise TagConflict("invalid approved rules")
    return tuple(rule for rule in rules if not rule.trial_pack or rule.system_key in selected)


def approved_rules(space, db=None) -> tuple[Rule, ...]:
    """Offer the trial for explicit manual start only. No production defaults."""
    if not trial_requested(db):
        return ()
    return rules_for(space)


def incremental_allowed(db) -> bool:
    """Respect trial withdrawal on restart, without changing legacy library settings."""
    try:
        space = _space(db)
    except TagConflict:
        space = None
    if manual_trial_512(space):
        return False
    if not db.execute(
        """SELECT 1 FROM tag_rules r JOIN tag_run_rules rr
           ON rr.batch_id=r.published_batch_id AND rr.tag_id=r.tag_id
           WHERE r.enabled=1 AND json_extract(rr.rule_json,'$.trial_pack') IS NOT NULL LIMIT 1"""
    ).fetchone():
        return True
    try:
        if space is None:
            return False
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


def _approved(db, space, selected=None):
    rules = _selected_rules(db, space, selected)
    if any(r.trial_pack for r in rules) and not trial_allowed(db):
        return {}
    return {r.system_key: r.serialize() for r in rules}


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
    selected = _selection(db)
    trial_enabled = trial_requested(db)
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
        approved = _approved(db, space, selected)
        published = _plan(db, space)
    except (TagConflict, ValueError):
        pass
    manual_512 = manual_trial_512(space)
    topics = db.execute(
        """SELECT tag_id,system_key,name,category,active FROM tags
        WHERE system_key IS NOT NULL AND kind='SYSTEM' ORDER BY sort_order,system_key"""
    ).fetchall()
    eligible = {
        tag_id: approved[key] for tag_id, key, _, _, active in topics if active and key in approved
    }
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
        trial_enabled,
        bool(enabled),
        bool(paused),
        [space.generation_id, space.space_id, space.processor_id, space.dimension]
        if space
        else None,
        sorted(approved.items()),
        sorted((k, *v) for k, v in published.items()),
        sorted(eligible.items()),
        sorted(selected),
        [run["batch_id"], "ACTIVE" if run["state"] in ("READY", "RUNNING") else run["state"]]
        if run
        else None,
    ]
    revision = hashlib.sha256(
        json.dumps(version_data, ensure_ascii=False, sort_keys=True).encode()
    ).hexdigest()
    actions = ["disable_trial" if trial_enabled else "enable_trial"]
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
        if paused and matching and not manual_512:
            actions.append("resume_incremental")
        elif not paused and not manual_512:
            actions.append("pause_incremental")
        if (
            matching
            and not manual_512
            and db.execute(
                "SELECT 1 FROM tag_incremental_queue WHERE run_after>0 AND error IS NOT NULL LIMIT 1"
            ).fetchone()
        ):
            actions.append("retry_incremental")
    elif matching and not manual_512:
        actions.append("enable")
    reason = (
        "请先选择要识别的主题"
        if not selected and not usable
        else "当前没有可用的图片索引"
        if space is None
        else "请先开启识别试用"
        if not trial_enabled and not usable
        else "当前搜索索引尚无对应的试用规则"
        if not usable and not supported_keys(space)
        else "当前拍摄时间规则尚未就绪"
        if not usable and not trial_allowed(db)
        else "当前没有可用的试用主题"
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
        trial_enabled=trial_enabled,
        manual_trial_512=manual_512,
        published_count=len(published),
        enabled=bool(enabled),
        paused=bool(paused),
        run=run,
        actions=actions,
        reason=reason,
        selection=dict(
            editable=run is None,
            items=[
                dict(
                    key=key,
                    name=name,
                    category=category,
                    available=key in AVAILABLE_KEYS,
                    selected=key in selected,
                    published=tag_id in published,
                )
                for tag_id, key, name, category, _ in topics
            ],
        ),
    )


def status(catalog):
    if not preview_enabled():
        raise TagConflict("tags disabled")
    with catalog.read_snapshot() as db:
        return _snapshot(db)


def _save_selection(catalog, db, previous, selected):
    if previous == selected:
        return
    # Revoke any outstanding incremental lease before changing visible publications.
    IncrementalRunner(catalog)._configure_in(db, enabled=False)
    db.execute(
        """INSERT INTO metadata(key,value) VALUES (?,?)
        ON CONFLICT(key) DO UPDATE SET value=excluded.value""",
        (_SELECTION_KEY, json.dumps(sorted(selected))),
    )
    removed = sorted(previous - selected)
    if removed:
        marks = ",".join("?" for _ in removed)
        db.execute(
            f"""UPDATE tag_rules SET enabled=0 WHERE enabled=1
            AND tag_id IN (SELECT tag_id FROM tags WHERE kind='SYSTEM' AND system_key IN ({marks}))
            AND EXISTS (SELECT 1 FROM tag_run_rules rr WHERE rr.tag_id=tag_rules.tag_id
                        AND rr.batch_id=tag_rules.published_batch_id
                        AND json_extract(rr.rule_json,'$.trial_pack') IS NOT NULL)""",
            removed,
        )


def _configure_trial(catalog, db, state, enabled):
    db.execute(
        """INSERT INTO metadata(key,value) VALUES (?,?)
        ON CONFLICT(key) DO UPDATE SET value=excluded.value""",
        (TRIAL_ENABLED_KEY, "1" if enabled else "0"),
    )
    IncrementalRunner(catalog)._configure_in(db, enabled=False)
    run = state["run"]
    # Also fence a run left by a process started with the old environment flag.
    active = {"READY", "RUNNING", "RETRY"}
    if run and run["state"] in active:
        TagRunner(catalog, state["library_id"])._control_in(db, run["batch_id"], active, "PAUSED")


def control(
    catalog, *, library_id, revision, request_id, action, batch_id=None, selected_keys=None
):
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
        "select",
        "enable_trial",
        "disable_trial",
    }
    if not isinstance(action, str) or action not in all_actions or not isinstance(revision, str):
        raise ValueError("invalid recognition action")
    if (action in actions_with_batch) != (isinstance(batch_id, str) and bool(batch_id)):
        raise ValueError("invalid batch id")
    if action not in actions_with_batch and batch_id is not None:
        raise ValueError("unexpected batch id")
    values = ["recognition", library_id, revision, action, batch_id]
    if action == "select":
        selected = _parse_selection(selected_keys)
        values.append(sorted(selected))
    elif selected_keys is not None:
        raise ValueError("unexpected selection")
    payload = _request_payload(request_id, values)
    with catalog.write() as db:
        _check_library(db, library_id)
        if _replay(db, request_id, payload) is not None:
            return {"ok": True}
        state = _snapshot(db)
        if (
            revision != state["revision"]
            or (action == "select" and not state["selection"]["editable"])
            or (action != "select" and action not in state["actions"])
        ):
            raise TagConflict("recognition state changed or action unavailable")
        if action in actions_with_batch and (
            not state["run"] or state["run"]["batch_id"] != batch_id
        ):
            raise TagConflict("run changed")
        if action in ("enable_trial", "disable_trial"):
            _configure_trial(catalog, db, state, action == "enable_trial")
        elif action == "select":
            _save_selection(catalog, db, _selection(db), selected)
        elif action in ("start", "rebuild"):
            space = _space(db)
            if state["manual_trial_512"] and state["enabled"]:
                IncrementalRunner(catalog)._configure_in(db, enabled=False)
            TagRunner(catalog, library_id)._start(
                db, space, list(_selected_rules(db, space)), force=action == "rebuild"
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
