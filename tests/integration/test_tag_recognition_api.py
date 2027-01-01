"""Exercise management through the real HTTP, foreground writer and lifecycle boundaries."""

import asyncio
import threading

import pytest

from photo_search.api import routes
from photo_search.api.models import TagRecognitionRequest
from photo_search.api.tag_incremental_worker import TagIncrementalWorker
from photo_search.tags import recognition
from photo_search.tags.runs import Rule, TagRunner
from tests.integration.test_auto_tags_lifecycle import until
from tests.integration.test_auto_tags_runs import SPACE, FakeEncoder, seed
from tools.diagnostics.packaged_api_smoke import summarize

PATH = "/api/v1/tags/recognition"


async def status(client):
    response = await client.get(PATH)
    assert response.status_code == 200, response.text
    body = response.json()
    assert not {"lease_token", "prompts", "rule_json", "threshold"} & set(body)
    assert len(body["revision"]) == 64
    return body


def command(body, action, request_id):
    return {
        "request_id": request_id,
        "library_id": body["library_id"],
        "action": action,
        "revision": body["revision"],
    }


def test_no_default_automatic_work_or_client_rules(api_env, monkeypatch):
    async def scenario(client):
        assert (await client.get(PATH)).status_code == 401
        headers = api_env.post_headers(await api_env.authenticate(client))
        state = await status(client)
        assert not state["enabled"] and state["run"] is None and state["actions"] == []
        assert not state["approved_count"] and not state["indexed"] and state["reason"]
        base = command(state, "start", "no-rules")
        assert (await client.post(PATH, json=base)).status_code == 403
        assert (await client.post(PATH, headers=headers, json=base)).status_code == 503
        async with api_env.app.router.lifespan_context(api_env.app):
            assert api_env.context._tag_worker is None
            assert 'id="themes-recognition"' in (await client.get("/")).text
            assert "/tags/recognition" in (await client.get("/web/tag-albums.js")).text
            for invalid in (
                {"action": "pause"},
                {"batch_id": None},
                {"batch_id": "unexpected"},
                {"action": "set_threshold"},
                {"revision": 1},
                {"revision": "bad"},
                {"request_id": False},
                {"rules": []},
                {"prompts": ["x"]},
                {"threshold": 0.1},
                {"force": True},
                {"enabled": True},
                {"path": "anything"},
            ):
                result = await client.post(PATH, headers=headers, json={**base, **invalid})
                assert result.status_code == 422, result.text
            for action in ("start", "rebuild", "enable", "resume_incremental", "retry_incremental"):
                result = await client.post(PATH, headers=headers, json={**base, "action": action})
                assert result.status_code == 409, result.text
            assert (await status(client)) == state
            assert api_env.context._tag_worker is None
            monkeypatch.setenv("PHOTO_SEARCH_TAGS_PREVIEW", "0")
            assert 'id="themes-recognition"' not in (await client.get("/")).text
            assert (await client.get(PATH)).status_code == 404
            assert (await client.post(PATH, headers=headers, json=base)).status_code == 404
            db = api_env.service.catalog.connection
            assert not db.execute("SELECT 1 FROM tag_requests").fetchone()
            assert not db.execute("SELECT 1 FROM tag_runs").fetchone()
            assert db.execute("SELECT enabled FROM tag_incremental_state").fetchone()[0] == 0

    api_env.scenario(scenario)


