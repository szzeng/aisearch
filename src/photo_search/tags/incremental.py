"""Bounded, opt-in incremental tagging over already published rules."""

from __future__ import annotations

import json
from uuid import uuid4

from photo_search.config import catalog_db_path
from photo_search.indexing.store import ASSET_SCALAR_INDEX
from photo_search.runtime.background_slot import foreground_model_waiting
from photo_search.runtime.data_root_lease import DataRootLeaseBusy, acquire_tag_execution_lease
from photo_search.tags import TagConflict, library_identity, trial_allowed
from photo_search.tags.evidence import evaluate, read_ocr
from photo_search.tags.runs import _cached, _combine, _input_rows, _page, _space
from photo_search.tags.scoring import LanceReader, _unit, score
from photo_search.tags.trial_context import read_context
from photo_search.tags.trial_rules import manual_trial_512
from photo_search.tags.trial_scoring import dependent as trial_dependent
from photo_search.tags.trial_scoring import score_rules


class _YieldBatch(Exception):
    """Return the lease without consuming an attempt."""


class _PreparingPage(_YieldBatch):
    """A bounded page of the fallback locator is ready."""


class SparseLanceReader(LanceReader):
    """Use scalar predicates, or the shared paged locator for a large unindexed tail."""

    def __init__(self, root, space):
        super().__init__(root, space)
        self.paged = False

    def _needs_locator(self):
        if self.dataset.count_rows() <= 4096:
            return False
        try:
            info = self.dataset.stats.index_stats(ASSET_SCALAR_INDEX)
            return info["index_type"] != "BTree" or info["num_unindexed_rows"] > 4096
        except (ValueError, RuntimeError, OSError, KeyError, TypeError):
            return True

    def _by_position(self, expected):
        self.paged = True
        if not self.prepare_page():
            if self.invalidations >= 3:
                raise _YieldBatch
            raise _PreparingPage
        invalidations = self.invalidations
        try:
            return super().read(expected)
        except OSError:
            if self.invalidations != invalidations:
                raise _YieldBatch from None
            raise

    def read(self, expected):
        if any(
            type(i) is not int or i <= 0 or type(r) is not int or r < 0 for i, r in expected.items()
        ):
            raise ValueError("invalid vector identity")
        if not expected:
            return {}
        self._refresh()
        if self.paged or self._needs_locator():
            return self._by_position(expected)
        fields = [
            "asset_id",
            "visible",
            "space_id",
            "generation_id",
            "record_id",
            "artifact_revision",
            "projection_revision",
            "vector",
        ]
        predicate = "asset_id IN (" + ",".join(str(i) for i in sorted(expected)) + ")"
        result = {i: "MISSING" for i in expected}
        seen = set()
        count = 0
        for batch in self.dataset.to_batches(
            columns=fields,
            filter=predicate,
            batch_size=256,
            batch_readahead=1,
            fragment_readahead=1,
            late_materialization=["vector"],
        ):
            for row in batch.to_pylist():
                count += 1
                if count > 2 * len(expected):
                    return self._by_position(expected)
                asset = row["asset_id"]
                if asset not in expected:
                    raise ValueError("unexpected Lance row")
                if asset in seen:
                    result[asset] = "DUPLICATE"
                    continue
                seen.add(asset)
                if (
                    row["generation_id"] != self.space.generation_id
                    or row["space_id"] != self.space.space_id
                    or row["record_id"] != f"{self.space.generation_id}:{asset}"
                    or row["artifact_revision"] != "embedding.v1"
                ):
                    result[asset] = "IDENTITY_MISMATCH"
                elif row["visible"] is not True:
                    result[asset] = "NOT_VISIBLE"
                elif row["projection_revision"] != expected[asset]:
                    result[asset] = "REVISION_MISMATCH"
                else:
                    try:
                        result[asset] = _unit(
                            row["vector"], self.space.dimension, require_unit=True
                        ).tolist()
                    except (ValueError, TypeError):
                        result[asset] = "INVALID_VECTOR"
        if self.dataset.version != self.dataset.latest_version:
            raise _YieldBatch
        return result


