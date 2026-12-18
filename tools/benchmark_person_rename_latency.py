"""Limited paired service benchmark. Run with an unused project-local output directory."""

import statistics
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path("tests").resolve()))
from p3_person_fixtures import PersonHarness

from photo_search.face.contract import FACE_SPEC_REVISION
from photo_search.persons import bundle, operations

root = Path(sys.argv[1]).resolve()
if not root.is_relative_to(Path(".tmp").resolve()):
    raise SystemExit("Output must be under the project .tmp directory")
if root.exists():
    raise SystemExit("Output path already exists; choose a new project-local directory")
h = PersonHarness(root)
people = [h.add_person(name="P" + str(n)) for n in (100, 1000, 5000)]
with h.catalog.write() as db:
    db.executemany(
        "INSERT INTO assets(sha256,byte_size,width,height,format,created_at,state) VALUES (?,1,1,1,'PNG',1,'ACTIVE')",
        [(f"{i:064x}",) for i in range(1, 10001)],
    )
    start = 1
    for n, p in zip((100, 1000, 5000), people):
        rows = [
            (f"{i:064x}", i, str(FACE_SPEC_REVISION), f"{i:064x}") for i in range(start, start + n)
        ]
        db.executemany(
            "INSERT INTO faces(face_id,asset_id,spec_revision,detector_id,ordinal,input_revision,location_id,bbox_json,landmarks_json,det_score,face_pixels,blur_variance,quality_state,quality_reason,artifact_id,face_revision,created_at,updated_at) VALUES (?,?,?,'det',0,?,NULL,'[]','[]',0.9,120,200,'OK',NULL,'artifact',1,1,1)",
            rows,
        )
        db.executemany(
            "INSERT INTO face_person_links(face_id,person_id,assignment_kind,decision,confidence,reason,revision,last_operation_id,created_at,updated_at) VALUES (?,?,'AUTO','CONFIRMED',0.9,NULL,1,NULL,1,1)",
            [(r[0], p) for r in rows],
        )
        start += n
new = operations._apply_rename


def old(connection, *, person_id, display_name, name_key, now_ms):
    before = {int(person_id): bundle.read_bundle(connection, int(person_id))}
    connection.execute(
        "UPDATE persons SET name = ?, name_key = ?, revision = revision + 1, updated_at = ? WHERE person_id = ?",
        (str(display_name), str(name_key), int(now_ms), int(person_id)),
    )
    after = {int(person_id): bundle.read_bundle(connection, int(person_id))}
    return before, after


for n, p in zip((100, 1000, 5000), people):
    results = {"old": [], "new": []}
    for i in range(6):
        kind = ("old", "new")[i % 2]
        operations._apply_rename = old if kind == "old" else new
        start = time.perf_counter()
        h.rename(p, f"{n}-{i}", f"req-{n}-{i}", i + 1)
        results[kind].append((time.perf_counter() - start) * 1000)
    print(
        n,
        "faces; 10000 assets; no published face entries, no image vectors; old/new ms",
        results,
        "medians",
        *[round(statistics.median(results[k]), 2) for k in ("old", "new")],
        flush=True,
    )
operations._apply_rename = new
h.close()
