-- A manual run shares vector coverage, but each (batch_id,tag_id) has
-- its own recipe, failure status and independently replaceable rule pointer.
CREATE TABLE tag_runs (
    batch_id TEXT PRIMARY KEY NOT NULL REFERENCES tag_batches(batch_id) ON DELETE CASCADE,
    library_id TEXT NOT NULL,
    dimension INTEGER NOT NULL CHECK(dimension > 0),
    state TEXT NOT NULL CHECK(state IN ('READY','RUNNING','PAUSED','BLOCKED','RETRY','CANCELLED','PUBLISHED')),
    phase TEXT NOT NULL CHECK(phase IN ('PREPARE','SCAN','VERIFY')),
    upper_id INTEGER NOT NULL CHECK(upper_id >= 0),
    cursor_id INTEGER NOT NULL DEFAULT 0 CHECK(cursor_id >= 0),
    processed INTEGER NOT NULL DEFAULT 0 CHECK(processed >= 0),
    missing INTEGER NOT NULL DEFAULT 0 CHECK(missing >= 0),
    failed INTEGER NOT NULL DEFAULT 0 CHECK(failed >= 0),
    attempts INTEGER NOT NULL DEFAULT 0 CHECK(attempts >= 0),
    restarts INTEGER NOT NULL DEFAULT 0 CHECK(restarts >= 0),
    run_after INTEGER NOT NULL DEFAULT 0,
    lease_token TEXT,
    lease_until INTEGER,
    error TEXT,
    CHECK((state='RUNNING' AND lease_token IS NOT NULL AND lease_until IS NOT NULL)
       OR (state<>'RUNNING' AND lease_token IS NULL AND lease_until IS NULL))
);
CREATE UNIQUE INDEX idx_tag_runs_active ON tag_runs(library_id)
    WHERE state NOT IN ('CANCELLED','PUBLISHED');
CREATE TABLE tag_run_rules (
    batch_id TEXT NOT NULL REFERENCES tag_runs(batch_id) ON DELETE CASCADE,
    tag_id INTEGER NOT NULL REFERENCES tags(tag_id) ON DELETE RESTRICT,
    definition_version INTEGER NOT NULL,
    rule_json TEXT NOT NULL,
    prior_json TEXT NOT NULL,
    failure TEXT,
    PRIMARY KEY(batch_id,tag_id)
);
CREATE TABLE tag_text_cache (
    space_id TEXT NOT NULL,
    processor_id TEXT NOT NULL,
    dimension INTEGER NOT NULL,
    prompt TEXT NOT NULL,
    vector BLOB NOT NULL CHECK(length(vector)=4*dimension),
    PRIMARY KEY(space_id,processor_id,dimension,prompt)
);
CREATE INDEX idx_tag_rules_published ON tag_rules(published_batch_id);
CREATE INDEX idx_tag_batches_state ON tag_batches(state,batch_id);

-- A replacement package must be able to stage hits without changing the old
-- published pointer. The extra branch only permits explicitly enrolled tags.
DROP TRIGGER tag_machine_insert_guard;
CREATE TRIGGER tag_machine_insert_guard BEFORE INSERT ON asset_tags
WHEN NEW.source='MACHINE' AND NOT EXISTS (
    SELECT 1 FROM tags t JOIN tag_batches b ON b.batch_id=NEW.batch_id
    WHERE t.tag_id=NEW.tag_id AND t.kind='SYSTEM' AND (
        EXISTS (SELECT 1 FROM tag_rules r WHERE r.tag_id=t.tag_id AND r.package_id=b.package_id)
        OR (b.state='STAGING' AND EXISTS (
            SELECT 1 FROM tag_run_rules rr JOIN tag_runs x USING(batch_id)
            WHERE rr.batch_id=b.batch_id AND rr.tag_id=t.tag_id
              AND rr.definition_version=t.definition_version AND x.state='RUNNING'))
    ))
BEGIN SELECT RAISE(ABORT,'machine tag requires matching system rule and batch'); END;
