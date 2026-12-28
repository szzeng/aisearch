"""The display cache is durable, isolated, and never an authority for writes."""
from __future__ import annotations

import asyncio
import json
import threading

import pytest

from photo_search import source_statistics as cache
from photo_search.ingestion.service import CatalogService
from photo_search.refresh import progress as refresh_progress


def _item(source, *, count=1, profile=None):
    return {"source_id": source["source_id"], "root_path": source["root_path"],
            "profile": profile, "model_key": None,
            "detail": {"counts": {"assets": count, "locations_present": count, "locations_missing": 0},
                       "progress": {"stages": {name: {"state": "PENDING"} for name in
                                    ("semantic", "taken_time", "gps", "place", "face", "ocr")}}}}


def test_snapshot_transactions_invalidation_identity_and_reopen(api_env):
    service = api_env.service
    source = service.register_source(display_name="A", root_path=api_env.library)
    catalog = service.catalog
    first = cache.reserve(catalog, source_id=source["source_id"])
    assert cache.save(catalog, token=first, items=[_item(source)])["saved"]
    assert cache.load(catalog, model_key=None)["snapshots"][0]["stale"] is False

    old = cache.reserve(catalog, source_id=source["source_id"])
    newer = cache.reserve(catalog, source_id=source["source_id"])
    assert cache.save(catalog, token=newer, items=[_item(source, count=3)])["saved"]
    assert not cache.save(catalog, token=old, items=[_item(source, count=2)])["saved"]
    late = cache.reserve(catalog, source_id=source["source_id"])
    cache.invalidate(catalog)
    assert not cache.save(catalog, token=late, items=[_item(source, count=4)])["saved"]
    entry = cache.load(catalog, model_key=None)["snapshots"][0]
    assert entry["detail"]["counts"]["assets"] == 3 and entry["stale"]

    token = cache.reserve(catalog, source_id=source["source_id"])
    wrong = {**_item(source), "root_path": "wrong"}
    assert not cache.save(catalog, token=token, items=[wrong])["saved"]
    invalid = _item(source)
    invalid["detail"]["progress"]["stages"].pop("ocr")
    assert not cache.save(catalog, token=token, items=[invalid])["saved"]
    assert cache.load(catalog, model_key=None)["snapshots"][0]["detail"]["counts"]["assets"] == 3
    reopened = CatalogService.open(data_root=api_env.data_root)
    try:
        assert cache.load(reopened.catalog, model_key=None)["snapshots"][0]["detail"]["counts"]["assets"] == 3
        assert cache.load(reopened.catalog, model_key="different")["snapshots"][0]["model_changed"]
    finally:
        reopened.close()
    service.delete_source(source["source_id"])
    assert cache.load(catalog, model_key=None)["snapshots"] == []
    assert catalog.read_one("SELECT value FROM metadata WHERE key=?", (cache.PREFIX + str(source["source_id"]),)) is None


def test_independent_sources_do_not_supersede_each_other(api_env):
    a = api_env.service.register_source(display_name="A", root_path=api_env.library)
    b = api_env.service.register_source(display_name="B", root_path=api_env.tmp_path / "other")
    catalog = api_env.service.catalog
    token_a = cache.reserve(catalog, source_id=a["source_id"])
    token_b = cache.reserve(catalog, source_id=b["source_id"])
    cache.reserve(catalog, source_id=999999)
    assert cache.save(catalog, token=token_a, items=[_item(a)])["saved"]
    assert cache.save(catalog, token=token_b, items=[_item(b)])["saved"]
    first = cache.reserve(catalog, source_id=a["source_id"])
    second = cache.reserve(catalog, source_id=a["source_id"])
    assert not cache.save(catalog, token=first, items=[_item(a, count=8)])["saved"]
    assert cache.save(catalog, token=second, items=[_item(a, count=9)])["saved"]


def test_corrupt_and_future_snapshots_are_ignored(api_env):
    source = api_env.service.register_source(display_name="A", root_path=api_env.library)
    catalog = api_env.service.catalog
    token = cache.reserve(catalog, source_id=source["source_id"])
    assert cache.save(catalog, token=token, items=[_item(source)])["saved"]
    key = cache.PREFIX + str(source["source_id"])
    with catalog.write() as connection:
        original = connection.execute("SELECT value FROM metadata WHERE key=?", (key,)).fetchone()[0]
        connection.execute("UPDATE metadata SET value=? WHERE key=?", ("{broken", key))
    assert cache.load(catalog, model_key=None)["snapshots"] == []
    future = json.loads(original)
    future["version"] = 999
    with catalog.write() as connection:
        connection.execute("UPDATE metadata SET value=? WHERE key=?", (json.dumps(future), key))
    assert cache.load(catalog, model_key=None)["snapshots"] == []


