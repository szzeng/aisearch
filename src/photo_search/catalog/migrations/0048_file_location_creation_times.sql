CREATE TABLE file_location_creation_times (
    location_id INTEGER PRIMARY KEY REFERENCES file_locations(location_id) ON DELETE CASCADE,
    created_ns INTEGER NOT NULL
);
