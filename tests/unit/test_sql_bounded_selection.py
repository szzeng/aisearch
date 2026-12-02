import hashlib
import sqlite3

from photo_search.artifacts.store import ArtifactStore
from photo_search.indexing import selection, semantic


def test_streamed_requirements_and_media_classification_match_original(monkeypatch):
    db = sqlite3.connect(":memory:")
    db.row_factory = sqlite3.Row
    db.executescript("CREATE TABLE assets(asset_id INTEGER,sha256 TEXT,state TEXT);"
                     "CREATE TABLE source_roots(source_id INTEGER,root_path TEXT);"
                     "CREATE TABLE file_locations(location_id INTEGER,asset_id INTEGER,"
                     "source_id INTEGER,relative_path TEXT,availability TEXT);"
                     "INSERT INTO source_roots VALUES(1,'root');")
    for asset in range(1, 101):
        db.execute("INSERT INTO assets VALUES(?,?,'ACTIVE')", (asset, f"sha{asset}"))
        db.execute("INSERT INTO file_locations VALUES(?,?,1,?,'PRESENT')", (asset, asset, str(asset)))
    expected_digest = hashlib.sha256("\n".join(f"{i}:sha{i}" for i in range(1, 101)).encode()).hexdigest()
    requirements = selection.catalog_requirements(db)
    assert requirements.digest == expected_digest
    assert requirements.asset_ids == tuple(range(1, 101))
    db.execute("UPDATE file_locations SET availability='MISSING' WHERE asset_id=20")
    db.execute("INSERT INTO assets VALUES(101,'new','ACTIVE')")
    db.execute("INSERT INTO file_locations VALUES(101,101,1,'101','PRESENT')")
    monkeypatch.setattr(semantic, "image_eligibility", lambda path: (int(path.name) % 2 == 0, "OTHER"))
    ids, labels = selection.indexable_assets(db, requirements)
    assert ids == tuple(i for i in range(2, 101, 2) if i != 20)
    assert labels == {"OTHER": 50, "NO_PRESENT_LOCATION": 1}


def test_streamed_artifacts_check_real_files_and_unpublished_state(tmp_path):
    db = sqlite3.connect(":memory:")
    db.row_factory = sqlite3.Row
    db.executescript("""
        CREATE TABLE assets(asset_id INTEGER, sha256 TEXT, state TEXT);
        CREATE TABLE file_locations(asset_id INTEGER, availability TEXT);
        CREATE TABLE index_generations(generation_id TEXT, dimension INTEGER, state TEXT);
        CREATE TABLE index_outbox(space_id TEXT, generation_id TEXT, state TEXT);
        CREATE TABLE index_entries(asset_id INTEGER, artifact_id TEXT, space_id TEXT,
                                   generation_id TEXT, state TEXT);
        CREATE TABLE artifacts(artifact_id TEXT, storage_uri TEXT, byte_size INTEGER,
                               checksum_sha256 TEXT, lifecycle_state TEXT, input_revision TEXT);
        INSERT INTO index_generations VALUES ('gen', 2, 'READY');
    """)
    store = ArtifactStore.open(tmp_path)
    directory = tmp_path / "artifacts"
    directory.mkdir()
    contents = [b"good", b"good", b"good", b"good", b"good"]
    for asset_id, payload in enumerate(contents, 1):
        name = f"a{asset_id}"
        db.execute("INSERT INTO assets VALUES (?, 'rev', 'ACTIVE')", (asset_id,))
        db.execute("INSERT INTO file_locations VALUES (?, 'PRESENT')", (asset_id,))
        db.execute("INSERT INTO index_entries VALUES (?, ?, 'space', 'gen', 'CONFIRMED')", (asset_id, name))
        uri = f"artifacts/{name}"
        db.execute("INSERT INTO artifacts VALUES (?, ?, ?, ?, ?, 'rev')", (
            name, uri, len(payload), hashlib.sha256(payload).hexdigest(),
            "STAGED" if asset_id == 5 else "PUBLISHED",
        ))
        (directory / name).write_bytes(payload)
    (directory / "a2").write_bytes(b"evil")  # same size, wrong digest
    (directory / "a3").unlink()
    db.execute("UPDATE artifacts SET storage_uri='../escape' WHERE artifact_id='a4'")

    report = selection.coverage_report(db, generation_id="gen", space_id="space",
                                       processor_id="proc", required_ids=(1, 2, 3, 4, 5))
    assert (report.covered, report.missing, report.missing_sample) == (4, 1, (5,))
    assert report.unreadable_artifacts == ("a5",)
    assert selection.verify_artifacts(store, db, generation_id="gen", space_id="space") == (
        "a2", "a3", "a4"
    )
    # Beyond the checksum budget, files still require a controlled path and matching size.
    assert selection.verify_artifacts(store, db, generation_id="gen", space_id="space",
                                      max_verified=1) == ("a3", "a4")
