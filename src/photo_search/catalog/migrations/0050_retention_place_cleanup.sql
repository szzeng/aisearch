-- Allow deletion of derived place results only inside a guarded retention transaction.
CREATE TABLE retention_place_cleanup_guard (
    asset_id INTEGER PRIMARY KEY REFERENCES assets(asset_id) ON DELETE RESTRICT
);
CREATE INDEX idx_retention_place_assignment_resolution ON asset_place_assignments(resolution_id);
CREATE INDEX idx_retention_place_history_resolution ON asset_place_assignment_history(resolution_id);
CREATE INDEX idx_retention_place_operations_asset ON place_operation_items(asset_id);
CREATE TRIGGER retention_place_cleanup_guard_validate
BEFORE INSERT ON retention_place_cleanup_guard
WHEN NOT EXISTS (SELECT 1 FROM asset_retention_barriers b WHERE b.asset_id=NEW.asset_id AND b.state='ACTIVE')
  OR EXISTS (SELECT 1 FROM index_outbox o WHERE o.asset_id=NEW.asset_id AND o.event_type='DELETE_VECTOR' AND o.state<>'CONFIRMED')
  OR EXISTS (SELECT 1 FROM asset_place_assignments a WHERE a.asset_id=NEW.asset_id AND (a.manual_lock=1 OR a.origin<>'NONE'))
  OR EXISTS (SELECT 1 FROM asset_place_assignment_history h WHERE h.asset_id=NEW.asset_id)
  OR EXISTS (SELECT 1 FROM asset_place_assignments a JOIN place_resolutions r ON r.resolution_id=a.resolution_id WHERE r.asset_id=NEW.asset_id)
  OR EXISTS (SELECT 1 FROM asset_place_assignment_history h JOIN place_resolutions r ON r.resolution_id=h.resolution_id WHERE r.asset_id=NEW.asset_id)
  OR EXISTS (SELECT 1 FROM asset_place_exclusions e WHERE e.asset_id=NEW.asset_id)
  OR EXISTS (SELECT 1 FROM place_operation_items i WHERE i.asset_id=NEW.asset_id)
BEGIN
    SELECT RAISE(ABORT, 'place cleanup requires a safe active retention barrier');
END;
DROP TRIGGER trg_place_resolutions_no_delete;
CREATE TRIGGER trg_place_resolutions_no_delete
BEFORE DELETE ON place_resolutions
WHEN NOT EXISTS (SELECT 1 FROM retention_place_cleanup_guard g JOIN asset_retention_barriers b USING(asset_id)
                 WHERE g.asset_id=OLD.asset_id AND b.state='ACTIVE')
BEGIN
    SELECT RAISE(ABORT, 'place resolutions are immutable outside retention cleanup');
END;
DROP TRIGGER trg_place_resolution_candidates_no_delete;
CREATE TRIGGER trg_place_resolution_candidates_no_delete
BEFORE DELETE ON place_resolution_candidates
WHEN NOT EXISTS (SELECT 1 FROM place_resolutions r JOIN retention_place_cleanup_guard g ON g.asset_id=r.asset_id
                 JOIN asset_retention_barriers b ON b.asset_id=g.asset_id
                 WHERE r.resolution_id=OLD.resolution_id AND b.state='ACTIVE')
BEGIN
    SELECT RAISE(ABORT, 'place resolution candidates are immutable outside retention cleanup');
END;
