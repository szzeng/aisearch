"""Paired synthetic selection observation; writes no user data or real library files."""
from __future__ import annotations

import importlib.util
import json
import statistics
import subprocess
import sys
import time
import uuid
from pathlib import Path

root = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(root / "src"), str(root / "tests")]
import p2_search_fixtures as fixtures  # noqa: E402

from photo_search.indexing import semantic  # noqa: E402
from photo_search.refresh.pipeline import _ClassificationOperation  # noqa: E402
from photo_search.refresh.state import RefreshStatus  # noqa: E402


def main() -> None:
    temp = root / ".tmp" / "f1-selection-comparison" / uuid.uuid4().hex
    temp.mkdir(parents=True, exist_ok=True)
    baseline = temp / "baseline_semantic.py"
    baseline.write_bytes(subprocess.check_output([
        "git", "show", "ce1451b25e06c5a5419eee560b8f37519ec22ab2:src/photo_search/indexing/semantic.py"
    ], cwd=root))
    spec = importlib.util.spec_from_file_location("f1_baseline_semantic", baseline)
    old = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(old)
    original_write = fixtures.write_jpeg
    def unique_jpeg(path, *, index):
        output = original_write(path, index=index)
        with output.open("ab") as stream:
            stream.write(f"synthetic-{index}".encode())
        return fixtures.stamp(output)
    fixtures.write_jpeg = unique_jpeg
    library = fixtures.build_library(temp, tuple(f"f1-{i:04d}.jpg" for i in range(512)))
    original_read = library.catalog.read_all
    calls = {"queries": 0, "files": 0, "updates": 0}
    status = RefreshStatus(refresh_id="perf", source_ids=[1], batch_size=256, started_at_ms=0)
    status.set_activity(phase="semantic", detail="classifying_images", completed=0, cycle="perf")

    def read(sql, parameters=()):
        if "FROM file_locations AS f INDEXED BY" in sql:
            calls["queries"] += 1
        return original_read(sql, parameters)

    original_eligible = semantic.image_eligibility
    def eligible(path):
        calls["files"] += 1
        return original_eligible(path)

    def update(checked, candidates, excluded):
        calls["updates"] += 1
        status.set_activity(phase="semantic", detail="classifying_images", cycle="perf",
                            completed=checked, candidates=candidates, excluded=excluded)

    operations = {name: _ClassificationOperation(status, name) for name in (
        "reading_candidate_page", "checking_image_format", "checking_video_poster",
        "checking_alternate_location",
    )}
    def operation(name):
        return operations[name]

    library.catalog.read_all = read
    old.image_eligibility = semantic.image_eligibility = eligible
    result = {"baseline": [], "current": []}
    try:
        for index in range(10):
            name, module = (("baseline", old) if index % 2 == 0 else ("current", semantic))
            calls.update(queries=0, files=0, updates=0)
            started = time.perf_counter()
            kwargs = {"operation": operation} if name == "current" else {}
            output = module.semantic_selection(library.catalog, space_id="f1-perf", processor_id="f1-perf",
                                               progress_callback=update, checkpoint=lambda: None, **kwargs)
            elapsed = (time.perf_counter() - started) * 1000
            assert output["checked"] == len(output["targets"]) == 512
            result[name].append({"elapsed_ms": elapsed, **calls})
        result["medians_ms"] = {key: statistics.median(x["elapsed_ms"] for x in result[key])
                                for key in ("baseline", "current")}
        print(json.dumps(result, ensure_ascii=False, indent=2))
    finally:
        library.close()


if __name__ == "__main__":
    main()
