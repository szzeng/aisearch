"""Synthetic real-process coverage for chooser -> isolated business API."""

import os
import re
import socket
import subprocess
import sys
import threading
import time
from pathlib import Path

import httpx

from photo_search.catalog.db import Catalog


def _port():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def test_real_launcher_selects_existing_library_without_rebuilding(tmp_path):
    root = tmp_path / "old"
    with Catalog.open(data_root=root) as catalog:
        with catalog.write() as connection:
            connection.execute("INSERT INTO metadata(key,value) VALUES('mws_probe','preserved')")
        database = catalog.db_path
    before = database.stat()
    port = _port()
    token = "workspace-test-token"
    env = os.environ.copy()
    env["PHOTO_SEARCH_SESSION_TOKEN"] = token
    env["MWS_TEST_INSTALL"] = str(tmp_path / "install")
    script = (
        "import os,runpy\nfrom pathlib import Path\nfrom unittest.mock import patch\n"
        "with patch('photo_search.api.session.restrict_credential_file', return_value='test'), "
        "patch('photo_search.workspaces._application_root', return_value=Path(os.environ['MWS_TEST_INSTALL'])):\n"
        " runpy.run_module('photo_search', run_name='__main__')\n"
    )
    process = subprocess.Popen(
        [sys.executable, "-c", script, "--port", str(port), "--data-root", str(root)],
        cwd=Path(__file__).resolve().parents[2], env=env, stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT, text=True, encoding="utf-8", errors="replace",
    )
    output = []
    reader = threading.Thread(target=lambda: output.extend(process.stdout), daemon=True)
    reader.start()
    base = f"http://127.0.0.1:{port}"
    try:
        with httpx.Client(base_url=base, timeout=20) as client:
            deadline = time.monotonic() + 45
            while True:
                try:
                    response = client.get("/api/v1/health")
                    break
                except httpx.HTTPError:
                    if time.monotonic() >= deadline or process.poll() is not None:
                        raise AssertionError("launcher did not start: " + "".join(output))
                    time.sleep(0.1)
            assert response.status_code == 200
            assert database.stat().st_mtime_ns == before.st_mtime_ns
            assert client.get("/api/v1/stats").status_code == 401
            assert client.get("/api/v1/session", params={"token": token}).status_code == 200
            rows = client.get("/api/v1/workspaces").json()["workspaces"]
            assert len(rows) == 1 and Path(rows[0]["data_root"]) == root
            headers = {"Origin": base, "X-CSRF-Token": client.cookies["ps_csrf"]}
            selected = client.post(f"/api/v1/workspaces/{rows[0]['id']}/activate", headers=headers)
            assert selected.status_code == 200, selected.text + "\n" + "".join(output)
            generation = selected.json()["generation"]
            assert re.fullmatch(r"[A-Za-z0-9_-]+", generation)
            assert client.get("/api/v1/stats", headers={"Referer": base + "/?mws_generation=old"}).status_code == 403
            current = {"Referer": base + "/?mws_generation=" + generation}
            assert client.get("/api/v1/stats", headers=current).status_code == 200
            assert client.get("/", params={"mws_generation": generation}).status_code == 200
            second_process = subprocess.run(
                [sys.executable, "-c", script, "--port", str(_port()), "--data-root", str(root)],
                cwd=Path(__file__).resolve().parents[2], env=env, capture_output=True,
                text=True, encoding="utf-8", errors="replace", timeout=30,
            )
            assert second_process.returncode == 2
            assert "another application instance" in second_process.stderr
            with Catalog.open(data_root=root, create=False) as catalog:
                assert catalog.read_one("SELECT value FROM metadata WHERE key='mws_probe'")[0] == "preserved"
    finally:
        process.terminate()
        try:
            process.wait(timeout=30)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait(timeout=10)
        reader.join(timeout=5)


