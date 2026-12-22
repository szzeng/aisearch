"""Bind a browser document and its API/media requests to one activation."""

from __future__ import annotations

import json
import re
from urllib.parse import parse_qs, urlencode, urlsplit, urlunsplit

from starlette.datastructures import Headers, MutableHeaders
from starlette.responses import PlainTextResponse, RedirectResponse

_DOCUMENTS = frozenset({"/", "/search", "/persons", "/places", "/map"})
_PARAMETER = "mws_generation"


def _guard_script(generation: str, workspace_id: str, legacy_storage: bool = False) -> bytes:
    """Keep navigation state and browser storage bound to the active library."""
    generation_js = json.dumps(generation)
    prefix_js = json.dumps("mws:" + workspace_id + ":")
    return ("<script>(function(){'use strict';const epoch=" + generation_js + ",prefix=" + prefix_js + ";"
        "for(const method of ['pushState','replaceState']){const original=history[method];"
        "history[method]=function(state,title,url){if(url!=null){const u=new URL(url,location.href);"
        "if(u.origin===location.origin){u.searchParams.set('mws_generation',epoch);url=u.href;}}"
        "return original.call(this,state,title,url);};}"
        "const p=Storage.prototype,g=p.getItem,s=p.setItem,r=p.removeItem,k=p.key;"
        + ("try{for(const store of [localStorage,sessionStorage]){try{"
           "if(g.call(store,prefix+'__legacy_migrated__')!==null)continue;const keys=[];"
           "for(let i=0;i<store.length;i++){const x=k.call(store,i);"
           "if(x&&(x.startsWith('aisearch.')||"
           "x==='photo-timeline.preferences.v1'||x==='memories.mode.v1'))keys.push(x);}"
           "for(const x of keys)if(g.call(store,prefix+x)===null)s.call(store,prefix+x,g.call(store,x));"
           "s.call(store,prefix+'__legacy_migrated__','1');"
           "}catch(_){}}}catch(_){}" if legacy_storage else "") +
        "p.getItem=function(key){return g.call(this,key==='photosearch-appearance'?key:prefix+key);};"
        "p.setItem=function(key,value){return s.call(this,key==='photosearch-appearance'?key:prefix+key,value);};"
        "p.removeItem=function(key){return r.call(this,key==='photosearch-appearance'?key:prefix+key);};"
        "p.key=function(index){let n=0;for(let i=0;i<this.length;i++){const x=k.call(this,i);"
        "if(x&&x.startsWith(prefix)){if(n++===index)return x.slice(prefix.length);}}return null;};"
        "})();</script>").encode("utf-8")


class WorkspaceIsolationMiddleware:
    """Fail closed when a stale browser page sends an API or media request."""

    def __init__(self, app, *, generation: str, workspace_id: str, legacy_storage: bool = False):
        self.app = app
        self.generation = generation
        self.workspace_id = workspace_id
        self.legacy_storage = legacy_storage

    async def __call__(self, scope, receive, send):
        if scope.get("type") != "http":
            return await self.app(scope, receive, send)
        path = scope.get("path", "")
        headers = Headers(scope=scope)
        request_query = parse_qs(scope.get("query_string", b"").decode("latin1"))
        referer = urlsplit(headers.get("referer", ""))
        ref_query = parse_qs(referer.query)
        host = headers.get("host", "").lower()
        ref_valid = (referer.scheme in {"http", "https"} and referer.netloc.lower() == host
                     and ref_query.get(_PARAMETER) == [self.generation])
        header_valid = headers.get("x-workspace-generation") == self.generation
        if path in _DOCUMENTS:
            if request_query.get(_PARAMETER) != [self.generation]:
                if not (ref_valid or header_valid):
                    return await PlainTextResponse("图库页面已失效，请重新打开应用。", status_code=403)(scope, receive, send)
                pairs = [(key, value) for key, values in request_query.items() for value in values
                         if key != _PARAMETER]
                pairs.append((_PARAMETER, self.generation))
                target = urlunsplit(("", "", path, urlencode(pairs), ""))
                return await RedirectResponse(target, status_code=307)(scope, receive, send)
        elif path.startswith("/api/v1/") and path not in {"/api/v1/session", "/api/v1/health"}:
            original_navigation = (scope.get("method") in {"GET", "HEAD"}
                                   and re.fullmatch(r"/api/v1/assets/\d+/original", path)
                                   and request_query.get(_PARAMETER) == [self.generation])
            if not (ref_valid or header_valid or original_navigation):
                return await PlainTextResponse("图库页面已失效，请重新打开应用。", status_code=403)(scope, receive, send)

        if path not in _DOCUMENTS:
            return await self.app(scope, receive, send)
        response_start = None
        chunks = []

        async def scoped_send(message):
            nonlocal response_start
            if message["type"] == "http.response.start":
                response_start = message
            elif message["type"] == "http.response.body":
                chunks.append(message.get("body", b""))
                if message.get("more_body", False):
                    return
                body = b"".join(chunks)
                mutable = MutableHeaders(scope=response_start)
                if response_start["status"] == 200 and b"<head>" in body:
                    body = body.replace(b"<head>", b"<head>" + _guard_script(self.generation, self.workspace_id, self.legacy_storage), 1)
                mutable["Content-Length"] = str(len(body))
                mutable["Referrer-Policy"] = "same-origin"
                mutable["Cache-Control"] = "no-store"
                await send(response_start)
                await send({"type": "http.response.body", "body": body})
            else:
                await send(message)

        return await self.app(scope, receive, scoped_send)
