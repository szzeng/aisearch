"""Measure deliberate worker queue and SQLite write contention in an isolated ASGI app."""

import asyncio
import json
import sqlite3
import sys
import threading
import time
from contextlib import contextmanager
from pathlib import Path

sys.path.insert(0, str(Path("tests").resolve()))
from conftest import ApiEnv

from photo_search.api import person_writes
from photo_search.catalog.db import Catalog

root = Path(sys.argv[1]).resolve()
if not root.is_relative_to(Path(".tmp").resolve()) or root.exists():
    raise SystemExit("Choose a new directory under project .tmp")
env = ApiEnv.build(root)
with env.service.catalog.write() as c:
    for i in range(3):
        c.execute(
            "INSERT INTO persons(name,name_key,revision,created_at,updated_at) VALUES (?,?,1,1,1)",
            (f"Before{i}", f"before{i}"),
        )
local = threading.local()
timings = {}
entered = threading.Event()
release = threading.Event()
worker_started = threading.Event()
now = time.perf_counter_ns
old_submit = person_writes.PersonWriteWorker.submit
old_dispatch = person_writes._dispatch
old_write = Catalog.write


def submit(worker, operation, **parameters):
    state = timings.get(parameters.get("request_id"))
    if state is not None:
        state["submitted"] = now()
    return old_submit(worker, operation, **parameters)


def dispatch(service, operation, parameters):
    request = parameters.get("request_id")
    if request == "hold-worker":
        entered.set()
        if not release.wait(5):
            raise RuntimeError("worker hold timed out")
    state = timings.get(request)
    if state is None:
        return old_dispatch(service, operation, parameters)
    local.state = state
    state["worker_start"] = now()
    worker_started.set()

    def trace(sql):
        if sql == "BEGIN IMMEDIATE":
            state["begin"] = now()

    service.catalog.connection.set_trace_callback(trace)
    try:
        return old_dispatch(service, operation, parameters)
    finally:
        service.catalog.connection.set_trace_callback(None)
        local.state = None


@contextmanager
def write(catalog):
    state = getattr(local, "state", None)
    with old_write(catalog) as c:
        if state is not None:
            state["acquired"] = now()
        yield c
    if state is not None:
        state["committed"] = now()


person_writes.PersonWriteWorker.submit = submit
person_writes._dispatch = dispatch
Catalog.write = write


async def scenario(client):
    csrf = await env.authenticate(client)
    headers = env.post_headers(csrf)

    async def rename(person, request):
        t = now()
        result = await client.put(
            f"/api/v1/persons/{person}/label",
            headers=headers,
            json={"request_id": request, "expected_revision": 1, "name": f"After{person}"},
        )
        assert result.status_code == 200, result.text
        if request in timings:
            timings[request]["api"] = now() - t

    hold = asyncio.create_task(rename(1, "hold-worker"))
    assert await asyncio.to_thread(entered.wait, 3)
    timings["queue-wait"] = {}
    queued = asyncio.create_task(rename(2, "queue-wait"))
    while "submitted" not in timings["queue-wait"]:
        await asyncio.sleep(0.001)
    await asyncio.sleep(0.25)
    release.set()
    await asyncio.gather(hold, queued)
    worker_started.clear()
    lock = sqlite3.connect(env.service.catalog.db_path, isolation_level=None)
    try:
        lock.execute("BEGIN IMMEDIATE")
        timings["sqlite-wait"] = {}
        blocked = asyncio.create_task(rename(3, "sqlite-wait"))
        assert await asyncio.to_thread(worker_started.wait, 3)
        await asyncio.sleep(0.25)
        lock.execute("ROLLBACK")
        await blocked
    finally:
        lock.close()


try:
    env.scenario(scenario)
    output = {}
    for name, s in timings.items():
        output[name] = {
            "api_ms": (s["api"]) / 1e6,
            "queue_ms": (s["worker_start"] - s["submitted"]) / 1e6,
            "sqlite_wait_ms": (s["acquired"] - s["begin"]) / 1e6,
            "transaction_ms": (s["committed"] - s["acquired"]) / 1e6,
        }
    assert output["queue-wait"]["queue_ms"] > 150
    assert output["sqlite-wait"]["sqlite_wait_ms"] > 150
    print(json.dumps(output, indent=2))
finally:
    release.set()
    env.close()
    person_writes.PersonWriteWorker.submit = old_submit
    person_writes._dispatch = old_dispatch
    Catalog.write = old_write