def test_restart_selects_separate_catalog_and_rejects_old_page(tmp_path, monkeypatch):
    from photo_search import workspaces

    global_root, first, second = tmp_path / "global", tmp_path / "first", tmp_path / "second"
    monkeypatch.setattr(workspaces, "_application_root", lambda: tmp_path / "install")
    for root, name in ((first, "first-only"), (second, "second-only")):
        with Catalog.open(data_root=root) as catalog:
            with catalog.write() as connection:
                connection.execute("INSERT INTO source_roots(display_name,root_path,status) VALUES(?,?,?)",
                                   (name, str(tmp_path / name), "OFFLINE"))
    registry = workspaces.WorkspaceRegistry(global_root)
    first_record = registry.register_existing(first, "A")
    second_record = registry.register_existing(second, "B")
    token, port = "workspace-test-token", _port()
    env = os.environ.copy()
    env["PHOTO_SEARCH_SESSION_TOKEN"] = token
    env["MWS_TEST_INSTALL"] = str(tmp_path / "install")
    script = (
        "import os,runpy\nfrom pathlib import Path\nfrom unittest.mock import patch\n"
        "with patch('photo_search.api.session.restrict_credential_file', return_value='test'), "
        "patch('photo_search.workspaces._application_root', return_value=Path(os.environ['MWS_TEST_INSTALL'])):\n"
        " runpy.run_module('photo_search', run_name='__main__')\n"
    )
    base = f"http://127.0.0.1:{port}"
    old_generation = None
    for record, expected in ((first_record, "first-only"), (second_record, "second-only")):
        process = subprocess.Popen(
            [sys.executable, "-c", script, "--port", str(port), "--data-root", str(global_root)],
            cwd=Path(__file__).resolve().parents[2], env=env, stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE, text=True, encoding="utf-8", errors="replace",
        )
        try:
            with httpx.Client(base_url=base, timeout=20) as client:
                deadline = time.monotonic() + 45
                while True:
                    try:
                        response = client.get("/api/v1/health")
                        break
                    except httpx.HTTPError:
                        if time.monotonic() >= deadline or process.poll() is not None:
                            raise AssertionError("launcher did not start")
                        time.sleep(0.1)
                assert response.status_code == 200
                assert client.get("/api/v1/session", params={"token": token}).status_code == 200
                headers = {"Origin": base, "X-CSRF-Token": client.cookies["ps_csrf"]}
                response = client.post(f"/api/v1/workspaces/{record.workspace_id}/activate", headers=headers)
                assert response.status_code == 200, response.text
                generation = response.json()["generation"]
                current = {"Referer": base + "/?mws_generation=" + generation}
                sources = client.get("/api/v1/sources", headers=current)
                assert sources.status_code == 200
                assert [item["display_name"] for item in sources.json()["sources"]] == [expected]
                if old_generation is not None:
                    stale = {"Referer": base + "/?mws_generation=" + old_generation}
                    assert client.get("/api/v1/sources", headers=stale).status_code == 403
                old_generation = generation
        finally:
            process.terminate()
            try:
                process.wait(timeout=30)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=10)


def test_failed_offline_transition_keeps_existing_library_available(tmp_path):
    root = tmp_path / "old"
    with Catalog.open(data_root=root) as catalog:
        with catalog.write() as connection:
            connection.execute("INSERT INTO metadata(key,value) VALUES('mws_probe','preserved')")
    (root / "runtime").mkdir(exist_ok=True)
    (root / "runtime" / "embedding-offline-transition.json").write_text("{}", encoding="utf-8")
    port, token = _port(), "workspace-test-token"
    env = os.environ.copy()
    env["PHOTO_SEARCH_SESSION_TOKEN"] = token
    env["MWS_TEST_INSTALL"] = str(tmp_path / "install")
    script = (
        "import os,runpy\nfrom pathlib import Path\nfrom unittest.mock import patch\n"
        "with patch('photo_search.api.session.restrict_credential_file', return_value='test'), "
        "patch('photo_search.workspaces._application_root', return_value=Path(os.environ['MWS_TEST_INSTALL'])), "
        "patch('photo_search.models.embedding.offline_transition.execute_pending_transition', side_effect=RuntimeError('synthetic')):\n"
        " runpy.run_module('photo_search', run_name='__main__')\n"
    )
    process = subprocess.Popen(
        [sys.executable, "-c", script, "--port", str(port), "--data-root", str(root)],
        cwd=Path(__file__).resolve().parents[2], env=env, stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    base = f"http://127.0.0.1:{port}"
    try:
        with httpx.Client(base_url=base, timeout=20) as client:
            deadline = time.monotonic() + 45
            while True:
                try:
                    assert client.get("/api/v1/health").status_code == 200
                    break
                except httpx.HTTPError:
                    if time.monotonic() >= deadline or process.poll() is not None:
                        raise AssertionError("launcher did not start")
                    time.sleep(0.1)
            client.get("/api/v1/session", params={"token": token})
            workspace_id = client.get("/api/v1/workspaces").json()["workspaces"][0]["id"]
            selected = client.post(
                f"/api/v1/workspaces/{workspace_id}/activate",
                headers={"Origin": base, "X-CSRF-Token": client.cookies["ps_csrf"]},
            )
            assert selected.status_code == 200, selected.text
            generation = selected.json()["generation"]
            assert client.get("/api/v1/stats", headers={"Referer": base + "/?mws_generation=" + generation}).status_code == 200
    finally:
        process.terminate()
        try:
            process.wait(timeout=30)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait(timeout=10)
