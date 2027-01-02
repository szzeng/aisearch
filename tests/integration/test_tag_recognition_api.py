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
from tools.diagnostics.packaged_api_smoke import _initial_tag_selection, summarize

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
        assert not state["enabled"] and state["run"] is None
        assert not state["trial_enabled"] and state["actions"] == ["enable_trial"]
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


def test_select_topics_without_an_index_or_worker(api_env, monkeypatch):
    monkeypatch.delenv("PHOTO_SEARCH_TAGS_TRIAL", raising=False)

    async def scenario(client):
        async with api_env.app.router.lifespan_context(api_env.app):
            headers = api_env.post_headers(await api_env.authenticate(client))
            initial = await status(client)
            assert _initial_tag_selection(initial)
            assert "selected_keys" in (await client.get("/web/tag-albums.js")).text
            assert not initial["indexed"] and initial["actions"] == ["enable_trial"]
            base = command(initial, "select", "save-selection")
            save = {**base, "selected_keys": ["T161", "T036"]}
            assert (await client.post(PATH, json=save)).status_code == 403

            async def post(payload, expected):
                response = await client.post(PATH, headers=headers, json=payload)
                assert response.status_code == expected, response.text

            await post({**save, "library_id": "wrong"}, 409)
            await post(base, 422)
            for invalid in (
                {"batch_id": None},
                {"action": "enable"},
                {"action": "start", "selected_keys": None},
                {"threshold": 0},
                {"selected_keys": None},
                {"selected_keys": "T161"},
                {"selected_keys": ["T161", "T161"]},
                {"selected_keys": ["T161", 1]},
                {"selected_keys": ["T161", "T032"]},  # deferred
                {"selected_keys": ["T999"]},
                {"selected_keys": [f"T{i:03d}" for i in range(129)]},
            ):
                await post({**save, **invalid}, 422)
            assert await status(client) == initial
            with monkeypatch.context() as patch:
                patch.setattr(
                    type(api_env.context),
                    "start_tag_incremental_after_lock",
                    lambda self: pytest.fail("selection tried to start worker"),
                )
                await post(save, 200)
                await post(save, 200)
                await post({**save, "selected_keys": []}, 409)
                await post({**save, "request_id": "stale"}, 409)
                current = await status(client)
                items = current["selection"]["items"]
                assert {item["key"] for item in items if item["selected"]} == {"T161", "T036"}
                assert not _initial_tag_selection(current)
                await post({**command(current, "select", "clear"), "selected_keys": []}, 200)
                await post(save, 200)  # old replay cannot overwrite the later save
            after = await status(client)
            assert not any(item["selected"] for item in after["selection"]["items"])
            assert (
                after["run"] is None
                and not after["enabled"]
                and after["actions"] == ["enable_trial"]
            )
            assert api_env.context._tag_worker is None
            with api_env.service.catalog.write() as db:
                db.execute("UPDATE metadata SET value='bad' WHERE key='tag_trial_selected_keys'")
            broken = await client.get(PATH)
            assert broken.status_code == 409
            assert broken.json()["code"] == "TAG_RECOGNITION_CONFLICT"

    api_env.scenario(scenario)


@pytest.mark.parametrize("manual_512", [False, True])
def test_one_trial_topic_through_http_and_worker(api_env, monkeypatch, manual_512):
    from photo_search.tags.trial_rules import MANUAL_512_BINDINGS
    from tests.integration.test_tag_personal_trial import SPACE as trial_1024

    trial_space = (
        type(trial_1024)("gen", *sorted(MANUAL_512_BINDINGS)[0]) if manual_512 else trial_1024
    )

    seed(api_env.data_root, space=trial_space)
    monkeypatch.delenv("PHOTO_SEARCH_TAGS_TRIAL", raising=False)
    original = TagRunner.__init__
    encoded = []

    class RecordingEncoder:
        def __init__(self, _root, space):
            assert space == trial_space

        def encode(self, prompts):
            encoded.extend(prompts)
            return {prompt: [1.0] + [0.0] * (trial_space.dimension - 1) for prompt in prompts}

    def fake_init(self, *args, **kwargs):
        original(self, *args, **{**kwargs, "encoder_factory": RecordingEncoder})

    monkeypatch.setattr(TagRunner, "__init__", fake_init)

    async def scenario(client):
        async with api_env.app.router.lifespan_context(api_env.app):
            headers = api_env.post_headers(await api_env.authenticate(client))

            async def submit(action, request_id, *, expected=200, **kwargs):
                payload = {**command(await status(client), action, request_id), **kwargs}
                response = await client.post(PATH, headers=headers, json=payload)
                assert response.status_code == expected, response.text

            await submit("select", "one", selected_keys=["T161"])
            assert (await status(client))["actions"] == ["enable_trial"]
            await submit("enable_trial", "try")
            chosen = await status(client)
            assert chosen["trial_enabled"] and chosen["approved_count"] == 1
            assert chosen["manual_trial_512"] is manual_512
            assert "start" in chosen["actions"] and not chosen["enabled"] and chosen["run"] is None
            assert not encoded and api_env.context._tag_worker is None
            await submit("start", "go")
            cat = api_env.service.catalog
            await until(lambda: cat.read_one("SELECT state FROM tag_runs")[0] == "PUBLISHED")
            assert len(encoded) == 1 and encoded[0].endswith("美女")
            ready = await status(client)
            assert not ready["enabled"] and ("enable" in ready["actions"]) is not manual_512
            assert [i["key"] for i in ready["selection"]["items"] if i["published"]] == ["T161"]
            await submit("enable", "daily", expected=409 if manual_512 else 200)
            assert (await status(client))["enabled"] is not manual_512
            await submit("disable_trial", "stop-trial")
            disabled = await status(client)
            assert not disabled["trial_enabled"] and not disabled["enabled"]
            assert disabled["actions"] == ["enable_trial"] and disabled["published_count"] == 1
            await until(lambda: api_env.context._tag_worker is None)
            await submit("enable_trial", "try-again")
            assert not (await status(client))["enabled"] and api_env.context._tag_worker is None
            await submit("select", "none", selected_keys=[])
            empty = await status(client)
            assert not empty["enabled"] and empty["actions"] == ["disable_trial"]
            assert not empty["published_count"]
            assert cat.read_one("SELECT COUNT(*) FROM tag_runs")[0] == 1
            await until(lambda: api_env.context._tag_worker is None)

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
                lambda s, db: (Rule("T099", ("music",), 0.75),) if s == SPACE else (),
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
                assert not paused["selection"]["editable"]
                await post({**command(paused, "select", "locked"), "selected_keys": []}, 409)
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
