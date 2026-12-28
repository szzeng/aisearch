-- Preserve map member and coordinate-cache invalidation for changed video geo facts.
-- Mixed raw_fields_checksum_sha256 contains time/camera fields and is not a geo identity.
DROP TRIGGER trg_map_member_video_update;
CREATE TRIGGER trg_map_member_video_update
AFTER UPDATE OF asset_id,input_revision,location_id,probe_status,geo_status,
                latitude,longitude,datum_status,raw_gps_json,geo_fact_id,fact_revision
ON asset_video_metadata
WHEN OLD.asset_id IS NOT NEW.asset_id
  OR OLD.input_revision IS NOT NEW.input_revision
  OR OLD.location_id IS NOT NEW.location_id
  OR OLD.probe_status IS NOT NEW.probe_status
  OR OLD.geo_status IS NOT NEW.geo_status
  OR OLD.latitude IS NOT NEW.latitude
  OR OLD.longitude IS NOT NEW.longitude
  OR OLD.datum_status IS NOT NEW.datum_status
  OR OLD.raw_gps_json IS NOT NEW.raw_gps_json
  OR OLD.geo_fact_id IS NOT NEW.geo_fact_id
  OR OLD.fact_revision IS NOT NEW.fact_revision
BEGIN
    UPDATE map_member_revision SET revision=revision+1 WHERE singleton=1;
END;
