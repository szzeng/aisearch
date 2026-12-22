import shutil
import subprocess

import pytest
from fastapi import FastAPI
from fastapi.responses import HTMLResponse
from fastapi.testclient import TestClient

from photo_search.api.workspace_isolation import WorkspaceIsolationMiddleware, _guard_script


def _application():
    app = FastAPI()

    @app.get("/", response_class=HTMLResponse)
    @app.get("/search", response_class=HTMLResponse)
    def page():
        return "<html><head></head><body>page</body></html>"

    @app.get("/api/v1/assets/1/thumbnail")
    def thumbnail():
        return {"library": "B"}

    @app.post("/api/v1/favorites/1")
    def favorite():
        return {"library": "B"}

    @app.get("/api/v1/assets/1/original")
    def original():
        return {"library": "B"}

    app.add_middleware(WorkspaceIsolationMiddleware, generation="epoch-B", workspace_id="library-B")
    return app


def test_old_page_cannot_read_or_write_new_library():
    with TestClient(_application(), base_url="http://127.0.0.1:8000") as client:
        old = {"Referer": "http://127.0.0.1:8000/?mws_generation=epoch-A"}
        current = {"Referer": "http://127.0.0.1:8000/?mws_generation=epoch-B"}
        assert client.get("/api/v1/assets/1/thumbnail", headers=old).status_code == 403
        assert client.post("/api/v1/favorites/1", headers=old).status_code == 403
        assert client.get("/api/v1/assets/1/thumbnail", headers=current).status_code == 200
        assert client.post("/api/v1/favorites/1", headers=current).status_code == 200
        assert client.get("/api/v1/assets/1/thumbnail").status_code == 403
        assert client.get("/api/v1/assets/1/original?mws_generation=epoch-A").status_code == 403
        assert client.get("/api/v1/assets/1/original?mws_generation=epoch-B").status_code == 200
        assert client.get("/api/v1/assets/1/thumbnail?mws_generation=epoch-B").status_code == 403


def test_navigation_carries_generation_and_injects_scoped_storage():
    with TestClient(_application(), base_url="http://127.0.0.1:8000") as client:
        ref = {"Referer": "http://127.0.0.1:8000/?mws_generation=epoch-B"}
        response = client.get("/search?query=test", headers=ref, follow_redirects=False)
        assert response.status_code == 307
        assert "mws_generation=epoch-B" in response.headers["location"]
        page = client.get(response.headers["location"])
        assert page.status_code == 200
        assert "mws:library-B:" in page.text
        assert page.headers["referrer-policy"] == "same-origin"
        assert page.headers["cache-control"] == "no-store"
        assert client.get("/search?mws_generation=epoch-A").status_code == 403


def test_browser_shim_scopes_storage_and_retains_epoch_in_history():
    node = shutil.which("node")
    if node is None:
        pytest.skip("Node is required for the browser shim contract")
    injected = _guard_script("epoch-B", "library-B").decode()[len("<script>"):-len("</script>")]
    script = r'''
const vm=require('vm'),assert=require('assert/strict');
class Storage{constructor(){this.m=new Map()}get length(){return this.m.size}getItem(k){return this.m.get(k)??null}
setItem(k,v){this.m.set(k,String(v))}removeItem(k){this.m.delete(k)}key(i){return [...this.m.keys()][i]??null}}
let url='';const h={pushState(a,b,c){url=c},replaceState(a,b,c){url=c}};
const context={Storage,history:h,location:{href:'http://127.0.0.1:8000/?mws_generation=epoch-B',origin:'http://127.0.0.1:8000'},URL};
vm.createContext(context);vm.runInContext(INJECTED,context);
const s=new Storage();s.setItem('asset','9');assert.equal(s.getItem('asset'),'9');
assert.equal(s.m.get('mws:library-B:asset'),'9');assert.equal(s.key(0),'asset');
s.setItem('photosearch-appearance','dark');assert.equal(s.m.get('photosearch-appearance'),'dark');
assert.equal(s.getItem('photosearch-appearance'),'dark');
h.replaceState({},'','/search?q=x');assert.equal(new URL(url).searchParams.get('mws_generation'),'epoch-B');
'''.replace("INJECTED", repr(injected))
    completed = subprocess.run([node, "-e", script], capture_output=True, text=True, timeout=10)
    assert completed.returncode == 0, completed.stderr


def test_legacy_browser_history_is_copied_only_to_original_library():
    node = shutil.which("node")
    if node is None:
        pytest.skip("Node is required for the browser shim contract")
    injected = _guard_script("epoch-A", "library-A", True).decode()[len("<script>"):-len("</script>")]
    script = r'''
const vm=require('vm'),assert=require('assert/strict');
class Storage{constructor(){this.m=new Map()}get length(){return this.m.size}getItem(k){return this.m.get(k)??null}
setItem(k,v){this.m.set(k,String(v))}removeItem(k){this.m.delete(k)}key(i){return [...this.m.keys()][i]??null}}
const localStorage=new Storage(),sessionStorage=new Storage();localStorage.setItem('aisearch.search-history.v1.text','["old"]');
const original={getItem:Storage.prototype.getItem,setItem:Storage.prototype.setItem,
removeItem:Storage.prototype.removeItem,key:Storage.prototype.key};
const ctx={Storage,localStorage,sessionStorage,history:{pushState(){},replaceState(){}},
location:{href:'http://127.0.0.1:8000/',origin:'http://127.0.0.1:8000'},URL};
vm.createContext(ctx);vm.runInContext(INJECTED,ctx);
assert.equal(localStorage.getItem('aisearch.search-history.v1.text'),'["old"]');
assert.equal(localStorage.m.get('aisearch.search-history.v1.text'),'["old"]');
assert.equal(localStorage.m.get('mws:library-A:aisearch.search-history.v1.text'),'["old"]');
localStorage.removeItem('aisearch.search-history.v1.text');Object.assign(Storage.prototype,original);
vm.runInContext(INJECTED,ctx);assert.equal(localStorage.getItem('aisearch.search-history.v1.text'),null);
'''.replace("INJECTED", repr(injected))
    completed = subprocess.run([node, "-e", script], capture_output=True, text=True, timeout=10)
    assert completed.returncode == 0, completed.stderr