def _plan(db, space):
    rows = db.execute(
        """SELECT t.tag_id,r.published_batch_id,rr.rule_json
        FROM tags t JOIN tag_rules r ON r.tag_id=t.tag_id
        JOIN tag_rule_packages p ON p.package_id=r.package_id
        JOIN tag_batches b ON b.batch_id=r.published_batch_id AND b.package_id=r.package_id
        JOIN tag_runs x ON x.batch_id=b.batch_id AND x.state='PUBLISHED'
          AND x.library_id=(SELECT identity FROM tag_library_identity) AND x.dimension=?
        JOIN tag_run_rules rr ON rr.batch_id=b.batch_id AND rr.tag_id=t.tag_id
        WHERE t.kind='SYSTEM' AND t.active=1 AND r.enabled=1 AND p.enabled=1
        AND r.definition_version=t.definition_version AND rr.definition_version=t.definition_version
        AND b.package_id=b.batch_id AND rr.failure IS NULL AND b.state='PUBLISHED' AND b.rule_version=p.rule_version
        AND b.generation_id=? AND b.space_id=? AND b.processor_id=?
        ORDER BY t.tag_id""",
        (space.dimension, space.generation_id, space.space_id, space.processor_id),
    ).fetchall()
    return {r[0]: (r[1], r[2]) for r in rows}


def _inputs(db, space, ids):
    marks = ",".join("?" for _ in ids)
    return {
        asset: (sha, artifact, revision if artifact else None)
        for asset, sha, visible, artifact, revision in _input_rows(
            db, space, f"asset_id IN ({marks})", ids
        )
        if visible
    }


def _needed(db, inputs, plan, recipes):
    """Use the same coverage test for reconciliation, ordinary and OCR-only signals."""
    ids = [asset for asset, binding in inputs.items() if binding[1] is not None]
    if not ids:
        return {}
    batches = tuple(dict.fromkeys(value[0] for value in plan.values()))
    where = (
        " WHERE asset_id IN ("
        + ",".join("?" for _ in ids)
        + ") AND batch_id IN ("
        + ",".join("?" for _ in batches)
        + ")"
    )
    params = (*ids, *batches)
    coverage = {
        (row[0], row[1]): tuple(row[2:])
        for row in db.execute(
            "SELECT asset_id,batch_id,input_sha256,artifact_id,confirmation_revision,status"
            " FROM tag_coverage" + where,
            params,
        )
    }
    dependent = {
        tag
        for tag, r in recipes.items()
        if r.get("ocr_mode", "none") != "none" or trial_dependent(r)
    }
    evidence = set()
    if dependent:
        evidence = {
            tuple(row)
            for row in db.execute(
                "SELECT asset_id,batch_id,tag_id FROM tag_ocr_evidence" + where, params
            )
        }
    needed = {}
    for asset in ids:
        for tag, (batch, _) in plan.items():
            if coverage.get((asset, batch)) != (*inputs[asset], "COMPLETE") or (
                tag in dependent and (asset, batch, tag) not in evidence
            ):
                needed.setdefault(asset, set()).add(tag)
    return needed


def _reconcile(db, state, space, plan, recipes, size):
    upper = state["reconcile_upper"]
    end, inputs = _page(db, space, state["reconcile_cursor"], upper, size)
    missing = _needed(db, inputs, plan, recipes)
    # Retire failures from a previous space and re-arm only actual gaps.
    db.executemany(
        "DELETE FROM tag_incremental_queue WHERE asset_id=? AND error IS NOT NULL",
        [(i,) for i in inputs if i not in missing],
    )
    db.executemany("INSERT INTO tag_incremental_signal VALUES(?,1)", [(i,) for i in missing])
    db.execute(
        "UPDATE tag_incremental_state SET reconcile_cursor=?,reconcile_upper=? WHERE singleton=1",
        (None, None) if end >= upper else (end, upper),
    )


def _prototypes(db, space, plan, recipes, needed):
    # C1 shares coverage within one published batch. A missing text prototype
    # blocks that batch only; never mark partial coverage complete.
    by_batch = {}
    for tag in set().union(*needed.values()):
        by_batch.setdefault(plan[tag][0], {})[tag] = recipes[tag]
    prototypes = {}
    for rules in by_batch.values():
        prompts = list(dict.fromkeys(p for r in rules.values() for p in r["prompts"]))
        try:
            prototypes.update(_combine(rules, _cached(db, space, prompts)))
        except (KeyError, ValueError, TagConflict):
            continue
    return prototypes


