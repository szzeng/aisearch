-- Add the system theme without changing existing tag identities or decisions.
INSERT INTO tags(system_key,kind,name,normalized_name,category,sort_order)
VALUES ('T161','SYSTEM','美女','美女','人物',65);

-- Reuse the per-recipe evidence receipt for portrait and sunset context.
-- Never withdraw a different kind of evidence on an unrelated OCR change.
DROP TRIGGER tag_ocr_insert;
DROP TRIGGER tag_ocr_update;
DROP TRIGGER tag_ocr_delete;
CREATE TRIGGER tag_ocr_insert AFTER INSERT ON asset_ocr_text
BEGIN
    DELETE FROM tag_ocr_evidence WHERE asset_id=NEW.asset_id
      AND NOT EXISTS (SELECT 1 FROM tag_run_rules r WHERE r.batch_id=tag_ocr_evidence.batch_id
        AND r.tag_id=tag_ocr_evidence.tag_id AND json_extract(r.rule_json,'$.trial') IS NOT NULL);
    INSERT INTO tag_incremental_signal VALUES(NEW.asset_id,2);
END;
CREATE TRIGGER tag_ocr_update AFTER UPDATE ON asset_ocr_text
BEGIN
    DELETE FROM tag_ocr_evidence WHERE asset_id IN (OLD.asset_id,NEW.asset_id)
      AND NOT EXISTS (SELECT 1 FROM tag_run_rules r WHERE r.batch_id=tag_ocr_evidence.batch_id
        AND r.tag_id=tag_ocr_evidence.tag_id AND json_extract(r.rule_json,'$.trial') IS NOT NULL);
    INSERT INTO tag_incremental_signal SELECT OLD.asset_id,2 WHERE OLD.asset_id<>NEW.asset_id;
    INSERT INTO tag_incremental_signal VALUES(NEW.asset_id,2);
END;
CREATE TRIGGER tag_ocr_delete AFTER DELETE ON asset_ocr_text
BEGIN
    DELETE FROM tag_ocr_evidence WHERE asset_id=OLD.asset_id
      AND NOT EXISTS (SELECT 1 FROM tag_run_rules r WHERE r.batch_id=tag_ocr_evidence.batch_id
        AND r.tag_id=tag_ocr_evidence.tag_id AND json_extract(r.rule_json,'$.trial') IS NOT NULL);
    INSERT INTO tag_incremental_signal VALUES(OLD.asset_id,2);
END;

-- Only withdraw receipts for the affected trial rule. Tag coverage and
-- manual decisions are shared with other consumers and stay intact.
CREATE VIEW tag_context_signal(asset_id,system_key) AS SELECT NULL,NULL WHERE 0;
CREATE TRIGGER tag_context_withdraw INSTEAD OF INSERT ON tag_context_signal
WHEN EXISTS (SELECT 1 FROM tag_ocr_evidence e WHERE e.asset_id=NEW.asset_id)
BEGIN
    DELETE FROM tag_ocr_evidence WHERE asset_id=NEW.asset_id
      AND tag_id=(SELECT tag_id FROM tags WHERE system_key=NEW.system_key)
      AND EXISTS (SELECT 1 FROM tag_run_rules r WHERE r.batch_id=tag_ocr_evidence.batch_id
        AND r.tag_id=tag_ocr_evidence.tag_id AND json_extract(r.rule_json,'$.trial') IS NOT NULL);
    INSERT INTO tag_incremental_signal SELECT NEW.asset_id,2 WHERE changes()>0;
END;
CREATE TRIGGER tag_context_asset_geo_facts_insert AFTER INSERT ON asset_geo_facts
BEGIN
    INSERT INTO tag_context_signal SELECT NEW.asset_id,'T036';
END;
CREATE TRIGGER tag_context_asset_geo_facts_update AFTER UPDATE OF asset_id,longitude,input_revision,status,source,processor_id ON asset_geo_facts
BEGIN
    INSERT INTO tag_context_signal SELECT OLD.asset_id,'T036';
    INSERT INTO tag_context_signal SELECT NEW.asset_id,'T036' WHERE OLD.asset_id<>NEW.asset_id;
END;
CREATE TRIGGER tag_context_asset_geo_facts_delete AFTER DELETE ON asset_geo_facts
BEGIN
    INSERT INTO tag_context_signal SELECT OLD.asset_id,'T036';
END;
CREATE TRIGGER tag_context_asset_metadata_insert AFTER INSERT ON asset_metadata
BEGIN
    INSERT INTO tag_context_signal SELECT NEW.asset_id,'T036';
END;
CREATE TRIGGER tag_context_asset_metadata_update AFTER UPDATE OF asset_id,taken_at_sort,timezone_offset,time_source,time_confidence ON asset_metadata
BEGIN
    INSERT INTO tag_context_signal SELECT OLD.asset_id,'T036';
    INSERT INTO tag_context_signal SELECT NEW.asset_id,'T036' WHERE OLD.asset_id<>NEW.asset_id;
END;
CREATE TRIGGER tag_context_asset_metadata_delete AFTER DELETE ON asset_metadata
BEGIN
    INSERT INTO tag_context_signal SELECT OLD.asset_id,'T036';
END;
CREATE TRIGGER tag_context_faces_insert AFTER INSERT ON faces
BEGIN
    INSERT INTO tag_context_signal SELECT NEW.asset_id,'T152';
END;
CREATE TRIGGER tag_context_faces_update AFTER UPDATE OF asset_id,artifact_id,input_revision,spec_revision,det_score,face_pixels,quality_state ON faces
BEGIN
    INSERT INTO tag_context_signal SELECT OLD.asset_id,'T152';
    INSERT INTO tag_context_signal SELECT NEW.asset_id,'T152' WHERE OLD.asset_id<>NEW.asset_id;
END;
CREATE TRIGGER tag_context_faces_delete AFTER DELETE ON faces
BEGIN
    INSERT INTO tag_context_signal SELECT OLD.asset_id,'T152';
END;
CREATE TRIGGER tag_context_artifacts_insert AFTER INSERT ON artifacts
WHEN NEW.processor_id='face-model@1'
BEGIN
    INSERT INTO tag_context_signal SELECT asset_id,'T152' FROM assets WHERE sha256 IN (NEW.input_revision);
END;
CREATE TRIGGER tag_context_artifacts_update AFTER UPDATE OF artifact_id,processor_id,artifact_type,input_revision,lifecycle_state,artifact_revision ON artifacts
WHEN OLD.processor_id='face-model@1' OR NEW.processor_id='face-model@1'
BEGIN
    INSERT INTO tag_context_signal SELECT asset_id,'T152' FROM assets WHERE sha256 IN (OLD.input_revision,NEW.input_revision);
END;
CREATE TRIGGER tag_context_artifacts_delete AFTER DELETE ON artifacts
WHEN OLD.processor_id='face-model@1'
BEGIN
    INSERT INTO tag_context_signal SELECT asset_id,'T152' FROM assets WHERE sha256 IN (OLD.input_revision);
END;