def test_scan_invalidation_and_failed_cache_write_do_not_stop_scanning(api_env, monkeypatch):
    source = api_env.service.register_source(display_name="A", root_path=api_env.library)
    catalog = api_env.service.catalog
    token = cache.reserve(catalog, source_id=source["source_id"])
    assert cache.save(catalog, token=token, items=[_item(source)])["saved"]
    late = cache.reserve(catalog, source_id=source["source_id"])
    result = api_env.service.start_scan(source["source_id"])
    assert result["state"] == "QUEUED"
    assert cache.load(catalog, model_key=None)["snapshots"][0]["stale"]
    assert not cache.save(catalog, token=late, items=[_item(source, count=99)])["saved"]
    token = cache.reserve(catalog, source_id=source["source_id"])
    assert cache.save(catalog, token=token, items=[_item(source, count=99)])["reason"] == "scan_active"

    other = api_env.service.register_source(display_name="B", root_path=api_env.tmp_path / "other")
    monkeypatch.setattr(cache, "invalidate_connection", lambda connection: (_ for _ in ()).throw(RuntimeError("failure")))
    assert api_env.service.start_scan(other["source_id"])["state"] == "QUEUED"


def test_api_statistics_restore_and_security(api_env):
    source = api_env.service.register_source(display_name="A", root_path=api_env.library)

    async def scenario(client):
        assert (await client.get("/api/v1/source-statistics")).status_code == 401
        csrf = await api_env.authenticate(client)
        assert (await client.get("/api/v1/source-statistics")).json()["snapshots"] == []
        response = await client.post(f"/api/v1/source-statistics/{source['source_id']}",
                                     json={}, headers=api_env.post_headers(csrf))
        assert response.status_code == 200, response.text
        assert response.json()["saved"] is True
        saved = (await client.get("/api/v1/source-statistics")).json()["snapshots"]
        assert len(saved) == 1 and saved[0]["stale"] is False
        assert "root_path" not in str(saved)

    api_env.scenario(scenario)


def test_api_save_failure_still_returns_readable_statistics(api_env, monkeypatch):
    source = api_env.service.register_source(display_name="A", root_path=api_env.library)
    token = cache.reserve(api_env.service.catalog, source_id=source["source_id"])
    assert cache.save(api_env.service.catalog, token=token, items=[_item(source, count=17)])["saved"]

    def fail_save(*args, **kwargs):
        raise RuntimeError("injected persistence failure")

    monkeypatch.setattr(cache, "save", fail_save)

    async def scenario(client):
        csrf = await api_env.authenticate(client)
        result = await client.post(f"/api/v1/source-statistics/{source['source_id']}",
                                   json={}, headers=api_env.post_headers(csrf))
        assert result.status_code == 200, result.text
        assert result.json()["saved"] is False
        assert result.json()["detail"]["counts"]["assets"] == 0
        history = (await client.get("/api/v1/source-statistics")).json()["snapshots"]
        assert history[0]["detail"]["counts"]["assets"] == 17
        assert history[0]["stale"] is True

    api_env.scenario(scenario)


def test_data_roots_are_isolated(api_env):
    source = api_env.service.register_source(display_name="A", root_path=api_env.library)
    token = cache.reserve(api_env.service.catalog, source_id=source["source_id"])
    assert cache.save(api_env.service.catalog, token=token, items=[_item(source)])["saved"]
    second = CatalogService.open(data_root=api_env.tmp_path / "second-data-root")
    try:
        second.register_source(display_name="other", root_path=api_env.tmp_path / "second-library")
        assert cache.load(second.catalog, model_key=None)["snapshots"] == []
    finally:
        second.close()


def test_changed_source_identity_does_not_restore_prior_statistics(api_env):
    source = api_env.service.register_source(display_name="A", root_path=api_env.library)
    catalog = api_env.service.catalog
    token = cache.reserve(catalog, source_id=source["source_id"])
    assert cache.save(catalog, token=token, items=[_item(source)])["saved"]
    with catalog.write() as connection:
        connection.execute("UPDATE source_roots SET root_path=? WHERE source_id=?",
                           (str(api_env.tmp_path / "different"), source["source_id"]))
    assert cache.load(catalog, model_key=None)["snapshots"] == []


