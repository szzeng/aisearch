-- Video facts are derived from a verified content revision.  The photo facts,
-- their indexes, and all human-owned place/face/collection data stay intact.
CREATE TABLE asset_video_metadata (
    asset_id INTEGER PRIMARY KEY REFERENCES assets(asset_id) ON DELETE RESTRICT,
    input_revision TEXT NOT NULL CHECK(length(input_revision)=64 AND input_revision NOT GLOB '*[^0-9a-f]*'),
    location_id INTEGER REFERENCES file_locations(location_id) ON DELETE RESTRICT,
    probe_status TEXT NOT NULL CHECK(probe_status IN ('READY','FAILED','UNSUPPORTED')),
    video_codec TEXT,
    duration_ms INTEGER CHECK(duration_ms IS NULL OR duration_ms>=0),
    width INTEGER CHECK(width IS NULL OR width>0),
    height INTEGER CHECK(height IS NULL OR height>0),
    fps_num INTEGER CHECK(fps_num IS NULL OR fps_num>0),
    fps_den INTEGER CHECK(fps_den IS NULL OR fps_den>0),
    rotation INTEGER CHECK(rotation IS NULL OR rotation BETWEEN 0 AND 359),
    capture_time_raw TEXT,
    capture_time_sort INTEGER CHECK(capture_time_sort IS NULL OR capture_time_sort BETWEEN 0 AND 315537897599999),
    time_source TEXT NOT NULL CHECK(time_source IN ('VIDEO_CONTAINER','FILE_MTIME')),
    time_confidence TEXT NOT NULL CHECK(time_confidence IN ('HIGH','LOW')),
    timezone_offset INTEGER CHECK(timezone_offset IS NULL OR timezone_offset BETWEEN -720 AND 840),
    camera TEXT CHECK(camera IS NULL OR length(camera) BETWEEN 1 AND 128),
    geo_status TEXT NOT NULL CHECK(geo_status IN ('VALID','ABSENT','INVALID')),
    latitude REAL CHECK(latitude IS NULL OR latitude BETWEEN -90 AND 90),
    longitude REAL CHECK(longitude IS NULL OR longitude BETWEEN -180 AND 180),
    datum_status TEXT NOT NULL CHECK(datum_status IN ('ASSUMED_WGS84','ABSENT')),
    raw_gps_json TEXT CHECK(raw_gps_json IS NULL OR json_valid(raw_gps_json)),
    raw_fields_checksum_sha256 TEXT NOT NULL CHECK(length(raw_fields_checksum_sha256)=64 AND raw_fields_checksum_sha256 NOT GLOB '*[^0-9a-f]*'),
    geo_fact_id TEXT NOT NULL CHECK(geo_fact_id<>''),
    fact_revision INTEGER NOT NULL CHECK(fact_revision>=1),
    poster_time_ms INTEGER CHECK(poster_time_ms IS NULL OR poster_time_ms>=0),
    processor_id TEXT NOT NULL CHECK(processor_id<>''),
    updated_at INTEGER NOT NULL CHECK(updated_at>=0),
    CHECK((fps_num IS NULL)=(fps_den IS NULL)),
    CHECK((time_source='VIDEO_CONTAINER' AND time_confidence='HIGH' AND capture_time_sort IS NOT NULL AND timezone_offset IS NOT NULL)
       OR (time_source='FILE_MTIME' AND time_confidence='LOW' AND capture_time_sort IS NULL AND timezone_offset IS NULL)),
    CHECK((geo_status='VALID' AND raw_gps_json IS NOT NULL AND latitude IS NOT NULL AND longitude IS NOT NULL AND datum_status='ASSUMED_WGS84')
       OR (geo_status='ABSENT' AND raw_gps_json IS NULL AND latitude IS NULL AND longitude IS NULL AND datum_status='ABSENT')
       OR (geo_status='INVALID' AND raw_gps_json IS NOT NULL AND latitude IS NULL AND longitude IS NULL AND datum_status='ABSENT'))
);
CREATE INDEX idx_video_capture ON asset_video_metadata(time_source,capture_time_sort,asset_id);
CREATE INDEX idx_video_geo ON asset_video_metadata(geo_status,datum_status,latitude,longitude,asset_id,input_revision);

-- When both derived facts exist for the same byte identity, the verified current
-- video fact wins in these read views, so a shared content identity yields one row.
CREATE VIEW asset_media_time_facts AS
SELECT m.asset_id,m.taken_at_raw,m.taken_at_sort,m.time_source,m.time_confidence,m.timezone_offset,m.camera
FROM asset_metadata m WHERE NOT EXISTS (
    SELECT 1 FROM asset_video_metadata v JOIN assets a ON a.asset_id=v.asset_id AND a.sha256=v.input_revision
    WHERE v.asset_id=m.asset_id AND v.probe_status IN ('READY','UNSUPPORTED'))
UNION ALL
SELECT v.asset_id,v.capture_time_raw,v.capture_time_sort,v.time_source,v.time_confidence,v.timezone_offset,v.camera
FROM asset_video_metadata v JOIN assets a ON a.asset_id=v.asset_id AND a.sha256=v.input_revision
WHERE v.probe_status IN ('READY','UNSUPPORTED');

CREATE VIEW asset_media_geo_facts AS
SELECT g.asset_id,g.geo_fact_id,g.location_id,g.input_revision,g.fact_revision,g.status,g.source,g.processor_id,
       g.raw_fields_checksum_sha256,g.raw_gps_json,g.latitude,g.longitude,g.datum_status,g.created_at,g.updated_at
FROM asset_geo_facts g WHERE NOT EXISTS (
    SELECT 1 FROM asset_video_metadata v JOIN assets a ON a.asset_id=v.asset_id AND a.sha256=v.input_revision
    WHERE v.asset_id=g.asset_id AND v.probe_status IN ('READY','UNSUPPORTED'))
UNION ALL
SELECT v.asset_id,v.geo_fact_id,v.location_id,v.input_revision,v.fact_revision,v.geo_status,'VIDEO_CONTAINER_GPS',v.processor_id,
       v.raw_fields_checksum_sha256,v.raw_gps_json,v.latitude,v.longitude,v.datum_status,v.updated_at,v.updated_at
FROM asset_video_metadata v JOIN assets a ON a.asset_id=v.asset_id AND a.sha256=v.input_revision
WHERE v.probe_status IN ('READY','UNSUPPORTED');

CREATE TRIGGER trg_map_member_video_insert AFTER INSERT ON asset_video_metadata
BEGIN UPDATE map_member_revision SET revision=revision+1 WHERE singleton=1; END;
CREATE TRIGGER trg_map_member_video_update AFTER UPDATE ON asset_video_metadata
BEGIN UPDATE map_member_revision SET revision=revision+1 WHERE singleton=1; END;
CREATE TRIGGER trg_map_member_video_delete AFTER DELETE ON asset_video_metadata
BEGIN UPDATE map_member_revision SET revision=revision+1 WHERE singleton=1; END;
