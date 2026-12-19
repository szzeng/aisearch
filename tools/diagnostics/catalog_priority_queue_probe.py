"""Paired synthetic foreground-queue observation against an explicit Git baseline.

No catalog or real photos are opened. The 50 ms optional operation is a controlled
fixture duration, not a claim about real SQLite transaction or end-to-end latency.
"""
from __future__ import annotations

import argparse
import json
import statistics
import subprocess
import threading
import time
import types
from pathlib import Path

from photo_search.api import person_writes as current


def load_baseline(revision: str) -> types.ModuleType:
    source = subprocess.run(
        ["git", "show", f"{revision}:src/photo_search/api/person_writes.py"],
        check=True, capture_output=True, text=True, encoding="utf-8",
    ).stdout
    module = types.ModuleType("catalog_priority_baseline")
    exec(compile(source, "<baseline person_writes.py>", "exec"), module.__dict__)
    return module


def trial(module: types.ModuleType) -> dict[str, float | list[str]]:
    active = threading.Event()
    release = threading.Event()
    order: list[str] = []
    timestamps: dict[str, float] = {}

    class Service:
        def close(self) -> None:
            pass

    def dispatch(_service, _operation, parameters):
        name = parameters["name"]
        timestamps[name] = time.perf_counter()
        order.append(name)
        if name == "active":
            active.set()
            if not release.wait(5):
                raise TimeoutError("test did not release active write")
        elif name == "optional":
            threading.Event().wait(0.05)
        return {"name": name}

    old_dispatch = module._dispatch
    module._dispatch = dispatch
    worker = module.PersonWriteWorker(Service)
    try:
        first = worker.submit("favorite", name="active")
        if not active.wait(5):
            raise TimeoutError("worker did not start")
        optional = worker.submit("source_statistics_save", name="optional")
        user = worker.submit("favorite", name="user")
        released = time.perf_counter()
        release.set()
        for future in (first, optional, user):
            future.result(timeout=5)
        return {
            "order": order,
            "user_wait_after_release_ms": round((timestamps["user"] - released) * 1000, 3),
            "optional_wait_after_release_ms": round((timestamps["optional"] - released) * 1000, 3),
        }
    finally:
        release.set()
        if not worker.close(timeout=5):
            raise TimeoutError("worker did not close")
        module._dispatch = old_dispatch


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--baseline", default="45018eb547b8c726bd1f00e8aabe886bd506edc8")
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    baseline = load_baseline(args.baseline)
    samples = {"baseline": [], "current": []}
    # Alternate order to reduce systematic ordering bias, without parallel benchmark load.
    for i in range(6):
        for label, module in (("baseline", baseline), ("current", current)) if i % 2 == 0 else (
            ("current", current), ("baseline", baseline)
        ):
            samples[label].append(trial(module))
    for label, expected in (("baseline", ["active", "optional", "user"]),
                            ("current", ["active", "user", "optional"])):
        if not all(sample["order"] == expected for sample in samples[label]):
            raise AssertionError(f"unexpected execution order: {label}: {samples[label]}")
    result = {
        "baseline_revision": args.baseline,
        "fixture": "one active user write, one 50ms optional statistics write, one queued user write",
        "samples": samples,
        "median_user_wait_ms": {
            key: round(statistics.median(s["user_wait_after_release_ms"] for s in values), 3)
            for key, values in samples.items()
        },
    }
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(result["median_user_wait_ms"], ensure_ascii=False))


if __name__ == "__main__":
    main()
