-- C2 is opt-in. Enabling takes a bounded reconciliation snapshot; no migration backfill.
CREATE TABLE tag_incremental_state (
    singleton INTEGER PRIMARY KEY CHECK(singleton=1),
    enabled INTEGER NOT NULL DEFAULT 0 CHECK(enabled IN (0,1)),
    paused INTEGER NOT NULL DEFAULT 0 CHECK(paused IN (0,1)),
    lease_token TEXT,
    lease_until INTEGER,
    reconcile_cursor INTEGER,
    reconcile_upper INTEGER,
    CHECK((lease_token IS NULL)=(lease_until IS NULL)),
    CHECK((reconcile_cursor IS NULL)=(reconcile_upper IS NULL))
);
INSERT INTO tag_incremental_state(singleton) VALUES(1);

CREATE TABLE tag_incremental_queue (
    asset_id INTEGER PRIMARY KEY REFERENCES assets(asset_id) ON DELETE CASCADE,
    token TEXT NOT NULL,
    dirty INTEGER NOT NULL CHECK(dirty IN (1,2,3)),
    attempts INTEGER NOT NULL DEFAULT 0 CHECK(attempts>=0),
    run_after INTEGER NOT NULL DEFAULT 0,
    error TEXT
);
CREATE INDEX idx_tag_incremental_due ON tag_incremental_queue(run_after,asset_id);

-- One binding per dependent rule, including no-hit and missing-required outcomes.
CREATE TABLE tag_ocr_evidence (
    asset_id INTEGER NOT NULL REFERENCES assets(asset_id) ON DELETE CASCADE,
    batch_id TEXT NOT NULL REFERENCES tag_batches(batch_id) ON DELETE CASCADE,
    tag_id INTEGER NOT NULL REFERENCES tags(tag_id) ON DELETE RESTRICT,
    state TEXT NOT NULL CHECK(state IN ('READY','WAITING')),
    PRIMARY KEY(asset_id,batch_id,tag_id)
);
CREATE INDEX idx_tag_evidence_batch ON tag_ocr_evidence(batch_id,asset_id,tag_id);

-- One shared enqueue operation for confirmations, visibility restoration and OCR.
-- Replacing the token invalidates any in-flight read, even for the same asset ID.
CREATE VIEW tag_incremental_signal(asset_id,dirty) AS SELECT NULL, NULL WHERE 0;
CREATE TRIGGER tag_incremental_enqueue INSTEAD OF INSERT ON tag_incremental_signal
WHEN (SELECT enabled FROM tag_incremental_state WHERE singleton=1)
BEGIN
    INSERT INTO tag_incremental_queue(asset_id,token,dirty)
    SELECT NEW.asset_id,lower(hex(randomblob(16))),NEW.dirty
    WHERE EXISTS (SELECT 1 FROM assets WHERE asset_id=NEW.asset_id)
      AND NOT EXISTS (SELECT 1 FROM asset_retention_barriers WHERE asset_id=NEW.asset_id)
    ON CONFLICT(asset_id) DO UPDATE SET token=excluded.token,dirty=dirty|excluded.dirty,
        attempts=0,run_after=0,error=NULL;
END;
CREATE TRIGGER tag_vector_insert AFTER INSERT ON index_entries
WHEN NEW.state='CONFIRMED'
BEGIN
    INSERT INTO tag_incremental_signal VALUES(NEW.asset_id,1);
END;
CREATE TRIGGER tag_vector_confirm AFTER UPDATE ON index_entries
WHEN NEW.state='CONFIRMED'
BEGIN
    INSERT INTO tag_incremental_signal VALUES(NEW.asset_id,1);
END;

-- A returning path may make an already confirmed asset eligible again.
CREATE TRIGGER tag_location_insert AFTER INSERT ON file_locations
WHEN NEW.asset_id IS NOT NULL AND NEW.availability='PRESENT'
 AND (SELECT enabled FROM tag_incremental_state WHERE singleton=1)
 AND EXISTS (SELECT 1 FROM index_entries WHERE asset_id=NEW.asset_id AND state='CONFIRMED')
BEGIN
    INSERT INTO tag_incremental_signal VALUES(NEW.asset_id,1);
END;
CREATE TRIGGER tag_location_restore AFTER UPDATE OF asset_id,availability,relative_path ON file_locations
WHEN NEW.asset_id IS NOT NULL AND NEW.availability='PRESENT'
 AND (OLD.asset_id IS NOT NEW.asset_id OR OLD.availability<>NEW.availability OR OLD.relative_path<>NEW.relative_path)
 AND (SELECT enabled FROM tag_incremental_state WHERE singleton=1)
 AND EXISTS (SELECT 1 FROM index_entries WHERE asset_id=NEW.asset_id AND state='CONFIRMED')
BEGIN
    INSERT INTO tag_incremental_signal VALUES(NEW.asset_id,1);
END;
CREATE TRIGGER tag_barrier_removed AFTER DELETE ON asset_retention_barriers
BEGIN
    INSERT INTO tag_incremental_signal VALUES(OLD.asset_id,1);
END;

-- Withdraw stale published and staged evidence even if automatic work is disabled.
CREATE TRIGGER tag_ocr_insert AFTER INSERT ON asset_ocr_text
BEGIN
    DELETE FROM tag_ocr_evidence WHERE asset_id=NEW.asset_id;
    INSERT INTO tag_incremental_signal VALUES(NEW.asset_id,2);
END;
CREATE TRIGGER tag_ocr_update AFTER UPDATE ON asset_ocr_text
BEGIN
    DELETE FROM tag_ocr_evidence WHERE asset_id IN (OLD.asset_id,NEW.asset_id);
    INSERT INTO tag_incremental_signal SELECT OLD.asset_id,2 WHERE OLD.asset_id<>NEW.asset_id;
    INSERT INTO tag_incremental_signal VALUES(NEW.asset_id,2);
END;
CREATE TRIGGER tag_ocr_delete AFTER DELETE ON asset_ocr_text
BEGIN
    DELETE FROM tag_ocr_evidence WHERE asset_id=OLD.asset_id;
    INSERT INTO tag_incremental_signal VALUES(OLD.asset_id,2);
END;

-- Switching to an already populated generation may not produce new receipts.
CREATE TRIGGER tag_profile_switch AFTER UPDATE OF profile_id ON active_search_profile
WHEN OLD.profile_id IS NOT NEW.profile_id
BEGIN
    UPDATE tag_incremental_state SET reconcile_cursor=0,
        reconcile_upper=(SELECT COALESCE(MAX(asset_id),0) FROM assets),
        lease_token=NULL,lease_until=NULL WHERE singleton=1 AND enabled=1;
END;
CREATE TRIGGER tag_profile_binding AFTER UPDATE OF space_id,image_generation_id,embedding_processor_id ON search_profiles
WHEN (OLD.space_id<>NEW.space_id OR OLD.image_generation_id<>NEW.image_generation_id
      OR OLD.embedding_processor_id<>NEW.embedding_processor_id)
 AND NEW.profile_id=(SELECT profile_id FROM active_search_profile WHERE state_id=1)
BEGIN
    UPDATE tag_incremental_state SET reconcile_cursor=0,
        reconcile_upper=(SELECT COALESCE(MAX(asset_id),0) FROM assets),
        lease_token=NULL,lease_until=NULL WHERE singleton=1 AND enabled=1;
END;