def test_scan_watermark_marks_shared_statistics_stale_when_invalidation_fails(api_env, monkeypatch):
    a = api_env.service.register_source(display_name="A", root_path=api_env.library)
    b = api_env.service.register_source(display_name="B", root_path=api_env.tmp_path / "other")
    catalog = api_env.service.catalog
    token = cache.reserve(catalog, source_id=a["source_id"])
    assert cache.save(catalog, token=token, items=[_item(a)])["saved"]
    monkeypatch.setattr(cache, "invalidate_connection", lambda connection: (_ for _ in ()).throw(RuntimeError("failure")))
    scan = api_env.service.start_scan(b["source_id"])
    with catalog.write() as connection:
        connection.execute("UPDATE scan_runs SET state='FAILED' WHERE scan_id=?", (scan["scan_id"],))
    assert cache.load(catalog, model_key=None)["snapshots"][0]["stale"]


def test_durable_face_batch_marks_history_stale_and_prevents_save(api_env):
    source = api_env.service.register_source(display_name="A", root_path=api_env.library)
    catalog = api_env.service.catalog
    token = cache.reserve(catalog, source_id=source["source_id"])
    assert cache.save(catalog, token=token, items=[_item(source)])["saved"]
    with catalog.write() as connection:
        connection.execute("INSERT INTO face_detail_batches(batch_id,source_id,upper_asset_id,state,created_at,updated_at) "
                           "VALUES('synthetic',?,0,'QUEUED',0,0)", (source["source_id"],))
    assert cache.load(catalog, model_key=None)["snapshots"][0]["stale"]
    token = cache.reserve(catalog, source_id=source["source_id"])
    assert cache.save(catalog, token=token, items=[_item(source)])["reason"] == "face_active"


def test_cancel_during_save_rolls_back_complete_snapshot(api_env):
    source = api_env.service.register_source(display_name="A", root_path=api_env.library)
    catalog = api_env.service.catalog
    first = cache.reserve(catalog, source_id=source["source_id"])
    assert cache.save(catalog, token=first, items=[_item(source, count=4)])["saved"]
    token = cache.reserve(catalog, source_id=source["source_id"])

    class CancelBetweenWrites:
        calls = 0

        def is_set(self):
            self.calls += 1
            return self.calls > 1

    with pytest.raises(RuntimeError, match="cancelled"):
        cache.save(catalog, token=token, items=[_item(source, count=9)], cancelled=CancelBetweenWrites())
    history = cache.load(catalog, model_key=None)["snapshots"][0]
    assert history["detail"]["counts"]["assets"] == 4
    assert history["stale"] is True


@pytest.mark.parametrize("started_before_read", [True, False])
def test_refresh_lifecycle_rejects_intermediate_statistic(api_env, monkeypatch, started_before_read):
    source = api_env.service.register_source(display_name="A", root_path=api_env.library)
    initial = cache.reserve(api_env.service.catalog, source_id=source["source_id"])
    assert cache.save(api_env.service.catalog, token=initial, items=[_item(source, count=7)])["saved"]
    build_started, release_build = threading.Event(), threading.Event()
    read_started, release_read = threading.Event(), threading.Event()
    original = refresh_progress.source_progress

    def blocked_progress(*args, **kwargs):
        read_started.set()
        assert release_read.wait(5)
        return original(*args, **kwargs)

    def build(_service, status, _source_ids):
        build_started.set()
        assert release_build.wait(5)
        status.finish(state="COMPLETE", elapsed_ms=0)

    monkeypatch.setattr(refresh_progress, "source_progress", blocked_progress)
    refresher = api_env.context.refresher()
    refresher._executor = build

    async def scenario(client):
        csrf = await api_env.authenticate(client)
        if started_before_read:
            refresher.start([source["source_id"]], mode="build")
            assert await asyncio.to_thread(build_started.wait, 5)
        task = asyncio.create_task(client.post(f"/api/v1/source-statistics/{source['source_id']}",
                                               json={}, headers=api_env.post_headers(csrf)))
        assert await asyncio.to_thread(read_started.wait, 5)
        if not started_before_read:
            refresher.start([source["source_id"]], mode="build")
            assert await asyncio.to_thread(build_started.wait, 5)
        release_build.set()
        assert await asyncio.to_thread(refresher.wait_idle, 5)
        release_read.set()
        response = await task
        assert response.status_code == 200, response.text
        assert response.json()["saved"] is False
        snapshots = (await client.get("/api/v1/source-statistics")).json()["snapshots"]
        assert snapshots[0]["detail"]["counts"]["assets"] == 7
        assert snapshots[0]["stale"] is True

    try:
        api_env.scenario(scenario)
    finally:
        release_build.set()
        release_read.set()


