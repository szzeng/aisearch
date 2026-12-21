-- Additive derived data. No historic facts are read or written by migration.
CREATE TABLE asset_effective_times (
    asset_id INTEGER PRIMARY KEY REFERENCES assets(asset_id) ON DELETE CASCADE,
    effective_time_sort INTEGER CHECK(effective_time_sort BETWEEN 0 AND 315537897599999),
    effective_time_source TEXT NOT NULL CHECK(effective_time_source IN
        ('CAPTURE','FILE_CREATION','FILE_MTIME','UNKNOWN')),
    CHECK((effective_time_source = 'UNKNOWN') = (effective_time_sort IS NULL))
);
CREATE INDEX idx_effective_time_sort ON asset_effective_times(effective_time_sort,asset_id);
CREATE INDEX idx_effective_time_source_sort ON asset_effective_times(effective_time_source,effective_time_sort,asset_id);

CREATE TABLE effective_time_backfill (
    singleton INTEGER PRIMARY KEY CHECK(singleton=1),
    rules_version INTEGER NOT NULL CHECK(rules_version>0),
    offset_minutes INTEGER NOT NULL CHECK(offset_minutes BETWEEN -720 AND 840),
    last_asset_id INTEGER NOT NULL CHECK(last_asset_id>=0),
    complete INTEGER NOT NULL CHECK(complete IN (0,1))
);

-- Preserve the last confirmed observation only while a changed path awaits hashing.
-- This is temporary evidence, not a second permanent file-time store.
CREATE TABLE effective_time_pending_locations (
    location_id INTEGER PRIMARY KEY REFERENCES file_locations(location_id) ON DELETE CASCADE,
    asset_id INTEGER NOT NULL REFERENCES assets(asset_id) ON DELETE CASCADE,
    created_ns INTEGER,
    mtime_ns INTEGER NOT NULL
);
CREATE INDEX idx_effective_pending_asset ON effective_time_pending_locations(asset_id);