def _store(db, asset, binding, plan, outcomes):
    batches = set()
    for tag, (similarity, hit, evidence) in outcomes.items():
        batch = plan[tag][0]
        batches.add(batch)
        db.execute(
            "DELETE FROM asset_tags WHERE asset_id=? AND tag_id=? AND batch_id=? AND source='MACHINE'",
            (asset, tag, batch),
        )
        if hit:
            db.execute(
                "INSERT INTO asset_tags(asset_id,tag_id,source,decision,score,batch_id) "
                "VALUES(?,?,'MACHINE','INCLUDE',?,?)",
                (asset, tag, similarity, batch),
            )
        if evidence is not None:
            db.execute(
                "INSERT OR REPLACE INTO tag_ocr_evidence(asset_id,batch_id,tag_id,state) VALUES(?,?,?,?)",
                (asset, batch, tag, evidence),
            )
    for batch in batches:
        db.execute(
            """INSERT INTO tag_coverage VALUES(?,?,?,?,?,?, 'COMPLETE',NULL)
            ON CONFLICT(asset_id,package_id,batch_id) DO UPDATE SET input_sha256=excluded.input_sha256,
            artifact_id=excluded.artifact_id,confirmation_revision=excluded.confirmation_revision,
            status='COMPLETE',error=NULL""",
            (asset, batch, batch, *binding),
        )


