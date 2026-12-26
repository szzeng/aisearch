from __future__ import annotations

import threading
import time

from photo_search.refresh.pause import RefreshPause


def _wait_until(predicate, timeout=2):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return
        time.sleep(0.005)
    raise AssertionError("condition not reached")


def test_pause_renews_without_holding_condition_and_resumes():
    pause = RefreshPause()
    calls = []
    pause.pause()
    pause.pause()
    assert pause.state() == "PAUSING"

    def lease():
        calls.append(pause.state())

    worker = threading.Thread(target=lambda: pause.checkpoint(lease_check=lease, interval=0.02))
    worker.start()
    _wait_until(lambda: pause.state() == "PAUSED" and len(calls) >= 3)
    pause.resume()
    pause.resume()
    worker.join(2)
    assert not worker.is_alive()
    assert pause.state() == "RUNNING"
    assert len(calls) >= 4


def test_close_wakes_paused_worker_and_lease_failure_exits():
    pause = RefreshPause()
    pause.pause()
    worker = threading.Thread(target=pause.checkpoint)
    worker.start()
    _wait_until(lambda: pause.state() == "PAUSED")
    pause.close()
    worker.join(2)
    assert not worker.is_alive()

    failing = RefreshPause()
    failing.pause()
    def lease():
        raise RuntimeError("lost lease")
    try:
        failing.checkpoint(lease_check=lease)
    except RuntimeError as error:
        assert str(error) == "lost lease"
    else:
        raise AssertionError("lease failure was swallowed")


def test_face_stage_exits_slot_and_releases_sessions_before_pause(monkeypatch):
    from photo_search.refresh import pipeline as filter_pipeline
    monkeypatch.setattr(filter_pipeline, "_photo_enrichment_ids", lambda _catalog, assets: assets)
    from types import SimpleNamespace

    from photo_search.face import service as face_service
    from photo_search.face.service import BACKGROUND_MODEL_SLOT
    from photo_search.refresh import pipeline

    class Pause:
        pending = False
        waits = 0

        def requested(self):
            return self.pending

        def checkpoint(self):
            assert not BACKGROUND_MODEL_SLOT.owned_by_current_thread()
            assert cache.releases == 1
            self.pending = False
            self.waits += 1

    class Cache:
        releases = 0

        def verified_weights(self, data_root):
            pass

        def release_sessions(self):
            self.releases += 1

    pause, cache = Pause(), Cache()
    calls = []

    def detect(*args, **kwargs):
        # detect now performs preparation and publication outside the model slot;
        # run_queue separately protects each inference task before claiming it.
        assert not BACKGROUND_MODEL_SLOT.owned_by_current_thread()
        calls.append(True)
        if len(calls) == 1:
            pause.pending = True
            assert not kwargs['claim_check']()
        return {'enqueue': {'targets': 2, 'queued': 1}, 'run': {'steps': 1},
                'association': {'reconciled': 0}}

    monkeypatch.setattr(face_service, 'detect', detect)
    result = pipeline._face_stage(SimpleNamespace(read_all=lambda *args: []), None, {1, 2}, engine_cache=cache,
                                  pause_control=pause)
    assert len(calls) == 2 and pause.waits == 1
    assert result['steps'] == 2
    assert result['state'] == 'OK'


def test_ocr_stage_releases_sessions_before_pause_and_continues(monkeypatch):
    from photo_search.refresh import pipeline as filter_pipeline
    monkeypatch.setattr(filter_pipeline, "_photo_enrichment_ids", lambda _catalog, assets: assets)
    from types import SimpleNamespace

    from photo_search.face.service import BACKGROUND_MODEL_SLOT
    from photo_search.ocr import service, weights
    from photo_search.refresh import pipeline
    from photo_search.runtime.background_slot import background_model_slot

    class Pause:
        pending = False
        waits = 0

        def requested(self):
            return self.pending

        def checkpoint(self):
            assert not BACKGROUND_MODEL_SLOT.owned_by_current_thread()
            assert cache.releases == 1
            self.pending = False
            self.waits += 1

    class Cache:
        releases = 0

        def release_sessions(self):
            self.releases += 1

    pause, cache = Pause(), Cache()
    calls = []
    monkeypatch.setattr(weights, 'resolve_and_verify', lambda root: None)
    monkeypatch.setattr(service, 'ocr_targets', lambda catalog, asset_ids: [
        {'asset_id': item} for item in asset_ids
    ])
    monkeypatch.setattr(service, 'enqueue_targets', lambda *args, **kwargs: {'queued': 2})
    monkeypatch.setattr(service, 'processor_id_for_request', lambda request: 'ocr')

    def run(*args, **kwargs):
        calls.append(True)
        if len(calls) == 1:
            with background_model_slot():
                pause.pending = True
                assert kwargs['stop_check']()
            return {'steps': 1, 'stopped': True, 'pending_jobs': 1}
        return {'steps': 1, 'stopped': False, 'pending_jobs': 0}

    monkeypatch.setattr(service, 'run_queue', run)
    result = pipeline._ocr_stage(SimpleNamespace(now_ms=lambda: 1), None, {1, 2},
                                 engine_cache=cache, pause_control=pause)
    assert len(calls) == 2 and pause.waits == 1
    assert result['steps'] == 2
    assert result['state'] == 'OK'


