"""Tag retention and stopped backup/restore across independent SQLite connections."""

from __future__ import annotations

from pathlib import Path

import pytest

from photo_search.backup import create_backup, restore_backup
from photo_search.catalog.db import Catalog
from photo_search.catalog.errors import ASSET_RETENTION_BLOCKED, CatalogError
from photo_search.library_retention import (
    begin_asset_retention_cleanup,
    finalize_asset_retention_cleanup,
    library_retention_preview,
)
from photo_search.tags import TagConflict, create_personal, decide, library_identity, members


def _seed(catalog: Catalog) -> tuple[str, int, int]:
    with catalog.write() as db:
        db.execute(
            "INSERT INTO source_roots(display_name,root_path,status) VALUES ('s','synthetic://s','ONLINE')"
        )
        for number in range(1, 7):
            db.execute(
                "INSERT INTO assets(asset_id,sha256,byte_size,created_at) VALUES(?,?,1,1)",
                (number, f"{number:064x}"),
            )
            db.execute(
                "INSERT INTO file_locations(source_id,relative_path,path_key,asset_id,size,mtime_ns,availability) "
                "VALUES(1,?,?,?,1,1,'PRESENT')",
                (f"{number}.jpg", str(number), number),
            )
    identity = library_identity(catalog.connection)
    system = catalog.read_one("SELECT tag_id FROM tags WHERE system_key='T099'")[0]
    personal = create_personal(catalog, identity, "乐器", request_id="create")
    for tag, asset, action, version in (
        (system, 1, "INCLUDE", 0),
        (system, 2, "EXCLUDE", 1),
        (personal, 3, "INCLUDE", 0),
    ):
        decide(
            catalog,
            identity,
            tag_id=tag,
            asset_ids=[asset],
            action=action,
            expected_version=version,
            request_id=f"edit-{asset}",
        )
    with catalog.write() as db:
        db.execute("UPDATE tags SET cover_asset_id=4 WHERE tag_id=?", (system,))
        db.execute("INSERT INTO tag_rule_packages VALUES('pack','1',0)")
        db.execute("INSERT INTO tag_batches VALUES('b','pack','STAGING','1','space','gen','proc')")
        db.execute("INSERT INTO tag_rules VALUES(?,'pack',1,NULL,0)", (system,))
        db.execute(
            "INSERT INTO tag_coverage(asset_id,package_id,batch_id,input_sha256,status) "
            "SELECT asset_id,'pack','b',sha256,'MISSING' FROM assets WHERE asset_id IN (1,5)"
        )
        db.execute(
            "INSERT INTO asset_tags(asset_id,tag_id,source,decision,score,batch_id) "
            "VALUES(5,?,'MACHINE','INCLUDE',0.7,'b')",
            (system,),
        )
        db.execute("UPDATE tag_incremental_state SET enabled=1,paused=1")
        db.execute("INSERT INTO tag_incremental_signal VALUES(5,1)")
        db.execute("INSERT INTO tag_ocr_evidence VALUES(5,'b',?,'READY')", (system,))
    return identity, system, personal


@pytest.mark.parametrize("legacy", [False, True])
def test_both_cleanup_policies_protect_user_state_and_cascade_only_derived_rows(
    tmp_path: Path, legacy: bool
):
    with Catalog.open(data_root=tmp_path / "library") as catalog:
        _, tag, _ = _seed(catalog)
        with catalog.write() as db:
            db.execute("UPDATE tags SET active=0")
            db.execute("DELETE FROM file_locations")
        preview = library_retention_preview(catalog)["zero_location_preview"]
        assert preview == {"total": 6, "eligible": 2, "protected_or_active": 4}
        for asset in (1, 2, 3, 4):
            with pytest.raises(CatalogError) as error:
                begin_asset_retention_cleanup(
                    catalog, asset_id=asset, now_ms=10, zero_location=True, legacy_policy=legacy
                )
            assert error.value.code == ASSET_RETENTION_BLOCKED
        assert not catalog.read_all("SELECT * FROM asset_retention_barriers")
        begin_asset_retention_cleanup(
            catalog, asset_id=5, now_ms=11, zero_location=True, legacy_policy=legacy
        )
        result = finalize_asset_retention_cleanup(
            catalog, asset_id=5, now_ms=12, zero_location=True, legacy_policy=legacy
        )
        assert result["state"] == "COMPLETE"
        assert catalog.read_one("SELECT 1 FROM assets WHERE asset_id=5") is None
        assert catalog.read_one("SELECT 1 FROM tag_incremental_queue WHERE asset_id=5") is None
        assert catalog.read_one("SELECT 1 FROM tag_ocr_evidence WHERE asset_id=5") is None
        assert catalog.read_one("SELECT COUNT(*) FROM asset_tags WHERE source='USER'")[0] == 3
        assert catalog.read_one("SELECT 1 FROM asset_tags WHERE asset_id=5") is None
        assert [r[0] for r in catalog.read_all("SELECT asset_id FROM tag_coverage")] == [1]
        assert catalog.read_one("SELECT cover_asset_id FROM tags WHERE tag_id=?", (tag,))[0] == 4
        assert not catalog.read_all("PRAGMA foreign_key_check")


