"""Bounded build reads, shared-source identities and the existing selection counters."""

from pathlib import Path

import pytest
from p2_search_fixtures import build_library, stamp

from photo_search.indexing import semantic
from photo_search.refresh.pipeline import _scoped_asset_page


def test_selection_keeps_read_pages_bounded_across_unsupported_candidates(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    names = tuple(f"photo-{index}.jpg" for index in range(8))
    library = build_library(tmp_path, names)
    try:
        monkeypatch.setattr(semantic, "SELECTION_PAGE_SIZE", 2)
        opened: list[str] = []
        sizes: list[int] = []
        original_read = library.catalog.read_all

        def read(sql: str, parameters: tuple = ()) -> list:
            rows = original_read(sql, parameters)
            if "FROM file_locations AS f INDEXED BY" in sql:
                sizes.append(len(rows))
            return rows

        def eligible(path: Path) -> tuple[bool, str]:
            opened.append(path.name)
            return int(path.stem.rsplit("-", 1)[1]) >= 5, "SYNTHETIC_UNSUPPORTED"

        monkeypatch.setattr(library.catalog, "read_all", read)
        monkeypatch.setattr(semantic, "image_eligibility", eligible)
        first = semantic.semantic_selection(
            library.catalog, space_id="new-space", processor_id="new-provider", limit=2
        )
        assert [item["asset_id"] for item in first["targets"]] == [
            library.assets[names[5]], library.assets[names[6]]
        ]
        assert first["checked"] == 7
        assert first["coverage_complete"] is False
        assert first["out_of_scope"]["count"] == 5
        assert first["out_of_scope"]["labels"] == {"SYNTHETIC_UNSUPPORTED": 5}
        assert opened == list(names[:7])  # SQL lookahead must not decode the eighth image.
        assert len(sizes) > 1 and max(sizes) <= 3

        bounded = semantic.semantic_selection(
            library.catalog, space_id="new-space", processor_id="new-provider",
            limit=2, scan_limit=3,
        )
        assert bounded["targets"] == [] and bounded["checked"] == 3
        assert bounded["coverage_complete"] is False
        assert bounded["after_asset_id"] == library.assets[names[2]]

        second = semantic.semantic_selection(
            library.catalog, space_id="new-space", processor_id="new-provider",
            after_asset_id=first["targets"][-1]["asset_id"], limit=1,
        )
        assert second["checked"] == 1 and second["coverage_complete"] is True
        assert second["targets"][0]["asset_id"] == library.assets[names[7]]
        assert second["out_of_scope"]["count"] == 0

        all_targets = semantic.semantic_selection(
            library.catalog, space_id="new-space", processor_id="new-provider"
        )
        assert all_targets["checked"] == 8 and all_targets["coverage_complete"] is True
        assert len(all_targets["targets"]) == 3
    finally:
        library.close()


def test_selection_zero_limit_and_empty_scope_preserve_counter_semantics(tmp_path: Path) -> None:
    library = build_library(tmp_path, ("first.jpg", "second.jpg"))
    try:
        zero = semantic.semantic_selection(
            library.catalog, space_id="new-space", processor_id="new-provider", limit=0
        )
        assert zero["targets"] == []
        assert zero["checked"] == 1 and zero["coverage_complete"] is False
        empty = semantic.semantic_selection(
            library.catalog, space_id="new-space", processor_id="new-provider",
            source_id=library.source_id + 100, limit=0,
        )
        assert empty["targets"] == []
        assert empty["checked"] == 0 and empty["coverage_complete"] is True
    finally:
        library.close()


def test_shared_source_selection_and_scope_pages_use_its_present_locations(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    library = build_library(tmp_path, ("first.jpg", "second.jpg", "third.jpg"))
    try:
        second_root = tmp_path / "second-source"
        second_root.mkdir()
        for name, original in (
            ("copy-a.jpg", "first.jpg"), ("copy-a-again.jpg", "first.jpg"),
            ("copy-b.jpg", "second.jpg"),
        ):
            path = second_root / name
            path.write_bytes((library.root / original).read_bytes())
            stamp(path)
        source_id = int(library.service.register_source(
            display_name="second", root_path=second_root
        )["source_id"])
        library.service.run_scan(source_id)
        opened: list[Path] = []

        def eligible(path: Path) -> tuple[bool, str]:
            opened.append(path)
            return True, "JPEG"

        monkeypatch.setattr(semantic, "image_eligibility", eligible)
        result = semantic.semantic_selection(
            library.catalog, space_id="new-space", processor_id="new-provider",
            source_id=source_id,
        )
        expected = [library.assets["first.jpg"], library.assets["second.jpg"]]
        assert [row["asset_id"] for row in result["targets"]] == expected
        assert result["checked"] == 2 and result["coverage_complete"] is True
        assert len(opened) == 2 and all(path.parent == second_root for path in opened)
        assert _scoped_asset_page(
            library.catalog, source_id=source_id, after_asset_id=0, limit=1
        ) == expected[:1]
        assert _scoped_asset_page(
            library.catalog, source_id=source_id, after_asset_id=expected[0], limit=1
        ) == expected[1:]
        with library.catalog.write() as connection:
            connection.execute(
                "UPDATE file_locations SET availability='MISSING' "
                "WHERE source_id=? AND asset_id=?", (source_id, expected[1]),
            )
        assert _scoped_asset_page(
            library.catalog, source_id=source_id, after_asset_id=0, limit=10
        ) == expected[:1]
        assert len(_scoped_asset_page(
            library.catalog, source_id=None, after_asset_id=0, limit=10
        )) == 3
        assert semantic.semantic_targets(
            library.catalog, space_id="new-space", processor_id="new-provider",
            source_id=source_id,
        ) == [{"asset_id": expected[0], "input_revision": result["targets"][0]["input_revision"]}]
    finally:
        library.close()


def test_classification_baseline_and_paged_work_have_same_results_and_bounded_queries(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Compare the same selector and fixture, with and without the new scan budget."""
    import time

    names = tuple(f"photo-{index:02d}.jpg" for index in range(12))
    library = build_library(tmp_path, names)
    try:
        monkeypatch.setattr(semantic, "SELECTION_PAGE_SIZE", 4)
        opened = []
        queries = []
        original_read = library.catalog.read_all

        def eligible(path: Path) -> tuple[bool, str]:
            opened.append(path.name)
            return int(path.stem.rsplit("-", 1)[1]) >= 8, "SYNTHETIC"

        def read(sql: str, parameters: tuple = ()) -> list:
            if "FROM file_locations AS f INDEXED BY" in sql:
                queries.append(1)
            return original_read(sql, parameters)

        monkeypatch.setattr(semantic, "image_eligibility", eligible)
        monkeypatch.setattr(library.catalog, "read_all", read)
        started = time.perf_counter()
        old = semantic.semantic_selection(library.catalog, space_id="new", processor_id="new", limit=5000)
        old_ms = (time.perf_counter() - started) * 1000
        old_open, old_sql = len(opened), len(queries)
        opened.clear()
        queries.clear()
        cursor = 0
        pages = []
        started = time.perf_counter()
        while True:
            page = semantic.semantic_selection(library.catalog, space_id="new", processor_id="new",
                                               after_asset_id=cursor, limit=4, scan_limit=4)
            pages.append(page)
            if page["coverage_complete"]:
                break
            assert page["after_asset_id"] > cursor
            cursor = page["after_asset_id"]
        new_ms = (time.perf_counter() - started) * 1000
        assert [target for page in pages for target in page["targets"]] == old["targets"]
        assert sum(page["out_of_scope"]["count"] for page in pages) == old["out_of_scope"]["count"]
        assert (old_open, len(opened)) == (12, 12)
        assert (old_sql, len(queries)) == (3, 3)
        assert old["checked"] == 12 and pages[0]["checked"] == 4
        print(f"baseline/paged: first checked 12/4; format probes 12/12; "
              f"selector SQL 3/3; elapsed_ms {old_ms:.3f}/{new_ms:.3f} (one warm synthetic sample)")
    finally:
        library.close()


def test_selection_reports_empty_pages_and_can_cancel_before_next_page(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    names = tuple(f"photo-{index}.jpg" for index in range(5))
    library = build_library(tmp_path, names)
    try:
        monkeypatch.setattr(semantic, "SELECTION_PAGE_SIZE", 2)
        monkeypatch.setattr(semantic, "image_eligibility",
                            lambda path: (path.name == names[-1], "SYNTHETIC"))
        progress = []
        cancelled = [False]
        def on_page(checked: int, targets: int, excluded: int) -> None:
            progress.append((checked, targets, excluded))
            cancelled[0] = True
        first = semantic.semantic_selection(
            library.catalog, space_id="new-space", processor_id="new-provider", limit=5000,
            progress_callback=on_page, cancel_check=lambda: cancelled[0],
        )
        assert progress == [(2, 0, 2)]
        assert first["coverage_complete"] is False and first["checked"] == 2
        second = semantic.semantic_selection(
            library.catalog, space_id="new-space", processor_id="new-provider",
            after_asset_id=first["after_asset_id"], limit=5000,
        )
        assert second["coverage_complete"] is True
        assert [target["asset_id"] for target in second["targets"]] == [library.assets[names[-1]]]
    finally:
        library.close()


@pytest.mark.parametrize("error_code", ["SOURCE_FILE_MISSING", "INPUT_UNSTABLE"])
def test_duplicate_location_pages_cancel_without_skipping_asset_and_resume(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, error_code: str
) -> None:
    from photo_search.jobs import queue as jobs

    library = build_library(tmp_path, ("first.jpg",))
    try:
        asset_id = library.assets["first.jpg"]
        row = library.catalog.read_one("SELECT sha256 FROM assets WHERE asset_id=?", (asset_id,))
        with library.catalog.write() as connection:
            job_id = jobs.enqueue(connection, subject_type="asset", subject_id=str(asset_id),
                                  input_revision=str(row["sha256"]), task_type="image_embedding",
                                  processor_id="new-provider", now_ms=1)
            connection.execute("UPDATE jobs SET state='FAILED', last_error_code=? WHERE job_id=?",
                               (error_code, job_id))
            for index in range(9):
                name = f"copy-{index}.jpg"
                connection.execute(
                    "INSERT INTO file_locations(source_id,relative_path,path_key,asset_id,size,mtime_ns,availability) "
                    "SELECT source_id,?,?,asset_id,size,mtime_ns,'PRESENT' FROM file_locations "
                    "WHERE asset_id=? ORDER BY location_id LIMIT 1", (name, name, asset_id),
                )
        monkeypatch.setattr(semantic, "LOCATION_PROBE_PAGE_SIZE", 3)
        probes = []
        def eligible(path: Path) -> tuple[bool, str]:
            probes.append(path.name)
            return (True, "JPEG") if path.name == "copy-8.jpg" else (False, "UNREADABLE")
        monkeypatch.setattr(semantic, "image_eligibility", eligible)
        monkeypatch.setattr(semantic, "_location_matches_catalog",
                            lambda location: location["relative_path"] == "copy-8.jpg")
        original_read = library.catalog.read_all
        page_sizes = []
        def read(sql: str, parameters: tuple = ()) -> list:
            rows = original_read(sql, parameters)
            if "AND l.location_id > ? ORDER BY l.location_id LIMIT ?" in sql:
                page_sizes.append(len(rows))
            return rows
        monkeypatch.setattr(library.catalog, "read_all", read)
        checkpoints = []
        def checkpoint() -> None:
            assert not library.catalog.connection.in_transaction
            checkpoints.append(len(probes))
        first = semantic.semantic_selection(
            library.catalog, space_id="new-space", processor_id="new-provider",
            source_id=library.source_id, checkpoint=checkpoint,
            cancel_check=lambda: bool(page_sizes) and len(checkpoints) >= 3,
        )
        assert first["checked"] == 0 and first["after_asset_id"] == 0
        assert not first["coverage_complete"] and first["targets"] == []
        assert max(page_sizes) <= 3 and len(probes) <= 4
        resumed = semantic.semantic_selection(
            library.catalog, space_id="new-space", processor_id="new-provider",
            source_id=library.source_id, after_asset_id=first["after_asset_id"],
        )
        assert resumed["coverage_complete"] and resumed["checked"] == 1
        assert resumed["targets"][0]["asset_id"] == asset_id
    finally:
        library.close()


def test_selection_progress_is_cumulative_and_not_duplicated(tmp_path, monkeypatch):
    names = tuple(f"candidate-{index:03d}.jpg" for index in range(70))
    library = build_library(tmp_path, names)
    try:
        monkeypatch.setattr(semantic, "image_eligibility", lambda path: (True, "JPEG"))
        updates = []
        result = semantic.semantic_selection(
            library.catalog, space_id="new", processor_id="new", scan_limit=70,
            progress_callback=lambda *values: updates.append(values),
        )
        assert updates == [(32, 32, 0), (64, 64, 0), (70, 70, 0)]
        assert result["checked"] == len(result["targets"]) == 70
    finally:
        library.close()