def test_refresher_pause_resume_race_and_close_wake():
    from photo_search.api.refresher import LibraryRefresher

    ready = threading.Event()
    proceed = threading.Event()
    started = []

    class Service:
        def close(self):
            pass

    def execute(service, status, source_ids):
        started.append(tuple(source_ids))
        ready.set()
        assert proceed.wait(3)
        refresher._pause.checkpoint()
        status.finish(state='COMPLETE', elapsed_ms=0)

    refresher = LibraryRefresher(Service, executor=execute)
    initial = refresher.start([1], mode='build')
    assert ready.wait(2)
    try:
        for _ in range(25):
            assert refresher.set_paused(1, paused=True)['pause_state'] == 'PAUSING'
            assert refresher.set_paused(1, paused=False)['pause_state'] == 'RUNNING'
        refresher.set_paused(1, paused=True)
        refresher.start([2], mode='build')
        proceed.set()
        _wait_until(lambda: refresher.status()['pause_state'] == 'PAUSED')
        status = refresher.status()
        assert status['refresh_id'] == initial['refresh_id']
        assert status['running'] and status['worker_alive']
        assert status['pending_builds'] == [[2]]
        assert started == [(1,)]
        assert refresher.close(timeout=3)
        assert started == [(1,)]
        assert not refresher.status()['running']
        assert refresher.status()['pause_state'] == 'RUNNING'
    finally:
        proceed.set()
        refresher.close(timeout=3)


def test_wait_for_model_slot_excludes_paused_time(monkeypatch):
    from photo_search.refresh import pipeline

    class Pause:
        pending = True

        def requested(self):
            return self.pending

        def checkpoint(self):
            time.sleep(0.08)
            self.pending = False

    pause = Pause()
    monkeypatch.setattr(pipeline, 'MODEL_STAGE_SLOT_WAIT_SECONDS', 0.04)
    with pipeline._background_model_slot(pause_control=pause):
        assert not pause.pending


def test_refresher_rejects_unsupported_scope_and_finished_task():
    import pytest

    from photo_search.api.refresher import LibraryRefresher

    class Service:
        def close(self):
            pass

    for scope, mode in ((None, 'build'), ([1, 2], 'build'), ([1], 'refresh')):
        ready, finish = threading.Event(), threading.Event()
        def execute(service, status, source_ids):
            ready.set()
            assert finish.wait(3)
            status.finish(state='COMPLETE', elapsed_ms=0)
        refresher = LibraryRefresher(Service, executor=execute)
        refresher.start(scope, mode=mode)
        assert ready.wait(2)
        try:
            with pytest.raises(ValueError):
                refresher.set_paused(1, paused=True)
        finally:
            finish.set()
            assert refresher.wait_idle(3)
            with pytest.raises(ValueError):
                refresher.set_paused(1, paused=False)
            refresher.close()


def test_pause_request_after_natural_completion_is_rejected():
    import pytest

    from photo_search.api.refresher import LibraryRefresher

    cleaning, release = threading.Event(), threading.Event()

    class Service:
        def close(self):
            cleaning.set()
            assert release.wait(3)

    def execute(service, status, source_ids):
        status.finish(state='COMPLETE', elapsed_ms=0)

    refresher = LibraryRefresher(Service, executor=execute)
    refresher.start([1], mode='build')
    try:
        assert cleaning.wait(2)
        with pytest.raises(ValueError):
            refresher.set_paused(1, paused=True)
    finally:
        release.set()
        assert refresher.wait_idle(3)
        refresher.close()
    assert refresher.status()['state'] == 'COMPLETE'
    assert refresher.status()['pause_state'] == 'RUNNING'


def test_face_queue_stops_claiming_after_current_image(monkeypatch):
    from types import SimpleNamespace

    from photo_search.face import service
    from photo_search.face.service import BACKGROUND_MODEL_SLOT

    pause = RefreshPause()
    calls = []

    class Scheduler:
        def run_once(self, *args, **kwargs):
            assert BACKGROUND_MODEL_SLOT.owned_by_current_thread()
            calls.append(1)
            pause.pause()
            return True

    monkeypatch.setattr(service, 'face_processor_spec', lambda **kw: SimpleNamespace(task_type='face'))
    monkeypatch.setattr(service, 'build_scheduler', lambda *args: Scheduler())
    monkeypatch.setattr(service, 'record_runtime_evidence', lambda *args, **kwargs: {'capability_revision': '1'})
    monkeypatch.setattr(service, 'face_executor', lambda *args, **kwargs: lambda job: {})
    monkeypatch.setattr(service, 'job_counts', lambda *args, **kwargs: {})
    monkeypatch.setattr(service, 'pending_job_count', lambda *args, **kwargs: 1)
    catalog = SimpleNamespace(now_ms=lambda: 1, lease_now_ms=lambda: 1, lease_seconds=120, data_root=None)
    result = service.run_queue(catalog, engine_cache=object(), claim_check=lambda: not pause.requested())
    assert result['steps'] == 1 and len(calls) == 1
    assert not BACKGROUND_MODEL_SLOT.owned_by_current_thread()


