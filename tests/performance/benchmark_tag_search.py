"""Optional CLI comparison. Specify this file explicitly to pytest, never a real catalog."""

import json
import os
import statistics
import time
from pathlib import Path

from tag_search_fixtures import SEARCH, personal, request

from photo_search.api import routes
from photo_search.search.documents import rebuild_all


def test_tag_search_timing(api_env):
    base = os.getenv("TAG_SEARCH_BASELINE") == "1"
    cat = api_env.service.catalog
    source = api_env.register_source()["source_id"]
    tag = personal(cat, "户外", [])
    with cat.write() as db:
        db.executemany(
            "INSERT INTO assets(sha256,byte_size,created_at) VALUES(?,1,1)",
            ((f"{i:064x}",) for i in range(10000)),
        )
        db.execute(
            "INSERT INTO file_locations(source_id,relative_path,path_key,asset_id,size,mtime_ns,availability) "
            "SELECT ?,name,name,asset_id,1,1,'PRESENT' FROM (SELECT asset_id,"
            "CASE WHEN asset_id%10=0 THEN 'sunset-' ELSE 'photo-' END ||asset_id||'.jpg' name FROM assets)",
            (source,),
        )
        db.execute(
            "INSERT INTO asset_tags(asset_id,tag_id,source,decision) "
            "SELECT asset_id,?,'USER','INCLUDE' FROM assets WHERE asset_id<=6000",
            (tag,),
        )
    rebuild_all(cat)
    is_baseline = "e2-baseline-code" in Path(routes.__file__).parts
    assert is_baseline == base, routes.__file__
    samples = {}

    async def scenario(client):
        h = api_env.post_headers(await api_env.authenticate(client))

        async def sample(text, tagged, cold):
            payload = request(cat, tag, original_query=text, retrieval_mode="text", page_size=50)
            if not tagged:
                del payload["tag_filter"]
            if cold:
                # Simulate a committed catalog change without modifying the selected members.
                with cat.write() as db:
                    db.execute(
                        "UPDATE tags SET member_version=member_version+1 WHERE tag_id=?", (tag,)
                    )
            start = time.perf_counter()
            response = await client.post(SEARCH, headers=h, json=payload)
            elapsed = (time.perf_counter() - start) * 1000
            assert response.status_code == 200, response.text[:200]
            body = response.json()
            assert len(body["hits"]) == 50
            expected = 6000 if tagged else 10000
            assert body["total_candidates"] == (expected // 10 if text else expected), body[
                "total_candidates"
            ]
            return elapsed

        for text in ("", "sunset"):
            label = "text" if text else "filter"
            await sample(text, False, False)
            for _ in range(11):
                for mode in ["plain"] if base else ["plain", "tag_cold", "tag_repeat"]:
                    elapsed = await sample(text, mode != "plain", mode == "tag_cold")
                    samples.setdefault(label + "_" + mode, []).append(round(elapsed, 2))

    api_env.scenario(scenario)
    report = {
        "source": str(routes.__file__),
        "median_ms": {k: statistics.median(v) for k, v in samples.items()},
        "samples": samples,
    }
    path = Path("test-results") / ("tag-search-before.json" if base else "tag-search-after.json")
    path.write_text(json.dumps(report, indent=2), encoding="utf-8")