class IncrementalRunner:
    def __init__(
        self,
        catalog,
        *,
        batch_size=128,
        reader_factory=SparseLanceReader,
        should_yield=foreground_model_waiting,
    ):
        if type(batch_size) is not int or not 1 <= batch_size <= 256:
            raise ValueError("expected 1..256 photos")
        if catalog.db_path.resolve() != catalog_db_path(catalog.data_root).resolve():
            raise TagConflict("catalog and vector roots must belong to one library")
        self.catalog = catalog
        self.identity = library_identity(catalog.connection)
        self._locator = None
        self.batch_size, self.reader_factory, self.should_yield = (
            batch_size,
            reader_factory,
            should_yield,
        )

    def close(self):
        if self._locator is not None:
            self._locator.close()
            self._locator = None

    def configure(self, *, enabled, paused=False):
        with self.catalog.write() as db:
            self._configure_in(db, enabled=enabled, paused=paused)

    def _configure_in(self, db, *, enabled, paused=False):
        if type(enabled) is not bool or type(paused) is not bool:
            raise ValueError("expected boolean settings")
        if enabled:
            try:
                active_space = _space(db)
            except TagConflict:
                active_space = None
            if manual_trial_512(active_space):
                raise TagConflict("512D trial permits manual recognition only")
        if library_identity(db) != self.identity:
            raise TagConflict("wrong library")
        old = db.execute("SELECT enabled FROM tag_incremental_state WHERE singleton=1").fetchone()[
            0
        ]
        if enabled and not old:
            upper = db.execute("SELECT COALESCE(MAX(asset_id),0) FROM assets").fetchone()[0]
            db.execute(
                """UPDATE tag_incremental_state SET enabled=1,paused=?,lease_token=NULL,
                       lease_until=NULL,reconcile_cursor=0,reconcile_upper=? WHERE singleton=1""",
                (int(paused), upper),
            )
        else:
            db.execute(
                """UPDATE tag_incremental_state SET enabled=?,paused=?,lease_token=NULL,
                       lease_until=NULL WHERE singleton=1""",
                (int(enabled), int(paused)),
            )

    def retry(self, *, limit=256):
        with self.catalog.write() as db:
            return self._retry_in(db, limit=limit)

    def _retry_in(self, db, *, limit=256):
        if type(limit) is not int or not 1 <= limit <= 1024:
            raise ValueError("expected retry limit 1..1024")
        if library_identity(db) != self.identity:
            raise TagConflict("wrong library")
        return db.execute(
            """UPDATE tag_incremental_queue SET attempts=0,run_after=0,error=NULL,token=lower(hex(randomblob(16)))
            WHERE asset_id IN (SELECT asset_id FROM tag_incremental_queue
            WHERE run_after>0 AND error IS NOT NULL ORDER BY run_after,asset_id LIMIT ?)""",
            (limit,),
        ).rowcount

    def run_once(self) -> bool:
        """Advance one page or queue batch. False tells the caller to yield or wait."""
        if self.should_yield():
            return False
        advanced = self._run_once()
        if not advanced:
            self.close()
        return advanced

    def _run_once(self):
        now = self.catalog.lease_now_ms()
        with self.catalog.read_snapshot() as db:
            state = db.execute("SELECT * FROM tag_incremental_state WHERE singleton=1").fetchone()
            if (
                not state["enabled"]
                or state["paused"]
                or (state["lease_token"] and state["lease_until"] > now)
                or db.execute(
                    "SELECT 1 FROM tag_runs WHERE state NOT IN ('CANCELLED','PUBLISHED') AND state NOT IN ('PAUSED','BLOCKED') LIMIT 1"
                ).fetchone()
            ):
                return False
            if library_identity(db) != self.identity:
                raise TagConflict("wrong library")
            pending = db.execute(
                "SELECT 1 FROM tag_incremental_queue WHERE run_after<=? LIMIT 1", (now,)
            ).fetchone()
            reconcile = state["reconcile_cursor"] is not None
            if not pending and not reconcile:
                return False
            try:
                space = _space(db)
            except TagConflict:
                return False
            if manual_trial_512(space):
                return False
            plan = _plan(db, space)
            if not plan:
                return False
        try:
            lease = acquire_tag_execution_lease(self.catalog.data_root)
        except DataRootLeaseBusy:
            return False
        with lease:
            return self._advance(space, plan)

    def _advance(self, space, plan):
        if manual_trial_512(space):
            return False
        now = self.catalog.lease_now_ms()
        token = uuid4().hex
        with self.catalog.write() as db:
            state = db.execute("SELECT * FROM tag_incremental_state WHERE singleton=1").fetchone()
            if (
                not state["enabled"]
                or state["paused"]
                or (state["lease_token"] and state["lease_until"] > now)
                or db.execute(
                    "SELECT 1 FROM tag_runs WHERE state NOT IN ('CANCELLED','PUBLISHED') AND state NOT IN ('PAUSED','BLOCKED') LIMIT 1"
                ).fetchone()
            ):
                return False
            if (
                library_identity(db) != self.identity
                or _space(db) != space
                or _plan(db, space) != plan
            ):
                return False
            recipes = {tag: json.loads(value[1]) for tag, value in plan.items()}
            trial = any(rule.get("trial_pack") for rule in recipes.values())
            if trial and not trial_allowed(db):
                return False
            if state["reconcile_cursor"] is not None:
                _reconcile(db, state, space, plan, recipes, self.batch_size)
            rows = db.execute(
                "SELECT asset_id,token,attempts FROM tag_incremental_queue WHERE run_after<=? ORDER BY run_after,asset_id LIMIT ?",
                (now, self.batch_size),
            ).fetchall()
            if not rows:
                return True
            db.execute(
                "UPDATE tag_incremental_state SET lease_token=?,lease_until=? WHERE singleton=1",
                (token, now + self.catalog.lease_seconds * 1000),
            )
        ids = [row[0] for row in rows]
        try:
            with self.catalog.read_snapshot() as db:
                inputs = _inputs(db, space, ids)
                needed = _needed(db, inputs, plan, recipes)
                ocr = read_ocr(
                    db,
                    [
                        asset
                        for asset, tags in needed.items()
                        if any(recipes[tag].get("ocr_mode", "none") != "none" for tag in tags)
                    ],
                )
                prototypes = _prototypes(db, space, plan, recipes, needed)
                context_keys = {r["key"] for r in recipes.values() if trial_dependent(r)}
                context = read_context(db, needed, context_keys) if context_keys else {}
            outcomes, errors = self._score(space, inputs, needed, recipes, ocr, prototypes, context)
            if self.should_yield():
                raise _YieldBatch
            with self.catalog.write() as db:
                if not self._owns(db, token):
                    self._release(db, token)
                    return False
                if (
                    (trial and not trial_allowed(db))
                    or _space(db) != space
                    or _plan(db, space) != plan
                ):
                    self._release(db, token)
                    return False
                current = _inputs(db, space, ids)
                current_ocr = read_ocr(db, ocr)
                current_context = read_context(db, needed, context_keys) if context_keys else {}
                changed = set()
                for asset, queue_token, attempts in rows:
                    row = db.execute(
                        "SELECT token FROM tag_incremental_queue WHERE asset_id=?", (asset,)
                    ).fetchone()
                    if (
                        not row
                        or row[0] != queue_token
                        or current.get(asset) != inputs.get(asset)
                        or current_ocr.get(asset) != ocr.get(asset)
                        or current_context.get(asset) != context.get(asset)
                    ):
                        continue
                    if asset in outcomes:
                        _store(db, asset, inputs[asset], plan, outcomes[asset])
                        changed.update(outcomes[asset])
                    if asset in errors:
                        self._fail(db, asset, queue_token, attempts, errors[asset])
                    else:
                        # Invisible or unconfirmed rows wake on a fresh receipt or location.
                        db.execute("DELETE FROM tag_incremental_queue WHERE asset_id=?", (asset,))
                db.executemany(
                    "UPDATE tags SET member_version=member_version+1 WHERE tag_id=?",
                    [(tag,) for tag in changed],
                )
                self._release(db, token)
            return True
        except _YieldBatch as pause:
            with self.catalog.write() as db:
                self._release(db, token)
            return isinstance(pause, _PreparingPage)
        except Exception as exc:
            # Any partial writes rolled back with the failed transaction. Preserve
            # notifications received in the meantime and leave no paths or OCR in errors.
            with self.catalog.write() as db:
                if self._owns(db, token):
                    for asset, queue_token, attempts in rows:
                        self._fail(db, asset, queue_token, attempts, type(exc).__name__)
                    self._release(db, token)
            return True

    def _owns(self, db, token):
        return (
            library_identity(db) == self.identity
            and db.execute(
                """SELECT 1 FROM tag_incremental_state WHERE singleton=1 AND enabled=1 AND paused=0
            AND lease_token=? AND lease_until>? AND NOT EXISTS
            (SELECT 1 FROM tag_runs WHERE state NOT IN ('CANCELLED','PUBLISHED') AND state NOT IN ('PAUSED','BLOCKED'))""",
                (token, self.catalog.lease_now_ms()),
            ).fetchone()
            is not None
        )

    @staticmethod
    def _release(db, token):
        db.execute(
            "UPDATE tag_incremental_state SET lease_token=NULL,lease_until=NULL WHERE singleton=1 AND lease_token=?",
            (token,),
        )

    def _score(self, space, inputs, needed, recipes, ocr, prototypes, context):
        """One sparse vector request, then group by the exact rules each asset needs."""
        expected = {i: inputs[i][2] for i, tags in needed.items() if tags & prototypes.keys()}
        vectors = {}
        if expected:
            if self._locator is not None and self._locator.space != space:
                self.close()
            reader = self._locator or self.reader_factory(self.catalog.data_root, space)
            try:
                vectors = reader.read(expected)
            finally:
                if getattr(reader, "paged", False):
                    self._locator = reader
                else:
                    reader.close()
            if self.should_yield():
                raise _YieldBatch
            if vectors.keys() != expected.keys():
                raise ValueError("incomplete vector reader response")
        groups, errors = {}, {}
        for asset, tags in needed.items():
            available = frozenset(tags & prototypes.keys())
            if tags != available:
                errors[asset] = "TEXT_PROTOTYPE_UNAVAILABLE"
            if not available:
                continue
            if isinstance(vectors[asset], str):
                errors[asset] = vectors[asset]
                continue
            groups.setdefault(available, {})[asset] = vectors[asset]
        outcomes = {}
        for tags, images in groups.items():
            scores = score_rules(
                images, {tag: prototypes[tag] for tag in tags}, recipes, context, scorer=score
            )
            for asset, values in scores.items():
                outcomes[asset] = {}
                for tag, (similarity, trial_hit) in values.items():
                    rule = recipes[tag]
                    hit, state = (
                        evaluate(rule, similarity, ocr.get(asset))
                        if trial_hit is None
                        else (trial_hit, "READY")
                    )
                    evidence = (
                        state
                        if rule.get("ocr_mode", "none") != "none" or trial_dependent(rule)
                        else None
                    )
                    outcomes[asset][tag] = similarity, hit, evidence
        return outcomes, errors

    def _fail(self, db, asset, token, attempts, error):
        attempts = min(attempts + 1, 3)
        run_after = (
            9223372036854775807
            if attempts >= 3
            else self.catalog.lease_now_ms() + 1000 * 2**attempts
        )
        db.execute(
            "UPDATE tag_incremental_queue SET attempts=?,run_after=?,error=? WHERE asset_id=? AND token=?",
            (attempts, run_after, error, asset, token),
        )