def test_ocr_gpu_queue_stops_after_current_image_and_exits_slot(monkeypatch):
    from types import SimpleNamespace

    from photo_search.face.service import BACKGROUND_MODEL_SLOT
    from photo_search.ocr import contract, service

    pause = RefreshPause()
    calls = []

    class Scheduler:
        def __init__(self, *args, **kwargs):
            self.job_ids = None

        def recover_blocked(self, **kwargs):
            pass

        def run_once(self, *args, **kwargs):
            assert BACKGROUND_MODEL_SLOT.owned_by_current_thread()
            calls.append(1)
            pause.pause()
            return True

    class Heartbeat:
        def __init__(self, *args, **kwargs):
            pass

        def close(self):
            pass

    monkeypatch.setattr(service.scheduler_engine, 'Scheduler', Scheduler)
    monkeypatch.setattr(service, 'OcrLeaseHeartbeat', Heartbeat)
    monkeypatch.setattr(service, 'reconcile_retired_ocr_jobs', lambda *args, **kwargs: None)
    monkeypatch.setattr(service, 'ocr_processor_spec', lambda device: SimpleNamespace())
    monkeypatch.setattr(service, 'ocr_executor', lambda *args, **kwargs: lambda job: {})
    monkeypatch.setattr(service, '_processor_has_work',
                        lambda catalog, processor, *args, **kwargs: processor == contract.OCR_GPU_PROCESSOR_ID)
    monkeypatch.setattr(service, 'record_runtime_evidence', lambda *args, **kwargs: {
        'capability_revision': '1', 'qualified_devices': ['gpu']})
    monkeypatch.setattr(service, '_coordinate_gpu_fallbacks', lambda *args, **kwargs: [])
    monkeypatch.setattr(service, 'job_counts', lambda *args, **kwargs: {})
    monkeypatch.setattr(service, 'pending_job_count', lambda *args, **kwargs: 1)
    catalog = SimpleNamespace(lease_seconds=2, lease_now_ms=lambda: 1, now_ms=lambda: 1,
                              data_root=None, read_all=lambda *args: [])
    result = service.run_queue(catalog, engine_cache=object(), stop_check=pause.requested)
    assert result['stopped'] and result['steps'] == 1 and len(calls) == 1
    assert not BACKGROUND_MODEL_SLOT.owned_by_current_thread()


def test_ocr_cpu_queue_stops_after_current_image(monkeypatch):
    from types import SimpleNamespace

    from photo_search.ocr import contract, service

    pause = RefreshPause()
    calls = []

    class Scheduler:
        def __init__(self, *args, **kwargs):
            self.job_ids = None

        def run_once(self, *args, **kwargs):
            calls.append(1)
            pause.pause()
            return True

    class Heartbeat:
        def __init__(self, *args, **kwargs):
            pass

        def close(self):
            pass

    monkeypatch.setattr(service.scheduler_engine, 'Scheduler', Scheduler)
    monkeypatch.setattr(service, 'OcrLeaseHeartbeat', Heartbeat)
    monkeypatch.setattr(service, 'reconcile_retired_ocr_jobs', lambda *args, **kwargs: None)
    monkeypatch.setattr(service, 'ocr_processor_spec', lambda device: SimpleNamespace())
    monkeypatch.setattr(service, 'ocr_executor', lambda *args, **kwargs: lambda job: {})
    monkeypatch.setattr(service, '_processor_has_work',
                        lambda catalog, processor, *args, **kwargs: processor == contract.OCR_CPU_PROCESSOR_ID)
    monkeypatch.setattr(service, 'record_runtime_evidence', lambda *args, **kwargs: {
        'capability_revision': '1', 'qualified_devices': ['cpu']})
    monkeypatch.setattr(service, 'job_counts', lambda *args, **kwargs: {})
    monkeypatch.setattr(service, 'pending_job_count', lambda *args, **kwargs: 1)
    catalog = SimpleNamespace(lease_seconds=2, lease_now_ms=lambda: 1, now_ms=lambda: 1,
                              data_root=None, read_all=lambda *args: [])
    result = service.run_queue(catalog, engine_cache=object(), stop_check=pause.requested)
    assert result['stopped'] and result['steps'] == 1 and len(calls) == 1


def test_face_fast_resume_after_claim_stop_continues_remaining_page(monkeypatch):
    from photo_search.refresh import pipeline as filter_pipeline
    monkeypatch.setattr(filter_pipeline, "_photo_enrichment_ids", lambda _catalog, assets: assets)
    from types import SimpleNamespace

    from photo_search.face import service
    from photo_search.refresh import pipeline

    pause = RefreshPause()
    calls = []
    class Cache:
        def verified_weights(self, root):
            pass
        def release_sessions(self):
            pass
    def detect(*args, **kwargs):
        calls.append(1)
        if len(calls) == 1:
            pause.pause()
            assert not kwargs['claim_check']()
            pause.resume()
        return {'enqueue': {'targets': 2, 'queued': 1}, 'run': {'steps': 1},
                'association': {'reconciled': 0}}
    monkeypatch.setattr(service, 'detect', detect)
    result = pipeline._face_stage(SimpleNamespace(read_all=lambda *args: []), None, {1, 2}, engine_cache=Cache(),
                                  pause_control=pause)
    assert result['state'] == 'OK' and result['steps'] == 2 and len(calls) == 2
    assert result['queued'] == 1


