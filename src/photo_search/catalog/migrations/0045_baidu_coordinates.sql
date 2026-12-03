-- Derived candidates only; authoritative WGS84 GPS remains in asset_geo_facts.
CREATE TABLE baidu_coordinate_revision (
    singleton INTEGER PRIMARY KEY CHECK(singleton = 1),
    revision INTEGER NOT NULL CHECK(revision >= 1)
);
INSERT INTO baidu_coordinate_revision(singleton, revision) VALUES (1, 1);

CREATE TABLE asset_geo_baidu_coordinates (
    asset_id INTEGER PRIMARY KEY REFERENCES assets(asset_id) ON DELETE CASCADE,
    geo_fact_id TEXT NOT NULL CHECK(geo_fact_id <> ''),
    input_revision TEXT NOT NULL CHECK(length(input_revision) = 64 AND input_revision NOT GLOB '*[^0-9a-f]*'),
    fact_revision INTEGER NOT NULL CHECK(fact_revision >= 1),
    latitude REAL NOT NULL CHECK(latitude >= -90 AND latitude <= 90),
    longitude REAL NOT NULL CHECK(longitude >= -180 AND longitude <= 180),
    datum TEXT NOT NULL CHECK(datum = 'BAIDU_JSAPI_UNVERIFIED'),
    processor_version TEXT NOT NULL CHECK(processor_version <> ''),
    updated_at INTEGER NOT NULL CHECK(updated_at >= 0)
);
CREATE TRIGGER trg_baidu_coordinates_insert AFTER INSERT ON asset_geo_baidu_coordinates
BEGIN UPDATE baidu_coordinate_revision SET revision = revision + 1 WHERE singleton = 1; END;
CREATE TRIGGER trg_baidu_coordinates_update AFTER UPDATE ON asset_geo_baidu_coordinates
BEGIN UPDATE baidu_coordinate_revision SET revision = revision + 1 WHERE singleton = 1; END;
CREATE TRIGGER trg_baidu_coordinates_delete AFTER DELETE ON asset_geo_baidu_coordinates
BEGIN UPDATE baidu_coordinate_revision SET revision = revision + 1 WHERE singleton = 1; END;
