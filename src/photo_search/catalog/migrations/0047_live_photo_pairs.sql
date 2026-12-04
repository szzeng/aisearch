-- Rebuildable facts are attached to one physical still location, never to a
-- shared asset alone. Cascades ensure retention can remove obsolete locations.
CREATE TABLE asset_live_photo_pairs (
    still_location_id INTEGER PRIMARY KEY REFERENCES file_locations(location_id) ON DELETE CASCADE,
    still_asset_id INTEGER NOT NULL REFERENCES assets(asset_id) ON DELETE CASCADE,
    still_revision TEXT NOT NULL CHECK(length(still_revision)=64 AND still_revision NOT GLOB '*[^0-9a-f]*'),
    still_size INTEGER NOT NULL CHECK(still_size >= 0),
    still_mtime_ns INTEGER NOT NULL CHECK(still_mtime_ns >= 0),
    parser_version INTEGER NOT NULL CHECK(parser_version > 0),
    candidate_signature TEXT,
    candidate_revision TEXT CHECK(candidate_revision IS NULL OR (length(candidate_revision)=64 AND candidate_revision NOT GLOB '*[^0-9a-f]*')),
    google_checked INTEGER NOT NULL DEFAULT 0 CHECK(google_checked IN (0,1)),
    status TEXT NOT NULL CHECK(status IN ('READY','ABSENT')),
    pair_format TEXT CHECK(pair_format IN ('APPLE','GOOGLE_1','GOOGLE_V1')),
    motion_source_id INTEGER REFERENCES source_roots(source_id) ON DELETE CASCADE,
    motion_relative_path TEXT,
    motion_revision TEXT CHECK(motion_revision IS NULL OR (length(motion_revision)=64 AND motion_revision NOT GLOB '*[^0-9a-f]*')),
    motion_size INTEGER CHECK(motion_size IS NULL OR motion_size >= 0),
    motion_mtime_ns INTEGER CHECK(motion_mtime_ns IS NULL OR motion_mtime_ns >= 0),
    motion_offset INTEGER CHECK(motion_offset IS NULL OR motion_offset >= 0),
    motion_length INTEGER CHECK(motion_length IS NULL OR motion_length > 0),
    motion_mime TEXT CHECK(motion_mime IS NULL OR motion_mime IN ('video/mp4','video/quicktime')),
    content_identifier TEXT,
    presentation_timestamp_us INTEGER,
    CHECK ((status='ABSENT' AND pair_format IS NULL AND motion_source_id IS NULL AND motion_relative_path IS NULL
            AND motion_revision IS NULL AND motion_size IS NULL AND motion_mtime_ns IS NULL AND motion_offset IS NULL AND motion_length IS NULL
            AND motion_mime IS NULL AND content_identifier IS NULL AND presentation_timestamp_us IS NULL)
        OR (status='READY' AND pair_format IS NOT NULL AND motion_source_id IS NOT NULL AND motion_relative_path IS NOT NULL
            AND motion_size IS NOT NULL AND motion_mtime_ns IS NOT NULL AND motion_offset IS NOT NULL
            AND motion_length IS NOT NULL AND motion_mime IS NOT NULL AND motion_offset <= motion_size
            AND motion_length <= motion_size - motion_offset
            AND (pair_format <> 'APPLE' OR (content_identifier IS NOT NULL AND content_identifier <> '' AND motion_revision IS NOT NULL))))
);
CREATE INDEX idx_live_photo_asset ON asset_live_photo_pairs(still_asset_id,status,still_location_id);

-- Each source refresh advances by location id, without sorting all its locations.
CREATE INDEX idx_live_location_source_page ON file_locations(source_id, location_id)
    WHERE availability='PRESENT';