def test_ocr_fast_resume_after_stop_does_not_report_cancelled(monkeypatch):
    from photo_search.refresh import pipeline as filter_pipeline
    monkeypatch.setattr(filter_pipeline, "_photo_enrichment_ids", lambda _catalog, assets: assets)
    from types import SimpleNamespace

    from photo_search.ocr import service, weights
    from photo_search.refresh import pipeline

    pause = RefreshPause()
    calls = []
    class Cache:
        def release_sessions(self):
            pass
    monkeypatch.setattr(weights, 'resolve_and_verify', lambda root: None)
    monkeypatch.setattr(service, 'ocr_targets', lambda catalog, asset_ids: [
        {'asset_id': item} for item in asset_ids])
    monkeypatch.setattr(service, 'enqueue_targets', lambda *args, **kwargs: {'queued': 2})
    monkeypatch.setattr(service, 'processor_id_for_request', lambda request: 'ocr')
    def run(*args, **kwargs):
        calls.append(1)
        if len(calls) == 1:
            pause.pause()
            assert kwargs['stop_check']()
            pause.resume()
            return {'steps': 1, 'stopped': True, 'pending_jobs': 1}
        return {'steps': 1, 'stopped': False, 'pending_jobs': 0}
    monkeypatch.setattr(service, 'run_queue', run)
    result = pipeline._ocr_stage(SimpleNamespace(now_ms=lambda: 1), None, {1, 2},
                                 engine_cache=Cache(), pause_control=pause)
    assert result['state'] == 'OK' and result['steps'] == 2 and len(calls) == 2


def test_closing_during_cpu_task_checkpoint_does_not_claim_more(monkeypatch):
    from types import SimpleNamespace

    from photo_search.refresh import pipeline
    from photo_search.taken_time import service as taken_time

    for stage in ('gps_or_place', 'taken_time'):
        pause = RefreshPause()
        pause.pause()
        cancelled = threading.Event()
        calls = []
        errors = []
        class Scheduler:
            catalog = SimpleNamespace(now_ms=lambda: 1)
            def run_once(self, *args, **kwargs):
                calls.append(1)
                return True
        scheduler = Scheduler()
        def stop_check():
            pause.checkpoint()
            return cancelled.is_set()
        monkeypatch.setattr(taken_time, 'taken_time_processor_spec', lambda: object())
        monkeypatch.setattr(taken_time, 'build_scheduler', lambda *args: scheduler)
        monkeypatch.setattr(taken_time, 'record_runtime_evidence', lambda *args, **kwargs: {})
        monkeypatch.setattr(taken_time, 'taken_time_executor', lambda *args, **kwargs: object())
        monkeypatch.setattr(taken_time, 'job_counts', lambda *args: {})
        monkeypatch.setattr(taken_time, 'pending_job_count', lambda *args: 0)
        def execute():
            try:
                if stage == 'taken_time':
                    taken_time.run_queue(scheduler.catalog, stop_check=stop_check)
                else:
                    pipeline._drain(scheduler, lambda request: {}, cap=10, stop_check=stop_check)
            except BaseException as error:
                errors.append(error)
        worker = threading.Thread(target=execute)
        worker.start()
        try:
            _wait_until(lambda: pause.state() == 'PAUSED')
            cancelled.set()
            pause.close()
            worker.join(2)
            assert not worker.is_alive() and not errors and calls == []
        finally:
            cancelled.set()
            pause.close()
            worker.join(2)


def test_terminal_status_hides_previously_requested_pause_during_cleanup():
    from photo_search.api.refresher import LibraryRefresher

    entered, finish, cleaning, release = (threading.Event() for _ in range(4))
    class Service:
        def close(self):
            cleaning.set()
            assert release.wait(3)
    def execute(service, status, source_ids):
        entered.set()
        assert finish.wait(3)
        status.finish(state='COMPLETE', elapsed_ms=0)
    refresher = LibraryRefresher(Service, executor=execute)
    refresher.start([1], mode='build')
    try:
        assert entered.wait(2)
        assert refresher.set_paused(1, paused=True)['pause_state'] == 'PAUSING'
        finish.set()
        assert cleaning.wait(2)
        snapshot = refresher.status()
        assert snapshot['running'] and snapshot['state'] == 'COMPLETE'
        assert snapshot['pause_state'] == 'RUNNING'
    finally:
        finish.set()
        release.set()
        assert refresher.wait_idle(3)
        refresher.close()


