"""Authenticated startup-only API for selecting one workspace."""

from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

from fastapi import Body, FastAPI, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse, Response

from photo_search.api.handlers import install_exception_handlers
from photo_search.api.security import SecurityMiddleware
from photo_search.api.session import (
    COOKIE_PATH,
    COOKIE_SAMESITE,
    CSRF_COOKIE,
    SESSION_COOKIE,
    SessionManager,
    safe_redirect_target,
)
from photo_search.api.settings import ApiSettings
from photo_search.workspaces import WorkspaceRegistry


class WorkspaceDispatcher:
    """Serve the chooser until its selected business app is fully ready."""

    def __init__(self, startup: FastAPI):
        self.startup = startup

    async def __call__(self, scope, receive, send):
        business = self.startup.state.business
        target = business if scope.get("type") == "http" and business is not None else self.startup
        await target(scope, receive, send)


def create_workspace_startup(settings: ApiSettings, registry: WorkspaceRegistry, *, on_activate=None) -> FastAPI:
    """Serve registry management without opening any business catalog at startup."""
    @asynccontextmanager
    async def lifespan(app: FastAPI):
        try:
            yield
        finally:
            try:
                if app.state.pending_activations:
                    await asyncio.shield(asyncio.gather(
                        *app.state.pending_activations, return_exceptions=True
                    ))
            finally:
                if app.state.business_lifespan is not None:
                    await app.state.business_lifespan.__aexit__(None, None, None)
                elif app.state.activation is not None:
                    app.state.activation.close()

    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None, lifespan=lifespan)
    sessions = SessionManager(settings.session_token or "", token_source="settings")
    app.add_middleware(SecurityMiddleware, settings=settings, sessions=sessions)
    install_exception_handlers(app)
    app.state.sessions = sessions
    app.state.activation = None
    app.state.business = None
    app.state.business_lifespan = None
    app.state.selection_lock = asyncio.Lock()
    app.state.pending_activations = set()

    def worker_finished(task: asyncio.Task) -> None:
        app.state.pending_activations.discard(task)
        if not task.cancelled():
            task.exception()

    @app.get("/api/v1/health")
    async def health() -> dict[str, str]:
        return {"status": "ok", "service": "photo-search"}

    @app.get("/api/v1/session")
    async def exchange(token: str = "", next: str | None = None) -> Any:
        target = safe_redirect_target(next)
        session = sessions.exchange(token)
        if session is None:
            return JSONResponse({"error": "SESSION_INVALID"}, status_code=401)
        response = (RedirectResponse(target, status_code=303) if target else
                    JSONResponse({"status": "ok", "csrf_token": session.csrf_token,
                                  "session_expires": "process"}))
        response.set_cookie(SESSION_COOKIE, session.session_id, httponly=True,
                            samesite=COOKIE_SAMESITE, path=COOKIE_PATH)
        response.set_cookie(CSRF_COOKIE, session.csrf_token, httponly=False,
                            samesite=COOKIE_SAMESITE, path=COOKIE_PATH)
        response.headers["Cache-Control"] = "no-store"
        return response

    @app.get("/", response_class=HTMLResponse)
    async def index() -> HTMLResponse:
        from importlib.resources import files

        page = files("photo_search.web").joinpath("workspaces.html").read_text(encoding="utf-8")
        return HTMLResponse(page, headers={"Cache-Control": "no-store"})

    @app.get("/web/{asset_path:path}")
    async def startup_asset(asset_path: str) -> Response:
        """Reuse the album's local theme assets before a workspace is selected."""
        if asset_path not in {"styles.css", "theme.js"}:
            return Response(status_code=404)
        from photo_search.api.web import media_type_for_name, read_static

        payload = read_static(asset_path)
        if payload is None:
            return Response(status_code=404)
        return Response(payload, media_type=media_type_for_name(asset_path),
                        headers={"Cache-Control": "no-cache"})

    @app.get("/api/v1/workspaces")
    async def list_workspaces() -> dict[str, Any]:
        records = registry.read()
        return {"workspaces": [
            {"id": row.workspace_id, "name": row.display_name, "data_root": row.data_root,
             "database_path": str(row.catalog_path), "last_opened_at": row.last_opened_at}
            for row in records
        ]}

    @app.post("/api/v1/workspaces")
    async def create_workspace(payload: dict[str, Any] = Body(...)) -> Any:
        async with app.state.selection_lock:
            if app.state.activation is not None:
                return JSONResponse({"error": "ALREADY_SELECTED"}, status_code=409)
            try:
                task = asyncio.create_task(asyncio.to_thread(
                    registry.create, Path(str(payload.get("data_root", ""))), str(payload.get("name", ""))
                ))
                app.state.pending_activations.add(task)
                task.add_done_callback(worker_finished)
                record = await asyncio.shield(task)
            except (OSError, ValueError, RuntimeError) as error:
                return JSONResponse({"error": str(error)}, status_code=400)
            return {"id": record.workspace_id}

    @app.post("/api/v1/workspaces/{workspace_id}/activate")
    async def activate_workspace(workspace_id: str, request: Request) -> Any:
        del request
        async with app.state.selection_lock:
            if app.state.activation is not None:
                return JSONResponse({"error": "ALREADY_SELECTED"}, status_code=409)
            try:
                task = asyncio.create_task(asyncio.to_thread(registry.activate, workspace_id))
                app.state.pending_activations.add(task)
                task.add_done_callback(worker_finished)
                try:
                    activation = await asyncio.shield(task)
                except asyncio.CancelledError:
                    def close_abandoned(done):
                        try:
                            abandoned = done.result()
                        except BaseException:
                            return
                        abandoned.close()

                    task.add_done_callback(close_abandoned)
                    raise
            except (OSError, ValueError, RuntimeError) as error:
                return JSONResponse({"error": str(error)}, status_code=400)
            app.state.activation = activation
            if on_activate is None:
                return {"status": "selected", "id": activation.record.workspace_id}
            try:
                task = asyncio.create_task(on_activate(activation, sessions))
                app.state.pending_activations.add(task)
                task.add_done_callback(worker_finished)
                try:
                    business, lifespan, generation = await asyncio.shield(task)
                except asyncio.CancelledError:
                    app.state.activation = None

                    async def close_abandoned_business():
                        try:
                            _, abandoned_lifespan, _ = await asyncio.shield(task)
                        except BaseException:
                            if not activation._deferred_release:
                                activation.close()
                        else:
                            await abandoned_lifespan.__aexit__(None, None, None)

                    cleanup = asyncio.create_task(close_abandoned_business())
                    app.state.pending_activations.add(cleanup)
                    cleanup.add_done_callback(worker_finished)
                    raise
            except asyncio.CancelledError:
                raise
            except BaseException:
                app.state.activation = None
                if not activation._deferred_release:
                    activation.close()
                raise
            app.state.business_lifespan = lifespan
            app.state.business = business
            return {"status": "selected", "id": activation.record.workspace_id,
                    "generation": generation}

    @app.post("/api/v1/workspaces/register")
    async def register_workspace(payload: dict[str, Any] = Body(...)) -> Any:
        async with app.state.selection_lock:
            if app.state.activation is not None:
                return JSONResponse({"error": "ALREADY_SELECTED"}, status_code=409)
            try:
                task = asyncio.create_task(asyncio.to_thread(
                    registry.register_existing, Path(str(payload.get("data_root", ""))),
                    str(payload.get("name", "")),
                ))
                app.state.pending_activations.add(task)
                task.add_done_callback(worker_finished)
                record = await asyncio.shield(task)
            except (OSError, ValueError, RuntimeError) as error:
                return JSONResponse({"error": str(error)}, status_code=400)
            return {"id": record.workspace_id}

    @app.patch("/api/v1/workspaces/{workspace_id}")
    async def rename_workspace(workspace_id: str, payload: dict[str, Any] = Body(...)) -> Any:
        async with app.state.selection_lock:
            if app.state.activation is not None:
                return JSONResponse({"error": "ALREADY_SELECTED"}, status_code=409)
            name = payload.get("name")
            if not isinstance(name, str):
                return JSONResponse({"error": "图库名称必须是文字"}, status_code=400)
            try:
                task = asyncio.create_task(asyncio.to_thread(
                    registry.rename, workspace_id, name
                ))
                app.state.pending_activations.add(task)
                task.add_done_callback(worker_finished)
                record = await asyncio.shield(task)
            except (OSError, ValueError, RuntimeError) as error:
                return JSONResponse({"error": str(error)}, status_code=400)
            return {"id": record.workspace_id, "name": record.display_name}

    @app.delete("/api/v1/workspaces/{workspace_id}")
    async def unregister_workspace(workspace_id: str) -> Any:
        async with app.state.selection_lock:
            if app.state.activation is not None:
                return JSONResponse({"error": "ALREADY_SELECTED"}, status_code=409)
            try:
                task = asyncio.create_task(asyncio.to_thread(registry.unregister, workspace_id))
                app.state.pending_activations.add(task)
                task.add_done_callback(worker_finished)
                await asyncio.shield(task)
            except (OSError, ValueError, RuntimeError) as error:
                return JSONResponse({"error": str(error)}, status_code=400)
            return {"status": "unregistered"}

    return app
