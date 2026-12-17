-- Preserve original idempotent responses before removing a single asset from a batch.
CREATE TABLE place_retention_receipts (
    operation_id TEXT PRIMARY KEY REFERENCES place_operations(operation_id) ON DELETE RESTRICT,
    result_json TEXT NOT NULL CHECK(json_valid(result_json))
);
DROP TRIGGER retention_place_cleanup_guard_validate;
CREATE TRIGGER retention_place_cleanup_guard_validate BEFORE INSERT ON retention_place_cleanup_guard
WHEN NOT EXISTS (SELECT 1 FROM asset_retention_barriers b WHERE b.asset_id=NEW.asset_id AND b.state='ACTIVE')
 OR EXISTS (SELECT 1 FROM index_outbox o WHERE o.asset_id=NEW.asset_id AND o.event_type='DELETE_VECTOR' AND o.state<>'CONFIRMED')
 OR EXISTS (SELECT 1 FROM asset_place_assignments a JOIN place_resolutions r ON r.resolution_id=a.resolution_id WHERE r.asset_id=NEW.asset_id AND a.asset_id<>NEW.asset_id)
 OR EXISTS (SELECT 1 FROM asset_place_assignment_history h JOIN place_resolutions r ON r.resolution_id=h.resolution_id WHERE r.asset_id=NEW.asset_id AND h.asset_id<>NEW.asset_id)
BEGIN SELECT RAISE(ABORT, 'place cleanup requires a safe active retention barrier'); END;
DROP TRIGGER trg_assignment_history_no_delete;
CREATE TRIGGER trg_assignment_history_no_delete BEFORE DELETE ON asset_place_assignment_history
WHEN NOT EXISTS (SELECT 1 FROM retention_place_cleanup_guard g JOIN asset_retention_barriers b USING(asset_id) WHERE g.asset_id=OLD.asset_id AND b.state='ACTIVE')
BEGIN SELECT RAISE(ABORT, 'assignment history is append-only'); END;
DROP TRIGGER trg_place_operation_items_no_delete;
CREATE TRIGGER trg_place_operation_items_no_delete BEFORE DELETE ON place_operation_items
WHEN NOT EXISTS (SELECT 1 FROM retention_place_cleanup_guard g JOIN asset_retention_barriers b USING(asset_id) WHERE g.asset_id=OLD.asset_id AND b.state='ACTIVE')
 OR NOT EXISTS (SELECT 1 FROM place_retention_receipts r WHERE r.operation_id=OLD.operation_id)
BEGIN SELECT RAISE(ABORT, 'place operation items are append-only'); END;

CREATE INDEX idx_retention_person_collection_face_asset ON person_collection_face_members(asset_id);
CREATE INDEX idx_retention_person_collection_face_source ON person_collection_face_members(source_face_id);
CREATE INDEX idx_retention_search_feedback_asset ON search_feedback(asset_id);

-- Existing opt-in predates deletion of human associations; require a fresh opt-in.
UPDATE library_retention_settings SET automatic_enabled=0 WHERE singleton=1;

-- Resumed manual work must retain the policy authorized before this upgrade.
UPDATE library_retention_runs SET authorization_key='PRE51:' || authorization_key
WHERE mode='MANUAL' AND state IN ('QUEUED','RUNNING','PARTIAL');