def test_poll_refresh_deduplicates_discards_stale_and_retries() -> None:
    import shutil
    import subprocess
    from pathlib import Path

    import pytest

    node = shutil.which('node')
    if not node:
        pytest.skip('Node is not installed')
    script = r'''
const fs = require('fs'), vm = require('vm'), assert = require('assert/strict');
let source = fs.readFileSync('src/photo_search/web/app.js','utf8');
source = source.replace('  if (document.readyState === "loading") {',
  '  globalThis.testUI = {state, els, renderRefresh, pollRefresh, changeBuildPause, refreshActivityText, setRequest(fn) { request = fn; }};\n  if (document.readyState === "loading") {');
function element() { return {children:[], hidden:false, className:'', textContent:'',
  appendChild(child){this.children.push(child);return child;}, setAttribute(){},
  querySelectorAll(){return [];}}; }
let timers = new Map(), nextTimer = 1;
const ctx = {document:{readyState:'loading',addEventListener(){},createElement:element},
  Date, setTimeout(fn){let id=nextTimer++;timers.set(id,fn);return id;},
  clearTimeout(id){timers.delete(id);}};
ctx.window = ctx; vm.createContext(ctx); vm.runInContext(source,ctx);
let ui=ctx.testUI, requests=[];
let pauseButton=element();
pauseButton.hasAttribute=name=>name==='data-pause-source';
pauseButton.getAttribute=name=>name==='data-pause-source'?'1':null;
ui.els.sourcesList=element();
ui.els.sourcesList.querySelectorAll=selector=>selector==='[data-pause-source]'?[pauseButton]:[];
ui.els.refreshStatus=element();
ui.els.refreshLibrary=element(); ui.els.buildAllLibrary=element(); ui.state.sources=[{source_id:1}];
ui.setRequest((path,opts)=>new Promise((resolve,reject)=>requests.push({path,opts,resolve,reject})));
const running={state:'SCANNING',running:true,worker_alive:true,mode:'build',source_ids:[1],pending_builds:[],pause_state:'RUNNING'};
const pausing={...running,pause_state:'PAUSING'};
const paused={...running,pause_state:'PAUSED'};
const tick=()=>new Promise(resolve=>setImmediate(resolve));
(async()=>{
  assert.ok(ui.refreshActivityText(pausing).includes("正在等待当前建库操作到达安全暂停点。"));
  assert.ok(ui.refreshActivityText({...pausing,activity:{phase:"semantic"}}).includes("正在等待当前建库操作到达安全暂停点。"));
  assert.ok(!ui.refreshActivityText({...paused,activity:{phase:"semantic",waiting_reason:"MODEL_RESOURCE"}}).includes("后台任务暂时让出资源，等待后继续。"));
  ui.renderRefresh({...running,state:'COMPLETE'}); assert.equal(pauseButton.hidden,true);
  ui.renderRefresh(running); assert.equal(pauseButton.hidden,false);
  ui.pollRefresh(); ui.pollRefresh();
  assert.equal(requests.length,1);
  ui.changeBuildPause(1); assert.equal(requests.length,2);
  requests[1].resolve({body:pausing}); await tick();
  assert.equal(ui.state.refreshStatus.pause_state,'PAUSING');
  assert.equal(requests.length,2);
  requests[0].resolve({body:running}); await tick();
  assert.equal(ui.state.refreshStatus.pause_state,'PAUSING');
  assert.equal(requests.length,3); // stale response triggers an immediate post-pause read
  assert.equal(timers.size,0);
  requests[2].reject({message:'temporary'}); await tick();
  assert.equal(timers.size,1);
  let [id,fn]=[...timers][0]; timers.delete(id); fn();
  requests[3].resolve({body:paused}); await tick();
  assert.equal(ui.state.refreshStatus.pause_state,'PAUSED');
  assert.equal(timers.size,1);
  ui.changeBuildPause(1); requests[4].reject({code:'BUSY',message:'retry'}); await tick();
  assert.equal(ui.state.refreshRenderKey,null);
  ui.renderRefresh(paused); assert.notEqual(ui.state.refreshRenderKey,null);
  ui.pollRefresh();
  ui.changeBuildPause(1); requests[6].resolve({body:running}); await tick();
  requests[5].reject({code:'NETWORK',message:'stale'}); await tick();
  assert.equal(requests.length,8); // rejected stale read also triggers immediate refresh
  requests[7].resolve({body:running}); await tick();
})().catch(e=>{console.error(e);process.exitCode=1;});
'''
    result = subprocess.run([node, '-e', script], cwd=Path(__file__).resolve().parents[2],
                            capture_output=True, text=True, encoding='utf-8', timeout=10)
    assert result.returncode == 0, result.stderr


def test_face_index_pause_stops_at_event_boundary_without_finishing_generation():
    from types import SimpleNamespace

    from photo_search.face.index import FaceIndexCoordinator

    pause = RefreshPause()
    events = []
    def process_next(*, now_ms):
        events.append(now_ms)
        pause.pause()
        return True
    fake = SimpleNamespace(process_next=process_next, catalog=SimpleNamespace())
    processed = FaceIndexCoordinator.process_all(
        fake, now_ms=1, claim_check=lambda: not pause.requested())
    assert processed == 1 and events == [1]


def test_face_reconcile_pause_leaves_next_asset_for_resume(monkeypatch):
    from types import SimpleNamespace

    from photo_search.face import index

    pause = RefreshPause()
    seen = []
    pending = [1, 2]
    class Index:
        spec_revision = 'fixture'
        generation_id = 'fixture'
        def active_generation(self):
            return 'fixture'
        def process_all(self, **kwargs):
            assert not kwargs['claim_check']()
            return 0
    def queued(*args, **kwargs):
        return [{'asset_id': item} for item in pending]
    def reconcile_asset(catalog, *, index, asset_id, spec_revision):
        seen.append(asset_id)
        pending.remove(asset_id)
        pause.pause()
        return [{'action': 'NEW_GROUP'}]
    monkeypatch.setattr(index, 'queued_assets', queued)
    monkeypatch.setattr(index, '_index_complete', lambda *args, **kwargs: True)
    monkeypatch.setattr(index, '_reconcile_asset', reconcile_asset)
    catalog = SimpleNamespace(now_ms=lambda: 1)
    first = index.reconcile(catalog, coordinator=Index(), spec_revision='fixture',
                            claim_check=lambda: not pause.requested())
    assert first['processed'] == 1 and pending == [2]
    pause.resume()
    second = index.reconcile(catalog, coordinator=Index(), spec_revision='fixture',
                             claim_check=lambda: not pause.requested())
    assert second['processed'] == 1 and seen == [1, 2] and not pending