@pytest.mark.parametrize("started_before_read", [True, False])
def test_face_lifecycle_invalidates_and_rejects_intermediate_statistic(api_env, monkeypatch, started_before_read):
    source = api_env.service.register_source(display_name="A", root_path=api_env.library)
    token = cache.reserve(api_env.service.catalog, source_id=source["source_id"])
    assert cache.save(api_env.service.catalog, token=token, items=[_item(source, count=7)])["saved"]
    face_started, release_face = threading.Event(), threading.Event()
    read_started, release_read = threading.Event(), threading.Event()
    original = refresh_progress.source_progress

    def blocked_progress(*args, **kwargs):
        read_started.set()
        assert release_read.wait(5)
        return original(*args, **kwargs)

    def face(_service, _asset_id):
        face_started.set()
        assert release_face.wait(5)

    monkeypatch.setattr(refresh_progress, "source_progress", blocked_progress)
    runner = api_env.context.face_detail_runner()
    runner._executor = face

    async def scenario(client):
        csrf = await api_env.authenticate(client)
        if started_before_read:
            runner.submit(1)
            assert await asyncio.to_thread(face_started.wait, 5)
        task = asyncio.create_task(client.post(f"/api/v1/source-statistics/{source['source_id']}",
                                               json={}, headers=api_env.post_headers(csrf)))
        assert await asyncio.to_thread(read_started.wait, 5)
        if not started_before_read:
            runner.submit(1)
            assert await asyncio.to_thread(face_started.wait, 5)
        release_face.set()
        assert await asyncio.to_thread(runner.wait_idle, 5)
        release_read.set()
        response = await task
        assert response.status_code == 200, response.text
        assert response.json()["saved"] is False
        history = (await client.get("/api/v1/source-statistics")).json()["snapshots"][0]
        assert history["detail"]["counts"]["assets"] == 7 and history["stale"]

    try:
        api_env.scenario(scenario)
    finally:
        release_face.set()
        release_read.set()


def test_video_migration_masks_then_invalidates_effective_coverage(api_env):
    from photo_search.taken_time.effective_catalog import (
        backfill_batch,
        initialize_state,
        video_migration_batch,
    )

    api_env.add_photo('coverage-photo.jpg')
    source=api_env.register_source()
    api_env.scan(source['source_id'])
    catalog=api_env.service.catalog
    with catalog.write() as db:
        initialize_state(db,offset_minutes=0)
        backfill_batch(db,now_ms=1)
        backfill_batch(db,now_ms=2)
    item=_item(source)
    item['detail']['last_successful_scan']=catalog.read_one("SELECT last_successful_scan FROM source_roots WHERE source_id=?",(source['source_id'],))[0]
    item['detail']['counts']['effective_time']={'complete':True,'capture':0,'estimated':1,'unknown':0,'pending':0}
    token=cache.reserve(catalog,source_id=source['source_id'])
    assert cache.save(catalog,token=token,items=[item])['saved']
    assert cache.load(catalog,model_key=None)['snapshots'][0]['detail']['counts']['effective_time']=={'complete':False}
    assert cache.effective_time_coverage(catalog.connection,source['source_id'])=={'complete':False}
    late=cache.reserve(catalog,source_id=source['source_id'])
    with catalog.write() as db:
        while not video_migration_batch(db,now_ms=3)['complete']:
            pass
    assert not cache.save(catalog,token=late,items=[item])['saved']
    assert cache.load(catalog,model_key=None)['snapshots'][0]['stale']
    actual=cache.effective_time_coverage(catalog.connection,source['source_id'])
    assert actual == {'complete':True,'capture':0,'estimated':1,'unknown':0,'pending':0}
    item['detail']['counts']['effective_time']=actual
    token=cache.reserve(catalog,source_id=source['source_id'])
    assert cache.save(catalog,token=token,items=[item])['saved']
    restored=cache.load(catalog,model_key=None)['snapshots'][0]
    assert not restored['stale'] and restored['detail']['counts']['effective_time']==actual
