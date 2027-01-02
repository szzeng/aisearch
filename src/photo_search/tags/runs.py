"""Opt-in, resumable photo tagging. No implicit jobs, thresholds or image fallback.

The caller owns the catalog and drives one bounded step at a time. A run is a
replacement for the selected visual rules over the whole visible photo scope;
filtering the input to an arbitrary subset would drop existing members.
"""

from __future__ import annotations

import hashlib
import json
import sqlite3
from contextlib import closing
from dataclasses import dataclass
from uuid import uuid4

import numpy as np

from photo_search.catalog.db import Catalog
from photo_search.catalog.image_policy import image_location_sql
from photo_search.catalog.sqlite_io import open_readonly
from photo_search.config import catalog_db_path
from photo_search.runtime.background_slot import BackgroundSlotBusy, foreground_model_waiting
from photo_search.runtime.data_root_lease import DataRootLeaseBusy, acquire_tag_execution_lease
from photo_search.search.tokens import index_text
from photo_search.tags import TagConflict, _check_library, trial_allowed
from photo_search.tags.evidence import evaluate, read_ocr
from photo_search.tags.scoring import LanceReader, QwenTextEncoder, Space
from photo_search.tags.trial_context import read_context
from photo_search.tags.trial_scoring import dependent as trial_dependent
from photo_search.tags.trial_scoring import score_rules, validate

_DIMENSIONS = {
    "qwen3-vl-embedding-2b": 512,
    "qwen3-vl-embedding-2b-exif-v2": 512,
    "qwen3-vl-embedding-2b-1024d-exif-v2": 1024,
}


@dataclass(frozen=True)
class Rule:
    """A calibrated visual rule. Prompts include the full versioned instruction."""

    system_key: str
    prompts: tuple[str, ...]
    threshold: float
    method: str = "mean"
    ocr_mode: str = "none"
    ocr_terms: tuple[str, ...] = ()
    visual_threshold: float | None = None
    trial: dict | None = None
    trial_pack: bool = False

    def serialize(self) -> str:
        if (
            not isinstance(self.prompts, tuple)
            or not 1 <= len(self.prompts) <= 64
            or any(not isinstance(p, str) or not p.strip() or len(p) > 1024 for p in self.prompts)
            or type(self.threshold) not in (float, int)
            or not -1 <= self.threshold <= 1
            or self.method not in ("mean", "max")
        ):
            raise ValueError("invalid prompts or cosine threshold")
        validate(self.system_key, self.prompts, self.method, self.ocr_mode, self.trial)
        if self.ocr_mode not in ("none", "required", "optional"):
            raise ValueError("invalid OCR mode")
        extra = {}
        if self.ocr_mode != "none":
            if (
                not isinstance(self.ocr_terms, tuple)
                or not 1 <= len(self.ocr_terms) <= 64
                or any(
                    not isinstance(x, str) or not x.strip() or len(x) > 256 for x in self.ocr_terms
                )
                or (self.ocr_mode == "required" and self.visual_threshold is not None)
                or (
                    self.ocr_mode == "optional"
                    and (
                        type(self.visual_threshold) not in (int, float)
                        or not -1 <= self.visual_threshold <= 1
                    )
                )
            ):
                raise ValueError("invalid OCR recipe")
            terms = tuple(index_text(term) for term in self.ocr_terms)
            if not all(terms):
                raise ValueError("empty OCR search term")
            extra = dict(ocr_mode=self.ocr_mode, ocr_terms=terms)
            if self.ocr_mode == "optional":
                extra["visual_threshold"] = float(self.visual_threshold)
        elif self.ocr_terms or self.visual_threshold is not None:
            raise ValueError("OCR options require an OCR mode")
        if self.trial is not None:
            extra["trial"] = self.trial
        if self.trial_pack:
            extra["trial_pack"] = "v3-r2-g2-1"
        return json.dumps(
            dict(
                key=self.system_key,
                prompts=self.prompts,
                threshold=float(self.threshold),
                method=f"visual-{self.method}-v1",
                **extra,
            ),
            ensure_ascii=False,
            sort_keys=True,
        )


def _space(db):
    row = db.execute("""SELECT g.generation_id,g.space_id,g.processor_id,g.dimension
        FROM active_search_profile a JOIN search_profiles p ON p.profile_id=a.profile_id
        JOIN index_generations g ON g.generation_id=p.image_generation_id
        AND g.space_id=p.space_id AND g.processor_id=p.embedding_processor_id
        WHERE a.state_id=1 AND g.is_active=1 AND g.state='READY'""").fetchone()
    if row is None:
        raise TagConflict("active image generation unavailable")
    result = Space(*row)
    provider, _, suffix = result.space_id.partition(":")
    if not suffix or _DIMENSIONS.get(provider) != result.dimension:
        raise TagConflict("unsupported image space")
    return result


def _upper(db):
    return db.execute("SELECT COALESCE(MAX(asset_id),0) FROM assets").fetchone()[0]