def test_late_exclusion_blocks_finalization_and_unknown_coverage_reference_fails_closed(
    tmp_path: Path,
):
    with Catalog.open(data_root=tmp_path / "library") as catalog:
        _, tag, _ = _seed(catalog)
        with catalog.write() as db:
            db.execute("DELETE FROM file_locations WHERE asset_id IN (5,6)")
        begin_asset_retention_cleanup(catalog, asset_id=6, now_ms=10, zero_location=True)
        # Simulate a late row from another write path, independently of the public write guard.
        with catalog.write() as db:
            db.execute(
                "INSERT INTO asset_tags(asset_id,tag_id,source,decision) VALUES(6,?,'USER','EXCLUDE')",
                (tag,),
            )
        result = finalize_asset_retention_cleanup(
            catalog, asset_id=6, now_ms=11, zero_location=True
        )
        assert result["state"] == "BLOCKED_RECHECK" and "人工标签" in result["blockers"]
        assert catalog.read_one("SELECT 1 FROM asset_retention_barriers WHERE asset_id=6") is None
        assert catalog.read_one("SELECT decision FROM asset_tags WHERE asset_id=6")[0] == "EXCLUDE"
        with catalog.write() as db:
            db.execute(
                "CREATE TABLE unknown_child(a INTEGER,p TEXT,b TEXT, "
                "FOREIGN KEY(a,p,b) REFERENCES tag_coverage(asset_id,package_id,batch_id) ON DELETE CASCADE)"
            )
        with pytest.raises(CatalogError) as error:
            begin_asset_retention_cleanup(catalog, asset_id=5, now_ms=12, zero_location=True)
        assert error.value.code == ASSET_RETENTION_BLOCKED
        assert catalog.read_one("SELECT 1 FROM asset_retention_barriers WHERE asset_id=5") is None


def test_stopped_restore_preserves_tag_identity_decisions_and_receipts(tmp_path: Path):
    root, bundle, target = tmp_path / "library", tmp_path / "bundle", tmp_path / "restore"
    tables = (
        "tags",
        "asset_tags",
        "tag_rules",
        "tag_rule_packages",
        "tag_batches",
        "tag_coverage",
        "tag_requests",
        "tag_incremental_state",
        "tag_incremental_queue",
        "tag_ocr_evidence",
    )

    def snapshot(catalog):
        return {
            table: [tuple(row) for row in catalog.read_all(f"SELECT * FROM {table} ORDER BY rowid")]
            for table in tables
        }

    with Catalog.open(data_root=root) as original:
        identity, tag, personal = _seed(original)
        before = snapshot(original)
    create_backup(data_root=root, destination=bundle, stopped=True)
    restore_backup(bundle=bundle, data_root=target)
    with Catalog.open(data_root=target) as restored:
        assert library_identity(restored.connection) == identity
        assert members(restored.connection, identity, tag) == [1]
        assert members(restored.connection, identity, personal) == [3]
        assert (
            decide(
                restored,
                identity,
                request_id="edit-2",
                asset_ids=[2],
                action="EXCLUDE",
                expected_version=1,
                tag_id=tag,
            )
            == 2
        )
        assert snapshot(restored) == before
        assert not restored.read_all("PRAGMA foreign_key_check")
    with Catalog.open(data_root=tmp_path / "unrelated") as other:
        with pytest.raises(TagConflict):
            members(other.connection, identity, tag)