def test_face_close_before_pause_observed_stops_claims(monkeypatch):
    from photo_search.refresh import pipeline as filter_pipeline
    monkeypatch.setattr(filter_pipeline, "_photo_enrichment_ids", lambda _catalog, assets: assets)
    from types import SimpleNamespace

    from photo_search.face import service
    from photo_search.refresh import pipeline

    pause = RefreshPause()
    cancelled = threading.Event()
    calls = []
    class Cache:
        def verified_weights(self, root):
            pass
        def release_sessions(self):
            pass
    def detect(*args, **kwargs):
        calls.append(1)
        pause.pause()
        cancelled.set()
        pause.close()
        assert not kwargs['claim_check']()
        return {'enqueue': {'targets': 2, 'queued': 1}, 'run': {'steps': 1},
                'association': {'reconciled': 0}}
    deferred = []
    def persist(*args, **kwargs):
        deferred.append(kwargs['assets'])
        return {'queued': 1}
    monkeypatch.setattr(pipeline, '_persist_deferred_face_jobs', persist)
    monkeypatch.setattr(service, 'detect', detect)
    result = pipeline._face_stage(SimpleNamespace(read_all=lambda *args: []), None, {1, 2}, engine_cache=Cache(),
                                  pause_control=pause, cancel_check=cancelled.is_set)
    assert result['reason'] == 'CANCELLED' and result['steps'] == 1 and len(calls) == 1
    assert deferred == [{1, 2}]


def test_close_does_not_start_another_lease_check_after_wakeup():
    pause = RefreshPause()
    calls = []
    pause.pause()
    worker = threading.Thread(target=lambda: pause.checkpoint(
        lease_check=lambda: calls.append(1), interval=60))
    worker.start()
    try:
        _wait_until(lambda: pause.state() == 'PAUSED')
        assert calls == [1]
        pause.close()
        worker.join(2)
        assert not worker.is_alive() and calls == [1]
    finally:
        pause.close()
        worker.join(2)


def test_cancelled_encoder_release_does_not_swallow_close_failure(monkeypatch):
    import pytest

    from photo_search.face import service as face_service
    from photo_search.refresh import pipeline
    from photo_search.runtime.background_slot import BackgroundSlotBusy

    slot = threading.RLock()
    monkeypatch.setattr(face_service, "BACKGROUND_MODEL_SLOT", slot)
    def release():
        raise BackgroundSlotBusy("synthetic close failure")
    with pytest.raises(BackgroundSlotBusy, match="synthetic close failure"):
        pipeline._release_encoder_under_slot(release, lambda: True)
    acquired = []
    def other_thread():
        held = slot.acquire(blocking=False)
        acquired.append(held)
        if held:
            slot.release()
    thread = threading.Thread(target=other_thread)
    thread.start()
    thread.join(timeout=2)
    assert not thread.is_alive() and acquired == [True]


def test_semantic_task_slot_reports_wait_and_resume_without_losing_flush():
    from photo_search.refresh import pipeline

    class Pause:
        pending = True
        def requested(self):
            return self.pending
        def checkpoint(self):
            self.pending = False

    events = []
    with pipeline._semantic_task_slot(None, Pause(), None, lambda: events.append("flushed"),
                                      waiting_callback=lambda value: events.append(value)):
        events.append("acquired")
    assert events == ["flushed", True, False, "acquired"]


def test_projection_pause_waits_between_batches_and_resumes(monkeypatch):
    from types import SimpleNamespace

    from photo_search.refresh import pipeline
    from photo_search.search import documents

    pause = RefreshPause()
    first_done = threading.Event()
    continue_first = threading.Event()
    calls = []
    result = []

    def catch_up(catalog, *, batches, batch_size, before_batch):
        for _ in range(2):
            assert before_batch()
            calls.append(1)
            if len(calls) == 1:
                first_done.set()
                assert continue_first.wait(3)
        return {"processed": 2, "written": 2, "deferred_batches": 0, "state": "SYNCED"}

    monkeypatch.setattr(documents, "catch_up", catch_up)
    monkeypatch.setattr(documents, "queue_depth", lambda connection: 0)
    worker = threading.Thread(target=lambda: result.append(pipeline._catch_up_projection(
        SimpleNamespace(connection=object()), cancel_check=lambda: False, pause_control=pause)))
    worker.start()
    try:
        assert first_done.wait(2)
        pause.pause()
        continue_first.set()
        _wait_until(lambda: pause.state() == "PAUSED")
        assert calls == [1]
        pause.resume()
        worker.join(2)
        assert not worker.is_alive() and calls == [1, 1]
        assert result[0]["state"] == "SYNCED"
    finally:
        continue_first.set()
        pause.close()
        worker.join(3)


