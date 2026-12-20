"""Opt-in isolated inbox timing: pytest -q -s tests/performance/benchmark_person_inbox.py."""
import json
import os
import statistics
import subprocess
import types
from pathlib import Path
from time import perf_counter

import pytest
from p3_persons_page_fixtures import add_person, seed_library

from photo_search.face.contract import FACE_DETECTOR_ID, FACE_SPEC_REVISION
from photo_search.persons import albums


@pytest.mark.parametrize('size', [1000, 5000, 20000])
def test_mixed_inbox_timing(api_env, size):
    requested = size
    size += size // 8
    seed_library(api_env, {'seed.jpg': [(20, 20, 90, 90)]})
    cat = api_env.service.catalog
    people = [add_person(cat, name=f'candidate-{i}') for i in range(12)]
    with cat.write() as db:
        db.executemany('INSERT INTO assets(sha256,byte_size,width,height,format,created_at) VALUES (?,1,100,100,\'JPEG\',1)', [(f'{i+100000:064x}',) for i in range(size)])
        ids = [r[0] for r in db.execute('SELECT asset_id FROM assets ORDER BY asset_id DESC LIMIT ?', (size,))]
        rows = [(f'{i+100000:064x}', asset, FACE_SPEC_REVISION, FACE_DETECTOR_ID, f'{i+100000:064x}', 'LOW' if i%10==0 else 'OK', 'SMALL' if i%10==0 else None) for i, asset in enumerate(ids)]
        db.executemany("INSERT INTO faces(face_id,asset_id,spec_revision,detector_id,ordinal,input_revision,bbox_json,landmarks_json,det_score,face_pixels,blur_variance,quality_state,quality_reason,artifact_id,face_revision,created_at,updated_at) VALUES (?,?,?,?,0,?,'[1,2,3,4]','[]',0.9,4000,200,?,?,'artifact',1,1,1)", rows)
        db.executemany("INSERT INTO face_person_links(face_id,person_id,assignment_kind,decision,confidence,reason,revision,created_at,updated_at) VALUES (?,?,'AUTO',?,?,?,1,1,1)", [(r[0], people[i%12], 'CONFIRMED' if i%13==0 else 'SUGGESTED', .9, None if i%13==0 else 'BORDERLINE') for i,r in enumerate(rows) if i%3==0])
        db.executemany("INSERT INTO face_inbox_hidden(face_id,ignore_state) VALUES (?,?)", [(r[0], 'TEMPORARY' if i%2 else 'EXCLUDED') for i,r in enumerate(rows) if i%37==0])
        db.executemany("INSERT INTO face_assignment_controls(face_id,mode,revision,updated_at) VALUES (?,'MANUAL_UNASSIGNED',1,1)", [(r[0],) for i,r in enumerate(rows) if i%41==0])
    if os.environ.get("INBOX_BENCH_INDEXED") == "1":
        with cat.write() as db:
            db.execute(
                "INSERT INTO face_index_generations(generation_id,space_id,processor_id,spec_revision,dimension,metric,normalization,state,is_active,created_at,updated_at) "
                "VALUES ('ready','bench','bench',?,512,'cosine','L2','READY',1,1,1)",
                (FACE_SPEC_REVISION,),
            )
            db.executemany(
                "INSERT INTO face_index_entries(generation_id,face_id,artifact_id,confirmation_revision,confirmed_at,state) "
                "VALUES ('ready',?,'artifact',1,1,'CONFIRMED')",
                [(row[0],) for index, row in enumerate(rows) if index % 2 == 0],
            )
    # Execute the committed implementation against the exact same generated DB.
    revision = os.environ.get("INBOX_BENCH_BASELINE", "76b34f8")
    source = subprocess.check_output(
        ["git", "show", f"{revision}:src/photo_search/persons/albums.py"], text=True, encoding="utf-8"
    )
    baseline = types.ModuleType("photo_search.persons._inbox_baseline")
    baseline.__package__ = "photo_search.persons"
    exec(compile(source, "<inbox baseline>", "exec"), baseline.__dict__)
    total = albums.inbox_summary(cat)["total"]
    assert total >= requested, (requested, total)
    samples = int(os.environ.get("INBOX_BENCH_SAMPLES", "3"))
    measured = {"baseline": {}, "current": {}}
    counts = {}
    plans = {}

    def measure(label, name, fn):
        statements = []
        cat.connection.set_trace_callback(statements.append)
        start = perf_counter()
        try:
            result = fn()
        finally:
            cat.connection.set_trace_callback(None)
        elapsed = (perf_counter() - start) * 1000
        measured[label].setdefault(name, []).append(elapsed)
        counts[label + ":" + name] = len(statements)
        if name in ("first", "expand", "summary") and label + ":" + name not in plans:
            prefix = "SELECT REASON, HIDDEN" if name == "summary" else "WITH ELIGIBLE"
            statement = next((q for q in statements if q.lstrip().upper().startswith(prefix)), None)
            if statement:
                plans[label + ":" + name] = [row["detail"] for row in cat.read_all("EXPLAIN QUERY PLAN " + statement)]
        return result

    for index in range(samples):
        implementations = [("baseline", baseline), ("current", albums)]
        if index % 2:
            implementations.reverse()
        outputs = {}
        for label, module in implementations:
            first = measure(label, "first", lambda: module.inbox_group_page(cat, limit=30, cursor=None))
            summary = measure(label, "summary", lambda: module.inbox_summary(cat))
            next_page = measure(label, "next", lambda: module.inbox_group_page(
                cat, limit=30, cursor=first["next_cursor"]
            ))
            group = next(card for card in first["cards"] if card["type"] == "candidate_group")
            expanded = measure(label, "expand", lambda: module.inbox_group_faces(
                cat, group_key=group["group_key"], limit=30, cursor=None
            ))
            repeat = measure(label, "repeat", lambda: module.inbox_group_page(cat, limit=30, cursor=None))
            outputs[label] = (first, summary, next_page, expanded, repeat)
        for old, new in zip(outputs["baseline"], outputs["current"], strict=True):
            assert all(new[key] == value for key, value in old.items())

        def replay_ten():
            cursor = None
            cards = []
            for _ in range(10):
                page = baseline.inbox_group_page(cat, limit=30, cursor=cursor)
                cards.extend(page["cards"])
                cursor = page["next_cursor"]
                if not cursor:
                    break
            return cards

        historical = measure("baseline", "replay_ten", replay_ten)
        last = historical[-1]
        anchor = last["group_key"] if last["type"] == "candidate_group" else "face:" + last["face"]["face_id"]
        recovered = measure("current", "anchor_window", lambda: albums.inbox_group_page(
            cat, limit=30, cursor=None, anchor=anchor
        ))
        assert len(recovered["cards"]) <= 30 and recovered["anchor_found"]
        assert last in recovered["cards"]
    api_times = {}
    if os.environ.get("INBOX_BENCH_API") == "1":
        async def scenario(client):
            await api_env.authenticate(client)

            async def timed(name, path, params=None):
                started = perf_counter()
                response = await client.get(path, params=params)
                api_times[name] = (perf_counter() - started) * 1000
                assert response.status_code == 200
                return response.json()

            first = await timed("first", "/api/v1/faces/inbox/groups", {"limit": 30})
            await timed("summary", "/api/v1/faces/inbox/summary")
            await timed("next", "/api/v1/faces/inbox/groups", {"limit": 30, "cursor": first["next_cursor"]})
            group = next(card for card in first["cards"] if card["type"] == "candidate_group")
            expanded = await timed("expand", "/api/v1/faces/inbox/groups/" + group["group_key"], {"limit": 30})
            await timed("repeat", "/api/v1/faces/inbox/groups", {"limit": 30})
            face_id = expanded["faces"][0]["face_id"]
            albums.set_inbox_visibility(cat, face_ids=[face_id], hidden=True)
            await timed("refresh_after_hide", "/api/v1/faces/inbox/groups", {"limit": 30})

        api_env.scenario(scenario)
        print(f"INBOX_API requested={requested} ms={api_times}", flush=True)
    report = {"requested": requested, "face_rows": size, "inbox_total": total,
              "baseline_revision": revision, "samples_ms": measured, "sql_counts": counts, "plans": plans,
              "api_ms": api_times}
    suffix = "indexed" if os.environ.get("INBOX_BENCH_INDEXED") == "1" else "unindexed"
    destination = Path("test-results") / f"inbox-perf-paired-{suffix}-{requested}-{samples}.json"
    destination.parent.mkdir(parents=True, exist_ok=True)
    destination.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    medians = {label: {name: round(statistics.median(values), 2) for name, values in data.items()}
               for label, data in measured.items()}
    print(f"INBOX_PAIRED requested={requested} inbox={total} samples={samples} medians_ms={medians} sql={counts}", flush=True)