def test_recognition_through_worker_and_request_replay(api_env, monkeypatch):
    identity, _ = seed(api_env.data_root)
    pending, release = threading.Event(), threading.Event()
    original = TagRunner.__init__

    class HoldEncoder(FakeEncoder):
        def encode(self, texts):
            pending.set()
            assert release.wait(12)
            return super().encode(texts)

    def fake_init(self, *args, **kwargs):
        original(self, *args, **{**kwargs, "encoder_factory": HoldEncoder})

    monkeypatch.setattr(TagRunner, "__init__", fake_init)

    async def scenario(client):
        async with api_env.app.router.lifespan_context(api_env.app):
            headers = api_env.post_headers(await api_env.authenticate(client))

            async def post(payload, expected=200):
                response = await client.post(PATH, headers=headers, json=payload)
                assert response.status_code == expected, response.text
                if expected == 200:
                    assert response.json() == {"ok": True}

            state = await status(client)
            assert state["library_id"] == identity and state["indexed"]
            assert not state["approved_count"] and not state["enabled"]
            await post(command(state, "start", "untrusted"), 409)
            monkeypatch.setattr(
                recognition,
                "approved_rules",
                lambda s: (Rule("T099", ("music",), 0.75),) if s == SPACE else (),
            )
            state = await status(client)
            assert "start" in state["actions"] and "enable" not in state["actions"]
            start = command(state, "start", "first")
            await post({**start, "library_id": "wrong"}, 409)
            try:

                def fail_start(worker):
                    raise RuntimeError("injected thread failure")

                with monkeypatch.context() as patch:
                    patch.setattr(TagIncrementalWorker, "start", fail_start)
                    await post(start, 503)
                    assert api_env.context._tag_worker is None
                    assert (await status(client))["run"]["state"] == "READY"
                await asyncio.gather(post(start), post(start))
                await until(pending.is_set)
                active = await status(client)
                assert active["run"]["state"] == "RUNNING"
                assert "lease_token" not in active["run"]
                batch = active["run"]["batch_id"]
                pause = {**command(active, "pause", "pause"), "batch_id": batch}
                await post({**pause, "batch_id": "other"}, 409)
                await post(pause)
                paused = await status(client)
                assert paused["run"]["state"] == "PAUSED"
                await post({**pause, "action": "cancel"}, 409)
                await post({**start, "request_id": "late"}, 409)
            finally:
                release.set()
            await post({**command(paused, "resume", "resume"), "batch_id": batch})
            cat = api_env.service.catalog
            await until(
                lambda: (
                    cat.read_one("SELECT state FROM tag_runs WHERE batch_id=?", (batch,))[0]
                    == "PUBLISHED"
                )
            )
            published = await status(client)
            assert published["published_count"] == 1 and not published["enabled"]
            assert "enable" in published["actions"]
            await post(start)
            assert cat.read_one("SELECT count(*) FROM tag_runs")[0] == 1
            for action, enabled, paused_flag in (
                ("enable", True, False),
                ("pause_incremental", True, True),
                ("resume_incremental", True, False),
                ("disable", False, False),
            ):
                current = await status(client)
                assert action in current["actions"]
                await post(command(current, action, action))
                after = await status(client)
                assert (after["enabled"], after["paused"]) == (enabled, paused_flag)
            await post(command(published, "enable", "obsolete"), 409)
            await until(lambda: api_env.context._tag_worker is None)
            assert not (await status(client))["enabled"]

    api_env.scenario(scenario)


def test_broken_recognition_contract_blocks_packaged_smoke():
    problem = "automatic tag recognition controls"
    assert problem in summarize({"checks": {"tag_recognition_contract": False}})
    assert problem not in summarize({"checks": {"tag_recognition_contract": True}})


def test_disconnect_after_dispatch_still_wakes_worker(monkeypatch):
    async def scenario():
        entered, release, woke = asyncio.Event(), asyncio.Event(), asyncio.Event()

        class Context:
            data_root_lease_held = True

            async def run_foreground_write(self, operation, **kwargs):
                assert operation == "tag_recognition"
                entered.set()
                await release.wait()
                return {"ok": True}

            def start_tag_incremental_after_lock(self):
                woke.set()
                return True

        monkeypatch.setattr(routes, "context_of", lambda request: Context())
        payload = TagRecognitionRequest(
            library_id="library", request_id="dispatch", revision="a" * 64, action="start"
        )
        task = asyncio.create_task(routes.control_tag_recognition(None, payload))
        await asyncio.wait_for(entered.wait(), timeout=3)
        task.cancel()
        await asyncio.sleep(0)
        release.set()
        with pytest.raises(asyncio.CancelledError):
            await task
        assert woke.is_set()

    asyncio.run(scenario())