def test_semantic_index_checks_pause_between_complete_batches():
    from types import SimpleNamespace

    from photo_search.indexing.store import IndexCoordinator

    pause = RefreshPause()
    seen = []

    def process_batch(*, now_ms, max_events):
        seen.append(1)
        pause.pause()
        return 1

    fake = SimpleNamespace(ensure_scalar_indexes=lambda: {}, process_batch=process_batch, BATCH_SIZE=1)
    count = IndexCoordinator.process_all(fake, now_ms=1, limit=3,
                                         before_batch=lambda: not pause.requested())
    assert count == 1 and seen == [1]
    pause.resume()
    assert not pause.requested()


def test_pause_request_returns_while_catalog_write_lock_is_held(tmp_path):
    import sqlite3

    from photo_search.api.refresher import LibraryRefresher
    from photo_search.catalog.db import Catalog

    db_path = tmp_path / "catalog" / "catalog.db"
    seed = Catalog.open(db_path)
    seed.close()
    ready, proceed, entering, committed = (threading.Event() for _ in range(4))

    class Service:
        def close(self):
            pass

    def execute(service, status, source_ids):
        catalog = Catalog.open(db_path)
        try:
            ready.set()
            assert proceed.wait(3)
            entering.set()
            with catalog.write() as connection:
                connection.execute("CREATE TABLE pause_lock_test(value INTEGER)")
            committed.set()
            refresher._pause.checkpoint()
            status.finish(state="COMPLETE", elapsed_ms=0)
        finally:
            catalog.close()

    refresher = LibraryRefresher(Service, executor=execute)
    lock = sqlite3.connect(db_path, isolation_level=None)
    try:
        refresher.start([1], mode="build")
        assert ready.wait(5)
        lock.execute("BEGIN IMMEDIATE")
        proceed.set()
        assert entering.wait(2)
        started = time.monotonic()
        assert refresher.set_paused(1, paused=True)["pause_state"] == "PAUSING"
        assert time.monotonic() - started < 0.5
        assert not committed.is_set()
        lock.execute("ROLLBACK")
        _wait_until(lambda: refresher._pause.state() == "PAUSED", timeout=4)
        assert committed.is_set()
        refresher.set_paused(1, paused=False)
        assert refresher.wait_idle(5)
    finally:
        proceed.set()
        if lock.in_transaction:
            lock.execute("ROLLBACK")
        lock.close()
        refresher.close(timeout=5)


def test_semantic_pause_does_not_wait_for_busy_model_slot_to_release(monkeypatch):
    from photo_search.face import service as face_service
    from photo_search.refresh import pipeline

    slot = threading.RLock()
    monkeypatch.setattr(face_service, "BACKGROUND_MODEL_SLOT", slot)
    pause = RefreshPause()
    pause.pause()
    released = []
    acquired = []
    errors = []

    def run():
        try:
            with pipeline._semantic_task_slot(None, pause, lambda: released.append(1), lambda: None):
                acquired.append(1)
        except BaseException as error:
            errors.append(error)

    slot.acquire()
    worker = threading.Thread(target=run)
    worker.start()
    try:
        _wait_until(lambda: pause.state() == "PAUSED", timeout=1)
        assert released == [] and acquired == []
        pause.resume()
    finally:
        slot.release()
        pause.close()
        worker.join(3)
    assert not worker.is_alive() and not errors
    assert released == [1] and acquired == [1]


def test_semantic_close_wakes_pause_without_waiting_for_busy_model_slot(monkeypatch):
    from photo_search.face import service as face_service
    from photo_search.refresh import pipeline

    slot = threading.RLock()
    monkeypatch.setattr(face_service, "BACKGROUND_MODEL_SLOT", slot)
    pause = RefreshPause()
    pause.pause()
    cancelled = threading.Event()
    released = []
    finished = []

    def run():
        try:
            with pipeline._semantic_task_slot(
                    cancelled.is_set, pause, lambda: released.append(1), lambda: None):
                raise AssertionError("cancelled worker acquired the model slot")
        except pipeline._BackgroundModelSlotCancelled:
            finished.append(True)

    slot.acquire()
    worker = threading.Thread(target=run)
    worker.start()
    try:
        _wait_until(lambda: pause.state() == "PAUSED", timeout=1)
        cancelled.set()
        pause.close()
        worker.join(2)
        assert not worker.is_alive() and finished == [True] and released == []
    finally:
        cancelled.set()
        pause.close()
        slot.release()
        worker.join(3)


def test_pause_release_does_not_swallow_release_failure(monkeypatch):
    import pytest

    from photo_search.face import service as face_service
    from photo_search.refresh import pipeline
    from photo_search.runtime.background_slot import BackgroundSlotBusy

    monkeypatch.setattr(face_service, "BACKGROUND_MODEL_SLOT", threading.RLock())
    pause = RefreshPause()
    pause.pause()

    def fail():
        raise BackgroundSlotBusy("release failure")

    with pytest.raises(BackgroundSlotBusy, match="release failure"):
        pipeline._release_at_pause_boundary(pause, fail)
    assert pause.state() == "PAUSING"