def _version(plan, space):
    binding = (space.generation_id, space.space_id, space.processor_id, space.dimension)
    return hashlib.sha256(json.dumps((binding, sorted(plan.items()))).encode()).hexdigest()


# Compare only machine configuration. Concurrent manual corrections are allowed.
_PRIOR = """SELECT t.tag_id,t.definition_version,t.system_key,t.active,t.kind,
    r.package_id,r.published_batch_id,r.definition_version AS rule_definition,r.enabled,
    p.rule_version,p.enabled AS package_enabled,b.state,b.generation_id,b.space_id,b.processor_id,
    b.rule_version AS batch_version
    FROM tags t LEFT JOIN tag_rules r ON r.tag_id=t.tag_id
    LEFT JOIN tag_rule_packages p ON p.package_id=r.package_id
    LEFT JOIN tag_batches b ON b.batch_id=r.published_batch_id"""


def _check_plan(db, run, space):
    if (
        run["batch_state"] != "STAGING"
        or run["package_id"] != run["batch_id"]
        or run["package_enabled"]
        or run["rule_version"] != run["package_version"]
        or space != _space(db)
    ):
        raise TagConflict("staging binding changed")
    rows = db.execute(
        """SELECT tag_id,rule_json,prior_json,definition_version,failure
        FROM tag_run_rules WHERE batch_id=?""",
        (run["batch_id"],),
    ).fetchall()
    plan = {row[0]: row[1] for row in rows}
    if not plan or _version(plan, space) != run["rule_version"]:
        raise TagConflict("staged rule set changed")
    prior = {row[0]: (row[2], row[3]) for row in rows}
    failed = {row[0] for row in rows if row[4] is not None}
    for row in db.execute(
        _PRIOR + " WHERE t.tag_id IN (SELECT tag_id FROM tag_run_rules WHERE batch_id=?)",
        (run["batch_id"],),
    ):
        if prior.pop(row[0]) != (json.dumps(tuple(row)), row[1]) and row[0] not in failed:
            failed.add(row[0])
            db.execute(
                "UPDATE tag_run_rules SET failure='definition or published rule changed' WHERE batch_id=? AND tag_id=?",
                (run["batch_id"], row[0]),
            )
    if prior:
        raise TagConflict("missing tag")
    if len(failed) == len(plan):
        raise TagConflict("no usable visual rules")
    recipes = {tag: json.loads(content) for tag, content in plan.items()}
    if any(r.get("trial_pack") for r in recipes.values()):
        # The opt-in control accepts a complete package only. Never swap a
        # subset of its published pointers after a late definition change.
        if failed or not trial_allowed(db):
            raise TagConflict("trial incomplete or no longer available")
    return {tag: recipe for tag, recipe in recipes.items() if tag not in failed}