def test_projection_shutdown_while_paused_starts_no_next_batch(monkeypatch):
    from types import SimpleNamespace

    from photo_search.refresh import pipeline
    from photo_search.search import documents

    pause = RefreshPause()
    cancelled = threading.Event()
    entered = threading.Event()
    result = []
    calls = []

    def catch_up(catalog, *, batches, batch_size, before_batch):
        calls.append(1)
        pause.pause()
        entered.set()
        if before_batch():
            calls.append(2)
        return {"processed": 1, "written": 1, "deferred_batches": 0, "state": "LAGGING"}

    monkeypatch.setattr(documents, "catch_up", catch_up)
    monkeypatch.setattr(documents, "queue_depth", lambda connection: 1)
    worker = threading.Thread(target=lambda: result.append(pipeline._catch_up_projection(
        SimpleNamespace(connection=object()), cancel_check=cancelled.is_set, pause_control=pause)))
    worker.start()
    try:
        assert entered.wait(2)
        _wait_until(lambda: pause.state() == "PAUSED")
        cancelled.set()
        pause.close()
        worker.join(2)
        assert not worker.is_alive() and calls == [1] and result[0]["state"] == "CANCELLED"
    finally:
        cancelled.set()
        pause.close()
        worker.join(3)


def test_encoder_release_wait_can_be_cancelled_after_it_starts(monkeypatch):
    from contextlib import contextmanager

    from photo_search.face import service as face_service
    from photo_search.refresh import pipeline
    from photo_search.runtime import background_slot

    slot = threading.RLock()
    monkeypatch.setattr(face_service, "BACKGROUND_MODEL_SLOT", slot)
    cancelled = threading.Event()
    waiting = threading.Event()
    released = []
    original_slot = background_slot.background_model_slot

    @contextmanager
    def observed_slot(**kwargs):
        try:
            with original_slot(**kwargs):
                yield
        except background_slot.BackgroundSlotBusy:
            waiting.set()
            raise

    monkeypatch.setattr(background_slot, "background_model_slot", observed_slot)

    def run():
        pipeline._release_encoder_under_slot(lambda: released.append(1), cancelled.is_set)

    slot.acquire()
    worker = threading.Thread(target=run)
    worker.start()
    try:
        assert waiting.wait(2)
        cancelled.set()
        worker.join(2)
        assert not worker.is_alive() and released == []
    finally:
        cancelled.set()
        slot.release()
        worker.join(3)


def test_projection_checks_pause_after_busy_refusal_before_next_stage(monkeypatch):
    from types import SimpleNamespace

    from photo_search.refresh import pipeline
    from photo_search.search import documents

    pause = RefreshPause()
    refused = threading.Event()
    results = []

    def catch_up(catalog, **kwargs):
        pause.pause()
        refused.set()
        return {"processed": 0, "written": 0, "deferred_batches": 1, "state": "LAGGING"}

    monkeypatch.setattr(documents, "catch_up", catch_up)
    monkeypatch.setattr(documents, "queue_depth", lambda connection: 1)
    worker = threading.Thread(target=lambda: results.append(pipeline._catch_up_projection(
        SimpleNamespace(connection=object()), cancel_check=lambda: False, pause_control=pause)))
    worker.start()
    try:
        assert refused.wait(2)
        _wait_until(lambda: pause.state() == "PAUSED", timeout=1)
        assert results == []
        pause.resume()
        worker.join(2)
        assert not worker.is_alive() and results[0]["state"] == "LAGGING"
        assert results[0]["remaining"] == 1
    finally:
        pause.close()
        worker.join(2)


def test_semantic_fast_repause_while_waiting_to_release_busy_slot(monkeypatch):
    from contextlib import contextmanager

    from photo_search.face import service as face_service
    from photo_search.refresh import pipeline
    from photo_search.runtime import background_slot

    slot = threading.RLock()
    monkeypatch.setattr(face_service, "BACKGROUND_MODEL_SLOT", slot)
    original_slot = background_slot.background_model_slot
    waiting = threading.Event()
    pause = RefreshPause()
    cancelled = threading.Event()
    released, finished = [], []

    @contextmanager
    def observed_slot(**kwargs):
        try:
            with original_slot(**kwargs):
                yield
        except background_slot.BackgroundSlotBusy:
            if not pause.requested():
                waiting.set()
            raise

    monkeypatch.setattr(background_slot, "background_model_slot", observed_slot)

    def run():
        try:
            with pipeline._semantic_task_slot(
                    cancelled.is_set, pause, lambda: released.append(1), lambda: None):
                finished.append(True)
        except pipeline._BackgroundModelSlotCancelled:
            pass

    slot.acquire()
    pause.pause()
    worker = threading.Thread(target=run)
    worker.start()
    try:
        _wait_until(lambda: pause.state() == "PAUSED", timeout=2)
        pause.resume()
        assert waiting.wait(2)
        pause.pause()
        _wait_until(lambda: pause.state() == "PAUSED", timeout=1)
        assert not released and not finished
        pause.resume()
        slot.release()
        worker.join(3)
        assert not worker.is_alive() and released == [1] and finished == [True]
    finally:
        cancelled.set()
        pause.close()
        if slot._is_owned():
            slot.release()
        worker.join(3)