class TagRunner:
    def __init__(
        self,
        catalog: Catalog,
        identity: str,
        *,
        reader_factory=LanceReader,
        encoder_factory=QwenTextEncoder,
        batch_size: int = 128,
        should_yield=foreground_model_waiting,
    ):
        if type(batch_size) is not int or not 1 <= batch_size <= 256:
            raise ValueError("expected 1..256 photos")
        if catalog.db_path.resolve() != catalog_db_path(catalog.data_root).resolve():
            raise TagConflict("catalog and vector roots must belong to one library")
        self.catalog, self.identity = catalog, identity
        self.reader_factory, self.encoder_factory = reader_factory, encoder_factory
        self.batch_size, self.should_yield = batch_size, should_yield
        self._reader = None
        self._reader_run = None
        self._verified = None
        self._prototypes = None

    def preview(self):
        """Cheap scope estimate. The asset ID ceiling is not a photo count."""
        with self.catalog.read_snapshot() as db:
            _check_library(db, self.identity)
            return {"space": _space(db), "upper_id": _upper(db), "batch_size": self.batch_size}

    def start(self, space: Space, rules: list[Rule], *, force: bool = False) -> str:
        """Create a manual run. An unchanged selection is a no-op unless forced."""
        with self.catalog.write() as db:
            return self._start(db, space, rules, force=force)

    def _start(self, db, space: Space, rules: list[Rule], *, force: bool = False) -> str:
        if (
            not 1 <= len(rules) <= 128
            or len({r.system_key for r in rules}) != len(rules)
            or sum(len(r.prompts) for r in rules) > 512
        ):
            raise ValueError("invalid selection or too many prototypes")
        specs = {rule.system_key: rule.serialize() for rule in rules}
        if any(rule.trial_pack for rule in rules) and not trial_allowed(db):
            raise TagConflict("trial unavailable")
        _check_library(db, self.identity)
        if space != _space(db):
            raise TagConflict("rule space differs from the active image generation")
        if db.execute(
            "SELECT 1 FROM tag_runs WHERE library_id=? AND state NOT IN ('CANCELLED','PUBLISHED')",
            (self.identity,),
        ).fetchone():
            raise TagConflict("finish or cancel the active run first")
        run_id = uuid4().hex
        chosen = {}
        entries = []
        for key, rule in specs.items():
            row = db.execute(_PRIOR + " WHERE t.system_key=?", (key,)).fetchone()
            if not row or not row["active"] or row["kind"] != "SYSTEM":
                raise TagConflict("inactive or unknown system tag")
            tag = row["tag_id"]
            if (
                not force
                and row["enabled"]
                and row["package_enabled"]
                and row["definition_version"] == row["rule_definition"]
                and row["state"] == "PUBLISHED"
                and row["rule_version"] == row["batch_version"]
                and (row["generation_id"], row["space_id"], row["processor_id"])
                == (space.generation_id, space.space_id, space.processor_id)
                and db.execute(
                    "SELECT 1 FROM tag_run_rules WHERE batch_id=? AND tag_id=? AND rule_json=?",
                    (row["published_batch_id"], tag, rule),
                ).fetchone()
            ):
                continue
            chosen[tag] = rule
            entries.append((run_id, tag, row["definition_version"], rule, json.dumps(tuple(row))))
        if not chosen:
            return ""
        # Revoke a consumer that may be computing outside its transaction.
        db.execute(
            "UPDATE tag_incremental_state SET lease_token=NULL,lease_until=NULL WHERE singleton=1"
        )
        version = _version(chosen, space)
        db.execute("INSERT INTO tag_rule_packages VALUES(?,?,0)", (run_id, version))
        db.execute(
            "INSERT INTO tag_batches VALUES(?,?,'STAGING',?,?,?,?)",
            (run_id, run_id, version, space.space_id, space.generation_id, space.processor_id),
        )
        db.execute(
            """INSERT INTO tag_runs(batch_id,library_id,dimension,state,phase,upper_id)
                      VALUES(?,?,?,'READY','PREPARE',?)""",
            (run_id, self.identity, space.dimension, _upper(db)),
        )
        db.executemany(
            """INSERT INTO tag_run_rules
            (batch_id,tag_id,definition_version,rule_json,prior_json) VALUES(?,?,?,?,?)""",
            entries,
        )
        return run_id

    def _get(self, db, run_id):
        _check_library(db, self.identity)
        row = db.execute(
            """SELECT x.*,b.package_id,b.state AS batch_state,b.generation_id,
            b.space_id,b.processor_id,b.rule_version,p.rule_version AS package_version,
            p.enabled AS package_enabled FROM tag_runs x JOIN tag_batches b USING(batch_id)
            JOIN tag_rule_packages p USING(package_id) WHERE x.batch_id=? AND x.library_id=?""",
            (run_id, self.identity),
        ).fetchone()
        if row is None:
            raise TagConflict("unknown run")
        result = dict(row)
        result["rule_errors"] = {
            i: reason
            for i, reason in db.execute(
                "SELECT tag_id,failure FROM tag_run_rules WHERE batch_id=? AND failure IS NOT NULL",
                (run_id,),
            )
        }
        return result

    def status(self, run_id):
        with self.catalog.read_snapshot() as db:
            row = self._get(db, run_id)
            row.pop("lease_token")
            return row

    def rule_status(self, run_id):
        """Per-rule outcome. A shared scan never switches a failed rule's pointer."""
        with self.catalog.read_snapshot() as db:
            run = self._get(db, run_id)
            return {
                tag: {
                    "version": hashlib.sha256(recipe.encode()).hexdigest(),
                    "state": "FAILED" if error else run["state"],
                    "error": error,
                    "current": published == run_id,
                }
                for tag, recipe, error, published in db.execute(
                    """SELECT rr.tag_id,rr.rule_json,rr.failure,r.published_batch_id
                          FROM tag_run_rules rr LEFT JOIN tag_rules r ON r.tag_id=rr.tag_id
                          WHERE rr.batch_id=?""",
                    (run_id,),
                )
            }

    def active(self):
        with self.catalog.read_snapshot() as db:
            _check_library(db, self.identity)
            row = db.execute(
                "SELECT batch_id FROM tag_runs WHERE library_id=? AND state NOT IN ('CANCELLED','PUBLISHED')",
                (self.identity,),
            ).fetchone()
            return row[0] if row else None

    def _control(self, run_id, allowed, state):
        with self.catalog.write() as db:
            self._control_in(db, run_id, allowed, state)
        self.close()
        self._verified = None

    def _control_in(self, db, run_id, allowed, state):
        row = self._get(db, run_id)
        if row["state"] == state:
            return
        if row["state"] not in allowed:
            raise TagConflict("invalid tag run transition")
        db.execute(
            """UPDATE tag_runs SET state=?,lease_token=NULL,lease_until=NULL,
            attempts=0,run_after=0,error=NULL WHERE batch_id=?""",
            (state, run_id),
        )
        if state == "CANCELLED":
            db.execute(
                "UPDATE tag_batches SET state='FAILED' WHERE batch_id=? AND state='STAGING'",
                (run_id,),
            )
        elif row["state"] == "BLOCKED":
            # A failed first preparation has no staged photo coverage to
            # reuse. Let an explicitly retried encoder supply corrected output.
            if (
                row["phase"] == "PREPARE"
                and not db.execute(
                    "SELECT 1 FROM tag_coverage WHERE batch_id=? LIMIT 1", (run_id,)
                ).fetchone()
            ):
                db.execute("UPDATE tag_run_rules SET failure=NULL WHERE batch_id=?", (run_id,))
            db.execute(
                """UPDATE tag_runs SET phase='PREPARE',cursor_id=0,processed=0,restarts=0,
                missing=0,failed=0 WHERE batch_id=?""",
                (run_id,),
            )

    def close(self):
        """Release any transient Lance locator without changing persisted state."""
        reader, self._reader = self._reader, None
        self._prototypes = None
        if reader is not None and hasattr(reader, "close"):
            reader.close()

    def pause(self, run_id):
        self._control(run_id, {"READY", "RETRY", "RUNNING"}, "PAUSED")

    def resume(self, run_id):
        self._control(run_id, {"PAUSED"}, "READY")

    def retry(self, run_id):
        self._control(run_id, {"BLOCKED", "RETRY"}, "READY")

    def cancel(self, run_id):
        self._control(run_id, {"READY", "PAUSED", "RETRY", "BLOCKED", "RUNNING"}, "CANCELLED")

    def prune(self, run_id, *, limit=256):
        """Explicitly reclaim one page of a cancelled or fully superseded run.

        Return True when the final metadata was removed. Never cascade a large
        batch in one transaction or touch shared packages with active readers.
        """
        if not 1 <= limit <= 1024:
            raise ValueError("invalid cleanup page")
        with self.catalog.write() as db:
            row = self._get(db, run_id)
            if (
                row["batch_state"] not in ("FAILED", "RETIRED")
                or row["package_id"] != run_id
                or db.execute(
                    "SELECT 1 FROM tag_rules WHERE published_batch_id=?", (run_id,)
                ).fetchone()
            ):
                raise TagConflict("batch still in use")
            for table in ("asset_tags", "tag_ocr_evidence", "tag_coverage"):
                changed = db.execute(
                    f"""DELETE FROM {table} WHERE rowid IN
                    (SELECT rowid FROM {table} WHERE batch_id=? LIMIT ?)""",
                    (run_id, limit),
                ).rowcount
                if changed:
                    return False
            db.execute("DELETE FROM tag_batches WHERE batch_id=?", (run_id,))
            db.execute("DELETE FROM tag_rule_packages WHERE package_id=?", (run_id,))
            return True

    def step(self, run_id):
        """Advance at most one prompt chunk, vector page or verification page."""
        if self.should_yield():
            return self.status(run_id)
        # A revoked SQLite lease fences writes, but cannot stop a Lance read
        # already in progress. Keep actual execution exclusive until it returns.
        try:
            lease = acquire_tag_execution_lease(self.catalog.data_root)
        except DataRootLeaseBusy:
            return self.status(run_id)
        with lease:
            return self._step(run_id)

    def _step(self, run_id):
        token = uuid4().hex
        with self.catalog.write() as db:
            run = self._get(db, run_id)
            now = self.catalog.lease_now_ms()
            if (
                run["state"] in ("PAUSED", "CANCELLED", "PUBLISHED", "BLOCKED")
                or run["run_after"] > now
                or (run["state"] == "RUNNING" and run["lease_until"] > now)
            ):
                run.pop("lease_token")
                return run
            space = Space(
                run["generation_id"], run["space_id"], run["processor_id"], run["dimension"]
            )
            try:
                plan = _check_plan(db, run, space)
            except TagConflict as exc:
                self._stop(db, run, str(exc))
                plan = None
            if plan and run["phase"] == "VERIFY":
                self._verify(db, run, space, plan)
                plan = None
            if plan and run["state"] == "RUNNING":
                # Each unacknowledged lease consumes the same bounded failure budget.
                if run["attempts"] >= 2:
                    self._stop(db, run, "repeated lease expiry")
                    plan = None
                else:
                    db.execute(
                        "UPDATE tag_runs SET attempts=attempts+1 WHERE batch_id=?", (run_id,)
                    )
            if plan:
                db.execute(
                    """UPDATE tag_runs SET state='RUNNING',lease_token=?,lease_until=?,
                    error=NULL WHERE batch_id=?""",
                    (token, now + self.catalog.lease_seconds * 1000, run_id),
                )
        if plan:
            try:
                if run["state"] == "RUNNING":
                    self.close()
                if run["phase"] == "PREPARE":
                    self._prepare(run, space, plan, token)
                else:
                    self._scan(run, space, plan, token)
            except Exception as exc:
                # Leave process termination and a failed SQLite commit recoverable
                # from the last durable lease. Never let a late worker fail a new one.
                with self.catalog.write() as db:
                    row = self._get(db, run_id)
                    if self._owner(row, token):
                        retryable = isinstance(
                            exc, (OSError, sqlite3.OperationalError)
                        ) and not isinstance(exc, FileNotFoundError)
                        self._stop(
                            db,
                            row,
                            f"{type(exc).__name__}: {exc}"[:400],
                            retry=retryable,
                            busy=isinstance(exc, BackgroundSlotBusy),
                        )
                self.close()
        result = self.status(run_id)
        if result["state"] not in ("READY", "RUNNING") or result["phase"] == "VERIFY":
            self.close()
        return result

    def _stop(self, db, run, error, *, retry=False, busy=False):
        attempts = run["attempts"] + int(not busy)
        wait = retry and attempts < 3
        db.execute(
            """UPDATE tag_runs SET state=?,attempts=?,run_after=?,error=?,
            lease_token=NULL,lease_until=NULL WHERE batch_id=?""",
            (
                "RETRY" if wait else "BLOCKED",
                attempts,
                self.catalog.lease_now_ms() + 1000 * (2**attempts) if wait else 0,
                error,
                run["batch_id"],
            ),
        )

    def _owner(self, row, token):
        return (
            row["state"] == "RUNNING"
            and row["lease_token"] == token
            and row["lease_until"] > self.catalog.lease_now_ms()
        )

    def _current(self, db, run, space, token):
        row = self._get(db, run["batch_id"])
        if not self._owner(row, token):
            return False
        if (
            row["generation_id"],
            row["space_id"],
            row["processor_id"],
            row["dimension"],
            row["rule_version"],
            row["cursor_id"],
            row["upper_id"],
            row["phase"],
        ) != (
            space.generation_id,
            space.space_id,
            space.processor_id,
            space.dimension,
            run["rule_version"],
            run["cursor_id"],
            run["upper_id"],
            run["phase"],
        ):
            raise TagConflict("claimed task changed")
        return _check_plan(db, row, space)

    def _restart(self, db, run, reason):
        if run["restarts"] >= 3:
            self._stop(db, run, reason + "; retry when stable")
            return False
        db.execute("UPDATE tag_runs SET restarts=restarts+1 WHERE batch_id=?", (run["batch_id"],))
        run["restarts"] += 1
        return True

    @staticmethod
    def _release(db, run_id):
        db.execute(
            """UPDATE tag_runs SET state='READY',attempts=0,run_after=0,
            lease_token=NULL,lease_until=NULL WHERE batch_id=?""",
            (run_id,),
        )

    def _prepare(self, run, space, plan, token):
        prompts = list(dict.fromkeys(p for entry in plan.values() for p in entry["prompts"]))
        with self.catalog.read_snapshot() as db:
            found = _cached(db, space, prompts)
        missing = [p for p in prompts if p not in found]
        rows = []
        failures = {}
        if missing:
            texts = missing[:32]
            encoder = self.encoder_factory(self.catalog.data_root, space)
            if isinstance(encoder, QwenTextEncoder):
                # Do not wait on the Catalog writer lock while holding the GPU.
                # Each read sees the latest committed pause/cancel/lease token.
                with closing(open_readonly(self.catalog.db_path, immutable=False)) as observer:
                    encoder.cancelled = lambda: (
                        self.should_yield()
                        or not self._owner(self._get(observer, run["batch_id"]), token)
                    )
                    values = encoder.encode(texts)
            else:
                values = encoder.encode(texts)
            for prompt in texts:
                try:
                    array = _prototype(values.get(prompt), space.dimension)
                except (ValueError, TypeError):
                    for tag, rule in plan.items():
                        if prompt in rule["prompts"]:
                            failures[tag] = "invalid text vector"
                    continue
                rows.append(
                    (space.space_id, space.processor_id, space.dimension, prompt, array.tobytes())
                )
        if len(missing) <= 32:
            found.update({r[3]: np.frombuffer(r[4], dtype="<f4") for r in rows})
            for tag, rule in plan.items():
                if tag in failures:
                    continue
                try:
                    _combine({tag: rule}, found)
                except ValueError as exc:
                    failures[tag] = str(exc)
        with self.catalog.write() as db:
            current = self._current(db, run, space, token)
            if not current:
                return
            if failures and any(rule.get("trial_pack") for rule in current.values()):
                self._stop(db, run, "incomplete trial text prototypes")
                return
            db.executemany("INSERT INTO tag_text_cache VALUES(?,?,?,?,?)", rows)
            db.executemany(
                "UPDATE tag_run_rules SET failure=? WHERE batch_id=? AND tag_id=?",
                [(reason, run["batch_id"], tag) for tag, reason in failures.items()],
            )
            if not current.keys() - failures.keys():
                self._stop(db, run, "no usable text prototypes")
                return
            if len(missing) <= 32:
                db.execute("UPDATE tag_runs SET phase='SCAN' WHERE batch_id=?", (run["batch_id"],))
            self._release(db, run["batch_id"])

    def _scan(self, run, space, plan, token):
        run_id = run["batch_id"]
        size = min(self.batch_size, 2048 // len(plan))
        with self.catalog.read_snapshot() as db:
            end, inputs = _manual_page(db, space, run["cursor_id"], run["upper_id"], size)
            covered = _coverage(db, run_id, inputs)
            dependent = {
                tag
                for tag, rule in plan.items()
                if rule.get("ocr_mode", "none") != "none" or trial_dependent(rule)
            }
            evidence_rows = _evidence_rows(db, run_id, inputs, dependent)
            work = {
                i: binding
                for i, binding in inputs.items()
                if covered.get(i) != (*binding, "COMPLETE")
                or any((i, tag) not in evidence_rows for tag in dependent)
            }
            ocr = (
                read_ocr(db, work)
                if any(r.get("ocr_mode", "none") != "none" for r in plan.values())
                else {}
            )
            context_keys = {r["key"] for r in plan.values() if trial_dependent(r)}
            context = read_context(db, work, context_keys) if context_keys else {}
            expected = {i: v[2] for i, v in work.items() if v[1] is not None}
            if expected and (
                self._prototypes is None
                or self._prototypes[0] != run_id
                or self._prototypes[1].keys() != plan.keys()
            ):
                prompts = list(
                    dict.fromkeys(p for entry in plan.values() for p in entry["prompts"])
                )
                cache = _cached(db, space, prompts)
                self._prototypes = (run_id, _combine(plan, cache))
        values = {}
        scores = {}
        if expected:
            if self._reader is None or self._reader_run != run_id:
                if self._reader is not None and hasattr(self._reader, "close"):
                    self._reader.close()
                self._reader = self.reader_factory(self.catalog.data_root, space)
                self._reader_run = run_id
            before = getattr(self._reader, "invalidations", 0)
            if hasattr(self._reader, "prepare_page") and not self._reader.prepare_page():
                with self.catalog.write() as db:
                    if self._current(db, run, space, token):
                        if before != getattr(
                            self._reader, "invalidations", 0
                        ) and not self._restart(
                            db, run, "Lance version kept changing during preparation"
                        ):
                            return
                        # Metadata alone does not count as a successful vector read.
                        db.execute(
                            """UPDATE tag_runs SET state='READY',lease_token=NULL,
                            lease_until=NULL WHERE batch_id=?""",
                            (run_id,),
                        )
                return
            values = self._reader.read(expected)
            if values.keys() != expected.keys():
                raise ValueError("incomplete vector reader response")
            images = {i: v for i, v in values.items() if not isinstance(v, str)}
            scores = score_rules(images, self._prototypes[1], plan, context)
        hits = []
        coverage = []
        evidence_states = []
        for asset, binding in work.items():
            value = values.get(asset, "MISSING")
            if isinstance(value, str):
                if binding[2] is None:
                    status, error = "MISSING", "UNINDEXED"
                elif binding[1] is None:
                    status, error = "FAILED", "INVALID_INDEX_BINDING"
                else:
                    status, error = "FAILED", value
            else:
                status, error = "COMPLETE", None
                for tag, (similarity, trial_hit) in scores[asset].items():
                    matched, state = (
                        evaluate(plan[tag], similarity, ocr.get(asset))
                        if trial_hit is None
                        else (trial_hit, "READY")
                    )
                    if tag in dependent:
                        evidence_states.append((asset, run_id, tag, state))
                    if matched:
                        hits.append((asset, tag, similarity, run_id))
            coverage.append((asset, run_id, run_id, *binding, status, error))
        with self.catalog.write() as db:
            current_plan = self._current(db, run, space, token)
            if not current_plan:
                return
            if (end, inputs) != _manual_page(db, space, run["cursor_id"], run["upper_id"], size):
                self._stop(db, run, "input changed while scoring", retry=True)
                return
            if ocr and ocr != read_ocr(db, work):
                self._stop(db, run, "OCR changed while scoring", retry=True)
                return
            if context_keys and context != read_context(db, work, context_keys):
                self._stop(db, run, "trial context changed while scoring", retry=True)
                return
            db.executemany(
                "DELETE FROM tag_ocr_evidence WHERE asset_id=? AND batch_id=?",
                [(i, run_id) for i in work],
            )
            db.executemany(
                "INSERT INTO tag_ocr_evidence(asset_id,batch_id,tag_id,state) VALUES(?,?,?,?)",
                [row for row in evidence_states if row[2] in current_plan],
            )
            db.executemany(
                """DELETE FROM asset_tags WHERE asset_id=? AND batch_id=?
                              AND source='MACHINE'""",
                [(i, run_id) for i in work],
            )
            db.executemany(
                """INSERT INTO tag_coverage VALUES(?,?,?,?,?,?,?,?)
                ON CONFLICT(asset_id,package_id,batch_id) DO UPDATE SET
                input_sha256=excluded.input_sha256,artifact_id=excluded.artifact_id,
                confirmation_revision=excluded.confirmation_revision,status=excluded.status,
                error=excluded.error""",
                coverage,
            )
            db.executemany(
                """INSERT INTO asset_tags(asset_id,tag_id,source,decision,score,batch_id)
                              VALUES(?,?,'MACHINE','INCLUDE',?,?)""",
                [hit for hit in hits if hit[1] in current_plan],
            )
            done = end >= run["upper_id"]
            db.execute(
                """UPDATE tag_runs SET cursor_id=?,phase=?,processed=processed+?,
                missing=missing+?,failed=failed+? WHERE batch_id=?""",
                (
                    0 if done else end,
                    "VERIFY" if done else "SCAN",
                    len(inputs),
                    sum(r[-2] == "MISSING" for r in coverage),
                    sum(r[-2] == "FAILED" for r in coverage),
                    run_id,
                ),
            )
            self._release(db, run_id)
        if done:
            self._verified = None

    def _verify(self, db, run, space, plan):
        """Fence a paged reconciliation pass against both local and other writers.

        No WAL snapshot spans steps. A new connection, a restart or any intervening
        write restarts verification only. Already verified vectors remain reusable.
        """
        run_id = run["batch_id"]
        stamp = (run_id, db.total_changes, db.execute("PRAGMA data_version").fetchone()[0])
        cursor = run["cursor_id"] if self._verified == stamp else 0
        if (
            run["cursor_id"]
            and not cursor
            and not self._restart(db, run, "catalog kept changing during verification")
        ):
            return
        upper = max(run["upper_id"], _upper(db))
        end, inputs = _manual_page(db, space, cursor, upper, self.batch_size)
        covered = _coverage(db, run_id, inputs)
        dependent = {
            tag
            for tag, rule in plan.items()
            if rule.get("ocr_mode", "none") != "none" or trial_dependent(rule)
        }
        evidence_rows = _evidence_rows(db, run_id, inputs, dependent)
        if any(
            i not in covered
            or covered[i][:3] != v
            or (
                covered[i][3] == "COMPLETE"
                and any((i, tag) not in evidence_rows for tag in dependent)
            )
            for i, v in inputs.items()
        ):
            if not self._restart(db, run, "inputs kept changing during reconciliation"):
                return
            # Late confirmation or a changed input. Scan skips exact COMPLETE
            # matches, including all unaffected pages before and after the gap.
            db.execute(
                """UPDATE tag_runs SET phase='SCAN',upper_id=?,cursor_id=0,processed=0,
                missing=0,failed=0 WHERE batch_id=?""",
                (upper, run_id),
            )
            self._verified = None
            return
        count = (run["processed"] if cursor else 0) + len(inputs)
        missing = (run["missing"] if cursor else 0) + sum(
            row[3] == "MISSING" and row[2] is None for row in covered.values()
        )
        # Old in-flight runs recorded an absent Lance row as MISSING with a revision.
        # That index entry still exists and must block publication.
        failed = (run["failed"] if cursor else 0) + sum(
            row[3] == "FAILED" or (row[3] == "MISSING" and row[2] is not None)
            for row in covered.values()
        )
        db.execute(
            "UPDATE tag_runs SET cursor_id=?,upper_id=?,processed=?,missing=?,failed=? WHERE batch_id=?",
            (end, upper, count, missing, failed, run_id),
        )
        if end < upper:
            self._verified = (run_id, db.total_changes, stamp[2])
            return
        self._verified = None
        if failed:
            self._stop(db, run, "incomplete inputs; retry after repair")
            return
        _publish(db, run_id, plan)


def _combine(plan, cache):
    result = {}
    for tag, rule in plan.items():
        vectors = [cache[p] for p in rule["prompts"]]
        if rule.get("trial"):
            result[tag] = []
            for start in range(0, len(vectors), 3):
                mean = np.mean(vectors[start : start + 3], axis=0, dtype=np.float64)
                norm = float(np.linalg.norm(mean))
                if norm <= 1e-8:
                    raise ValueError("opposing prompts have no valid mean")
                result[tag].append((mean / norm).tolist())
        elif rule["method"] == "visual-mean-v1":
            mean = np.mean(vectors, axis=0, dtype=np.float64)
            norm = float(np.linalg.norm(mean))
            if norm <= 1e-8:
                raise ValueError("opposing prompts have no valid mean")
            result[tag] = [(mean / norm).tolist()]
        elif rule["method"] == "visual-max-v1":
            result[tag] = [v.tolist() for v in vectors]
        else:
            raise TagConflict("unknown prototype recipe")
    return result


def _prototype(value, dimension):
    arr = np.asarray(value, dtype="<f4")
    if (
        arr.shape != (dimension,)
        or not np.isfinite(arr).all()
        or abs(float(np.linalg.norm(arr)) - 1) > 0.002
    ):
        raise ValueError("invalid cached text prototype")
    return arr


def _cached(db, space, prompts):
    marks = ",".join("?" for _ in prompts)
    rows = db.execute(
        f"""SELECT prompt,vector FROM tag_text_cache
        WHERE space_id=? AND processor_id=? AND dimension=? AND prompt IN ({marks})""",
        (space.space_id, space.processor_id, space.dimension, *prompts),
    )
    return {p: _prototype(np.frombuffer(blob, dtype="<f4"), space.dimension) for p, blob in rows}


# Limit the primary-key window before testing visibility. Even a page containing
# only missing files or videos is finite and advances the durable cursor.
# C1 keyset pages and C2 sparse IDs must apply identical visibility and binding checks.
_INPUT_ROWS = f"""SELECT a.asset_id,a.sha256,
 a.state='ACTIVE' AND EXISTS (SELECT 1 FROM file_locations l WHERE l.asset_id=a.asset_id
    AND l.availability='PRESENT' AND {image_location_sql("l")})
 AND NOT EXISTS (SELECT 1 FROM asset_retention_barriers z WHERE z.asset_id=a.asset_id),
 ar.artifact_id,e.confirmation_revision
FROM page a
LEFT JOIN index_entries e ON e.space_id=? AND e.generation_id=? AND e.asset_id=a.asset_id
LEFT JOIN artifacts ar ON ar.artifact_id=e.artifact_id AND ar.input_revision=a.sha256
 AND e.state='CONFIRMED' AND ar.artifact_type='embedding' AND ar.artifact_revision='embedding.v1'
 AND ar.lifecycle_state='PUBLISHED' AND ar.space_id=e.space_id AND ar.processor_id=? AND ar.dimension=?
 AND EXISTS (SELECT 1 FROM jobs j WHERE j.job_id=ar.job_id
    AND j.subject_type='asset' AND j.subject_id=CAST(a.asset_id AS TEXT))
ORDER BY a.asset_id"""


def _input_rows(db, space, selection, params):
    return db.execute(
        f"WITH page AS MATERIALIZED (SELECT asset_id,sha256,state FROM assets WHERE {selection}) "
        + _INPUT_ROWS,
        (*params, space.space_id, space.generation_id, space.processor_id, space.dimension),
    ).fetchall()


def _page(db, space, after, upper, size, *, keep_index_revision=False):
    rows = _input_rows(
        db, space, "asset_id>? AND asset_id<=? ORDER BY asset_id LIMIT ?", (after, upper, size)
    )
    end = rows[-1][0] if len(rows) == size else upper
    return end, {
        i: (sha, artifact, revision if artifact or keep_index_revision else None)
        for i, sha, visible, artifact, revision in rows
        if visible
    }


def _manual_page(db, space, after, upper, size):
    # The raw revision is non-null for any entry in the active generation, even
    # if its artifact cannot be used. Only the manual run needs that distinction.
    return _page(db, space, after, upper, size, keep_index_revision=True)


def _evidence_rows(db, run_id, inputs, dependent):
    if not inputs or not dependent:
        return set()
    marks = ",".join("?" for _ in inputs)
    return {
        (row[0], row[1])
        for row in db.execute(
            f"SELECT asset_id,tag_id FROM tag_ocr_evidence WHERE batch_id=? AND asset_id IN ({marks})",
            (run_id, *inputs),
        )
        if row[1] in dependent
    }


def _coverage(db, run_id, inputs):
    if not inputs:
        return {}
    marks = ",".join("?" for _ in inputs)
    return {
        row[0]: tuple(row[1:])
        for row in db.execute(
            f"""SELECT asset_id,input_sha256,artifact_id,confirmation_revision,status FROM tag_coverage
        WHERE batch_id=? AND package_id=? AND asset_id IN ({marks})""",
            (run_id, run_id, *inputs),
        )
    }


def _publish(db, run_id, plan):
    old = {
        r[0]
        for r in db.execute(
            """SELECT DISTINCT published_batch_id FROM tag_rules
        WHERE tag_id IN (SELECT tag_id FROM tag_run_rules WHERE batch_id=? AND failure IS NULL)
        AND published_batch_id IS NOT NULL""",
            (run_id,),
        )
    }
    db.execute("UPDATE tag_rule_packages SET enabled=1 WHERE package_id=?", (run_id,))
    db.execute("UPDATE tag_batches SET state='PUBLISHED' WHERE batch_id=?", (run_id,))
    db.execute(
        """INSERT INTO tag_rules(tag_id,package_id,definition_version,published_batch_id,enabled)
        SELECT tag_id,batch_id,definition_version,batch_id,1 FROM tag_run_rules WHERE batch_id=? AND failure IS NULL
        ON CONFLICT(tag_id) DO UPDATE SET package_id=excluded.package_id,
        definition_version=excluded.definition_version,published_batch_id=excluded.published_batch_id,
        enabled=1""",
        (run_id,),
    )
    db.executemany(
        "UPDATE tags SET member_version=member_version+1 WHERE tag_id=?", [(t,) for t in plan]
    )
    db.executemany(
        """UPDATE tag_batches SET state='RETIRED' WHERE batch_id=?
        AND NOT EXISTS (SELECT 1 FROM tag_rules WHERE published_batch_id=tag_batches.batch_id)""",
        [(b,) for b in old],
    )
    db.execute("UPDATE tag_runs SET state='PUBLISHED',error=NULL WHERE batch_id=?", (run_id,))
