"""Local development entry point and the offline Chinese-CLIP demo."""

from __future__ import annotations

import argparse
import asyncio
import copy
import dataclasses
import json
import logging
import multiprocessing
import os
import re
import secrets
import signal
import socket
import sqlite3
import sys
import threading
import time
import webbrowser
from pathlib import Path
from typing import Any

import uvicorn
from uvicorn.config import LOGGING_CONFIG

from photo_search.api.context import ApiContext
from photo_search.api.session import bootstrap_session_credential
from photo_search.api.settings import ApiSettings, BindNotAllowed
from photo_search.backup import create_backup, restore_backup
from photo_search.catalog.errors import CatalogError
from photo_search.ingestion.cli import add_catalog_parser, run_catalog_command
from photo_search.models.embedding.cli import add_embedding_parser, run_embedding_command
from photo_search.models.embedding.registry import registry_for
from photo_search.runtime.data_root_lease import (
    DataRootLeaseBusy,
    acquire_data_root_lease,
)
from photo_search.runtime.device import DevicePolicy
from photo_search.storage import storage_clean, storage_clean_retention, storage_inspect
from photo_search.storage_maintenance import storage_optimize_vectors, storage_vacuum
from photo_search.workers.client import AiWorkerClient
from photo_search.workers.query_encoder import (
    EncoderWiring,
    default_model_dir,
    resolve_provider_encoder,
    resolve_query_encoder,
)

#: A cold CUDA start on a power-gated laptop GPU can take minutes; validation runs use
#: generous deadlines so a slow start is never mistaken for a hung worker.
COLD_START_TIMEOUT_SECONDS = 900.0

#: Overrides for the pinned embedding model of a *normal* run (P4-02N). They exist so the
#: model can live outside the default data root without compiling a user path into the
#: source; an explicit command line value always wins over the environment.
MODEL_DIR_ENV = "PHOTO_SEARCH_MODEL_DIR"
MODEL_MANIFEST_ENV = "PHOTO_SEARCH_MODEL_MANIFEST"
MODEL_DEVICE_ENV = "PHOTO_SEARCH_MODEL_DEVICE"

#: Query parameters that must never reach a log file, even in an access log line.
_SECRET_QUERY = re.compile(r"(?i)([?&](?:token|csrf_token|mws_generation)=)[^&\s\"]*")


def redact_token_query(text: str) -> str:
    """Replace a bootstrap credential in a request line with a placeholder."""
    return _SECRET_QUERY.sub(r"\1<redacted>", str(text))


class TokenRedactingFilter(logging.Filter):
    """Keep the one-time credential out of ``uvicorn.access`` lines."""

    def filter(self, record: logging.LogRecord) -> bool:
        if isinstance(record.msg, str):
            record.msg = redact_token_query(record.msg)
        if record.args:
            record.args = tuple(
                redact_token_query(value) if isinstance(value, str) else value
                for value in record.args
            )
        return True


def _log_config() -> dict:
    """Uvicorn's default logging with the credential filter on the access logger."""
    config = copy.deepcopy(LOGGING_CONFIG)
    config.setdefault("filters", {})["token_redaction"] = {"()": TokenRedactingFilter}
    config.setdefault("loggers", {}).setdefault("uvicorn.access", {})["filters"] = [
        "token_redaction"
    ]
    return config


def _open_browser_when_ready(url: str, host: str, port: int) -> None:
    """Open the one-time session URL once the local HTTP listener is accepting connections."""

    def _worker() -> None:
        deadline = time.monotonic() + 60.0
        while time.monotonic() < deadline:
            try:
                with socket.create_connection((host, int(port)), timeout=0.25):
                    webbrowser.open(url, new=2)
                    return
            except OSError:
                time.sleep(0.15)

    threading.Thread(target=_worker, name="photo-search-browser", daemon=True).start()


class _ShutdownAwareServer(uvicorn.Server):
    def __init__(self, config: uvicorn.Config, stop: threading.Event) -> None:
        super().__init__(config)
        self._stop = stop
        self._finished = threading.Event()
        self._exit_requested = False
        self._owner_thread = threading.get_ident()
        self._shutdown_phase = "signal received"
        self._shutdown_succeeded = False

    def handle_exit(self, sig: int, frame: Any) -> None:
        first = not self._exit_requested
        self._exit_requested = True
        self._stop.set()
        if first:
            def warn_if_waiting() -> None:
                if not self._finished.wait(5):
                    frame = sys._current_frames().get(self._owner_thread)
                    stack = []
                    while frame is not None:
                        module = str(frame.f_globals.get("__name__", "?"))
                        stack.append(f"{module}.{frame.f_code.co_name}:{frame.f_lineno}")
                        frame = frame.f_back
                    logging.getLogger("uvicorn.error").warning(
                        "Shutdown still waiting after 5s; phase=%s; %s HTTP tasks, %s connections; "
                        "main thread stack (innermost first): %s",
                        self._shutdown_phase,
                        len(self.server_state.tasks),
                        len(self.server_state.connections),
                        " <- ".join(stack),
                    )

            threading.Thread(target=warn_if_waiting, name="shutdown-diagnostic", daemon=True).start()
            super().handle_exit(sig, frame)

    async def shutdown(self, sockets: Any = None) -> None:
        self._shutdown_phase = "closing listeners and connections"
        try:
            await super().shutdown(sockets=sockets)
            self._shutdown_succeeded = not (
                self.force_exit
                or getattr(self.lifespan, "shutdown_failed", False)
                or getattr(self.lifespan, "error_occurred", False)
            )
        finally:
            self._shutdown_phase = "server shutdown returned"

    async def _wait_tasks_to_complete(self) -> None:
        self._shutdown_phase = "waiting for connections, requests and listeners"
        try:
            if sys.platform != "win32":
                await super()._wait_tasks_to_complete()
                return
            logger = logging.getLogger("uvicorn.error")
            while True:
                if self.server_state.connections and not self.force_exit:
                    logger.info("Waiting for connections to close.")
                    while self.server_state.connections and not self.force_exit:
                        await asyncio.sleep(0.1)
                if self.server_state.tasks and not self.force_exit:
                    logger.info("Waiting for background tasks to complete.")
                    while self.server_state.tasks and not self.force_exit:
                        await asyncio.sleep(0.1)
                for server in self.servers:
                    try:
                        await asyncio.wait_for(server.wait_closed(), timeout=1.0)
                    except asyncio.TimeoutError:
                        # Python 3.12 wait_closed also waits for transport accounting.
                        # Never bypass live protocol connections or application tasks.
                        if self.server_state.connections or self.server_state.tasks:
                            break
                        logger.warning(
                            "Listener close still waiting without HTTP connections or tasks; "
                            "continuing application shutdown (listener transport count=%s)",
                            getattr(server, "_active_count", "unknown"),
                        )
                else:
                    if not self.server_state.connections and not self.server_state.tasks:
                        return
        finally:
            self._shutdown_phase = "application lifespan shutdown"

    def run(self, *args: Any, **kwargs: Any) -> None:
        try:
            super().run(*args, **kwargs)
        except KeyboardInterrupt:
            # Uvicorn replays captured SIGINT after graceful shutdown. asyncio.run's
            # own signal handler can turn that replay into a second interruption.
            if not (self._shutdown_succeeded and signal.SIGINT in self._captured_signals):
                raise
        finally:
            self._finished.set()


def _serve(args: argparse.Namespace) -> int:
    """Start a guarded chooser before opening the selected library."""
    from photo_search.config import catalog_db_path
    from photo_search.workspaces import WorkspaceRegistry, WorkspaceRegistryError

    settings = ApiSettings.create(data_root=args.data_root, bind_host=args.host, bind_port=args.port,
                                  allow_non_loopback=args.allow_non_loopback)
    try:
        settings.validate_bind()
    except BindNotAllowed as error:
        print(f"error: BIND_NOT_ALLOWED: {error}", file=sys.stderr)
        return 2
    try:
        registry = WorkspaceRegistry(settings.data_root)
        first_use = not registry.path.exists()
        records = registry.read()
        if first_use and not records and catalog_db_path(settings.data_root).is_file():
            registry.register_existing(settings.data_root, "默认图库")
    except (WorkspaceRegistryError, OSError, DataRootLeaseBusy) as error:
        print(f"photo-search: workspace startup failed: {error}", file=sys.stderr)
        return 2

    try:
        server_lease = acquire_data_root_lease(registry.root / "server")
    except DataRootLeaseBusy as error:
        print(f"photo-search: another application instance is running: {error}", file=sys.stderr)
        return 2
    try:
        return _run_workspace_server(args, settings, registry)
    finally:
        server_lease.close()


def _run_workspace_server(args: argparse.Namespace, settings: ApiSettings, registry: Any) -> int:
    from photo_search.api.workspace_startup import WorkspaceDispatcher, create_workspace_startup

    bootstrap = bootstrap_session_credential(settings)
    settings = dataclasses.replace(settings, session_token=bootstrap.token)
    stop = threading.Event()

    async def on_activate(activation, sessions):
        root = Path(activation.record.data_root)
        from photo_search.config import SHARED_MODEL_DATA_ROOT_ENV

        os.environ[SHARED_MODEL_DATA_ROOT_ENV] = str(settings.data_root)
        transition = root / "runtime" / "embedding-offline-transition.json"
        consuming = root / "runtime" / "embedding-offline-transition-consuming.json"
        maintenance = root / "runtime" / "storage-maintenance-request.json"
        if (transition.is_file() or consuming.is_file()) and maintenance.is_file():
            raise RuntimeError("存在冲突的离线维护请求，请先处理")
        transition_result = None
        if transition.is_file() or consuming.is_file():
            from photo_search.models.embedding.offline_transition import execute_pending_transition

            try:
                transition_result = await asyncio.to_thread(
                    execute_pending_transition, root, activation._root_lease
                )
            except Exception as error:  # preserve the current profile on pre-commit failure
                transition_result = {"status": "error", "reason": type(error).__name__,
                                     "message": str(error)[:400]}
            if transition_result is not None:
                print("photo-search: offline embedding transition " +
                      json.dumps(transition_result, ensure_ascii=False, sort_keys=True))
        else:
            try:
                maintenance_result = await asyncio.to_thread(activation.run_startup_maintenance)
            except Exception as error:
                maintenance_result = {"status": "error", "reason": type(error).__name__}
            if maintenance_result is not None:
                print("photo-search: offline maintenance " +
                      json.dumps(maintenance_result, ensure_ascii=False, sort_keys=True))

        from photo_search.app import create_app

        selected = dataclasses.replace(settings, data_root=root)
        wiring = _encoder_wiring(args, root)
        api = ApiContext(selected, service_factory=activation.open_service,
                         encoder_factory=wiring.factory,
                         refresh_manifest_path=str(wiring.manifest) if wiring.available else None)
        api.sessions = sessions
        api.shutdown_requested = stop
        if transition_result and transition_result.get("status") == "activated":
            resolved_encoder = api.query_encoder()
            transition_result["serving_state"] = "READY" if resolved_encoder is not None else "ACTIVE_MODEL_UNAVAILABLE"
            if resolved_encoder is None:
                transition_result["serving_error"] = wiring.reason
            from photo_search.storage_ui import _atomic_json, _state_path

            _atomic_json(_state_path(root, "embedding-offline-transition-result.json"), transition_result)
        generation = secrets.token_urlsafe(24)
        app = create_app(settings=selected, context=api, startup_lease=activation._root_lease,
                         startup_owner=activation, workspace_generation=generation,
                         workspace_id=activation.record.workspace_id,
                         workspace_legacy_storage=root.resolve() == settings.data_root.resolve())
        app.state.workspace_name = activation.record.display_name
        lifespan = app.router.lifespan_context(app)
        await lifespan.__aenter__()
        try:
            registry.mark_opened(activation.record.workspace_id)
        except (OSError, ValueError, RuntimeError):
            logging.getLogger("photo_search").exception("could not update last opened workspace")
        return app, lifespan, generation

    startup = create_workspace_startup(settings, registry, on_activate=on_activate)
    application = WorkspaceDispatcher(startup)
    session_url = (f"http://{settings.browser_host()}:{settings.bind_port}/api/v1/session"
                   f"?next=/&token={bootstrap.token}")
    print(f"photo-search: listening on http://{settings.bind_host}:{settings.bind_port}")
    print(f"photo-search: open this single-use session URL to start the local session:\n  {session_url}")
    if args.open_browser:
        _open_browser_when_ready(session_url, settings.browser_host(), settings.bind_port)
    sys.stdout.flush()
    config = uvicorn.Config(application, host=settings.bind_host, port=settings.bind_port,
                            log_config=_log_config())
    _ShutdownAwareServer(config, stop).run()
    return 0


def _encoder_wiring(args: argparse.Namespace, data_root: Path) -> Any:
    """Where this process looks for the pinned model, and whether it found it.

    P4-Embedding-Arch: the *active search profile* names the provider this process must serve,
    so the provider is resolved from that profile and from the registry of installed models
    rather than from a compiled-in model name. ``--model-dir``/``--model-manifest`` stay as an
    explicit single-provider override for diagnostics and tests, and both paths keep P4-02N's
    honest ``MODEL_DIR_MISSING``/``MANIFEST_MISSING`` answers.
    """
    device = args.model_device or os.environ.get(MODEL_DEVICE_ENV) or None
    requested = None if device in (None, "auto") else str(device)
    explicit_dir = args.model_dir or os.environ.get(MODEL_DIR_ENV)
    explicit_manifest = args.model_manifest or os.environ.get(MODEL_MANIFEST_ENV)
    if explicit_dir or explicit_manifest:
        return resolve_query_encoder(
            model_dir=Path(explicit_dir or _default_model_dir(data_root)),
            manifest_path=Path(explicit_manifest or _default_manifest()),
            device=requested,
        )
    registry = registry_for(data_root)
    activated = active_provider_id(data_root)
    provider = registry.find(activated) if activated is not None else registry.default()
    if activated is not None:
        from photo_search.models.embedding.cli import read_active_profile

        profile = read_active_profile(data_root)
        if profile and profile.get("processor_id"):
            try:
                provider = registry.for_processor(profile["processor_id"])
            except CatalogError:
                provider = None
    if provider is None:
        return EncoderWiring("PROVIDER_UNKNOWN", "", "", None, activated or "")
    return resolve_provider_encoder(provider=provider, device=requested)


def active_provider_id(data_root: Path) -> str | None:
    """The provider of this catalog's activated search profile, read without writing.

    The startup entry must not migrate or create a catalog just to look at one pointer, so this
    is a plain read-only query against the documented ``0007`` tables; anything unreadable means
    "no activated profile", which falls back to the historical default provider.
    """
    from photo_search.config import catalog_db_path
    from photo_search.models.embedding.base import provider_id_of_processor

    path = Path(catalog_db_path(data_root))
    if not path.is_file():
        return None
    try:
        connection = sqlite3.connect(f"file:{path.as_posix()}?mode=ro", uri=True)
    except sqlite3.Error:
        return None
    try:
        row = connection.execute(
            "SELECT profile_id FROM active_search_profile WHERE state_id = 1"
        ).fetchone()
        if row is None or row[0] is None:
            return None
        profile = connection.execute(
            "SELECT embedding_processor_id FROM search_profiles WHERE profile_id = ?",
            (str(row[0]),),
        ).fetchone()
    except sqlite3.Error:
        return None
    finally:
        connection.close()
    if profile is None or profile[0] is None:
        return None
    return provider_id_of_processor(str(profile[0]))


def _default_model_dir(data_root: Path | None = None) -> Path:
    """The pinned model directory under the resolved application data root (P0-04)."""
    from photo_search.config import resolve_model_data_root

    return default_model_dir(resolve_model_data_root(data_root))


def _default_manifest() -> Path:
    if getattr(sys, "frozen", False):
        return Path(sys._MEIPASS) / "tools" / "prepare_models" / "manifests" / "chinese-clip-vit-b-16.json"
    return Path.cwd() / "tools" / "prepare_models" / "manifests" / "chinese-clip-vit-b-16.json"


def _demo_search(
    model_dir: Path,
    manifest: Path,
    device: str | None,
    device_policy: DevicePolicy,
    output: Path | None,
) -> int:
    """Run the deterministic fixture search inside the managed AI worker."""
    from contextlib import nullcontext

    from photo_search.runtime.background_slot import background_model_slot

    gpu_requested = device != "cpu" and not (
        device is None and device_policy == DevicePolicy.CPU_PREFERRED
    )
    with (
        background_model_slot() if gpu_requested else nullcontext()
    ), AiWorkerClient(
        model_dir, manifest, device=device, device_policy=device_policy
    ) as worker:
        health = worker.health(timeout=COLD_START_TIMEOUT_SECONDS)
        demo = worker.demo_search(timeout=COLD_START_TIMEOUT_SECONDS)
        usage = worker.provider_usage(timeout=COLD_START_TIMEOUT_SECONDS)
    report = {
        "status": "ok",
        "device": demo["device"],
        "runtime": health.get("runtime"),
        "provider_usage": usage["sessions"],
        "query": demo["query"],
        "query_l2_norm": demo["query_l2_norm"],
        "images": demo["images"],
        "top_k": demo["top_k"],
    }
    if output is not None:
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_text(
            json.dumps(report, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
            newline="\n",
        )
    print(json.dumps(report, ensure_ascii=False))
    return 0


def main() -> None:
    parser = argparse.ArgumentParser(description="Personal local photo search")
    subparsers = parser.add_subparsers(dest="command")
    demo = subparsers.add_parser("demo-search", help="run the offline Chinese-CLIP fixture search")
    demo.add_argument("--model-dir", type=Path, default=_default_model_dir())
    demo.add_argument("--manifest", type=Path, default=_default_manifest())
    demo.add_argument(
        "--device",
        default="cuda",
        help="cuda (default, GPU required) or cpu (explicit reported degradation)",
    )
    demo.add_argument("--device-policy", default=DevicePolicy.CPU_ALLOWED.value)
    demo.add_argument(
        "--output",
        type=Path,
        default=None,
        help="write the JSON report to this path as UTF-8 (console output still prints)",
    )
    add_catalog_parser(subparsers)
    add_embedding_parser(subparsers)
    workspaces = subparsers.add_parser("workspaces", help="recover the workspace registry")
    workspace_commands = workspaces.add_subparsers(dest="workspaces_command")
    recover_workspaces = workspace_commands.add_parser("recover", help="restore the previous registry")
    recover_workspaces.add_argument("--data-root", type=Path, required=True)
    models = subparsers.add_parser("models", help="inspect or explicitly prepare first-use AI models")
    model_commands = models.add_subparsers(dest="models_command")
    model_status = model_commands.add_parser("status", help="read lightweight model status")
    model_status.add_argument("--data-root", type=Path, required=True)
    model_status.add_argument("--json", action="store_true")
    model_prepare = model_commands.add_parser("prepare", help="prepare missing models with per-component confirmation")
    model_prepare.add_argument("--data-root", type=Path, required=True)
    model_prepare.add_argument("--component", choices=("all", "qwen", "ocr", "face"), default=None)
    model_smoke = model_commands.add_parser("smoke-ocr", help="run OCR on one supplied synthetic or test image")
    model_smoke.add_argument("--data-root", type=Path, required=True)
    model_smoke.add_argument("--image", type=Path, required=True)
    backup = subparsers.add_parser("backup", help="stopped-service backup and restore")
    backup_commands = backup.add_subparsers(dest="backup_command")
    for name, help_text in (
        ("create", "create a consistent stopped-service backup"),
        ("restore", "restore a backup into an empty data root"),
    ):
        command = backup_commands.add_parser(name, help=help_text)
        command.add_argument("--json", action="store_true", help="emit one JSON document")
        command.add_argument("--data-root", type=Path, required=True)
        command.add_argument("--bundle", type=Path, required=True)
        if name == "create":
            command.add_argument(
                "--stopped",
                action="store_true",
                help="confirm all writers and catalog/Lance handles are stopped",
            )
    storage = subparsers.add_parser("storage", help="read-only storage accounting and stopped-service file GC")
    storage_commands = storage.add_subparsers(dest="storage_command")
    storage_inspect_parser = storage_commands.add_parser("inspect", help="inspect storage usage")
    storage_inspect_parser.add_argument("--data-root", type=Path, required=True)
    storage_inspect_parser.add_argument("--deep", action="store_true", help="bounded recursive scan; otherwise only inspect catalog and sidecars")
    storage_inspect_parser.add_argument("--json", action="store_true")
    storage_clean_parser = storage_commands.add_parser("clean", help="preview or clean derived files")
    storage_clean_parser.add_argument("--data-root", type=Path, required=True)
    storage_clean_parser.add_argument("--scope", choices=("artifacts", "media-cache", "previews", "face-crops"), required=True)
    storage_clean_parser.add_argument("--stopped", action="store_true", help="confirm all data-root writers are stopped")
    storage_clean_parser.add_argument("--apply", action="store_true", help="execute the fresh eligibility check; without this flag only preview")
    storage_clean_parser.add_argument("--json", action="store_true")
    retention_clean_parser = storage_commands.add_parser(
        "clean-retained", help="clean derived artifacts and media for completed retention tombstones"
    )
    retention_clean_parser.add_argument("--data-root", type=Path, required=True)
    retention_clean_parser.add_argument("--stopped", action="store_true", help="confirm all data-root writers are stopped")
    retention_clean_parser.add_argument("--apply", action="store_true", help="execute a fresh identity-checked cleanup; without this flag only preview")
    retention_clean_parser.add_argument("--json", action="store_true")
    for name, help_text in (
        ("optimize-vectors", "inspect or maintain active LanceDB vectors (stopped service only)"),
        ("vacuum", "inspect or compact SQLite free pages (stopped service only)"),
    ):
        command = storage_commands.add_parser(name, help=help_text)
        command.add_argument("--data-root", type=Path, required=True)
        command.add_argument("--stopped", action="store_true", help="confirm all data-root writers are stopped")
        command.add_argument("--apply", action="store_true", help="run offline maintenance; default is preview")
        command.add_argument("--json", action="store_true")
    parser.add_argument(
        "--host",
        default=None,
        help="bind address for the local API (default 127.0.0.1)",
    )
    parser.add_argument(
        "--port", type=int, default=None, help="bind port for the local API (default 8000)"
    )
    parser.add_argument(
        "--allow-non-loopback",
        action="store_true",
        help="explicitly accept exposing the API beyond this machine (no LAN auth exists)",
    )
    parser.add_argument(
        "--open-browser",
        action="store_true",
        help="open the one-time local session URL in the system default browser after startup",
    )
    parser.add_argument(
        "--data-root",
        type=Path,
        default=None,
        help="override the application data root (diagnostics and tests)",
    )
    parser.add_argument(
        "--model-dir",
        type=Path,
        default=None,
        help=(
            "pinned embedding model directory to serve text/image search from "
            "(default: <data root>/models/chinese_clip/vit-b-16; "
            f"env {MODEL_DIR_ENV})"
        ),
    )
    parser.add_argument(
        "--model-manifest",
        type=Path,
        default=None,
        help=(
            "pinned model manifest (default: the shipped Chinese-CLIP manifest; "
            f"env {MODEL_MANIFEST_ENV})"
        ),
    )
    parser.add_argument(
        "--model-device",
        choices=("auto", "cuda", "cpu"),
        default=None,
        help=(
            "device for the query encoder: auto follows the ADR-0001 policy (default CUDA, "
            f"an explicit cpu request is a reported degradation); env {MODEL_DEVICE_ENV}"
        ),
    )
    args = parser.parse_args()
    if args.command == "workspaces":
        from photo_search.workspaces import WorkspaceRegistry, WorkspaceRegistryError

        try:
            if args.workspaces_command != "recover":
                raise WorkspaceRegistryError("choose workspaces recover")
            WorkspaceRegistry(args.data_root).recover_previous()
        except (OSError, ValueError, RuntimeError) as error:
            print(f"workspace recovery failed: {error}", file=sys.stderr)
            raise SystemExit(1)
        print("workspace registry recovered")
        raise SystemExit(0)
    if args.command == "catalog":
        raise SystemExit(run_catalog_command(args))
    if args.command == "embedding":
        raise SystemExit(run_embedding_command(args))
    if args.command == "models":
        from photo_search.models.first_run_cli import run_models_command

        raise SystemExit(run_models_command(args))
    if args.command == "backup":
        try:
            if args.backup_command == "create":
                payload = create_backup(
                    data_root=args.data_root, destination=args.bundle, stopped=args.stopped
                )
            elif args.backup_command == "restore":
                payload = restore_backup(bundle=args.bundle, data_root=args.data_root)
            else:
                raise CatalogError("USAGE", "choose one of ['create', 'restore']")
        except CatalogError as error:
            payload, code = {"status": "error", "error": error.as_dict()}, 1
        else:
            code = 0
        if args.json:
            json.dump(payload, sys.stdout, ensure_ascii=False, sort_keys=True)
            print()
        else:
            print(payload)
        raise SystemExit(code)
    if args.command == "storage":
        try:
            if args.storage_command == "inspect":
                payload = storage_inspect(args.data_root, deep=args.deep)
            elif args.storage_command == "clean":
                payload = storage_clean(
                    args.data_root,
                    scopes=(args.scope,),
                    apply=args.apply,
                    stopped=args.stopped,
                )
            elif args.storage_command == "clean-retained":
                payload = storage_clean_retention(
                    args.data_root,
                    apply=args.apply,
                    stopped=args.stopped,
                )
            elif args.storage_command == "optimize-vectors":
                payload = storage_optimize_vectors(
                    args.data_root, apply=args.apply, stopped=args.stopped
                )
            elif args.storage_command == "vacuum":
                payload = storage_vacuum(
                    args.data_root, apply=args.apply, stopped=args.stopped
                )
            else:
                payload = {"status": "error", "code": "USAGE", "message": "choose storage inspect or clean"}
        except (OSError, ValueError, RuntimeError) as error:
            payload = {"status": "error", "code": "STORAGE_OPERATION_FAILED", "reason": type(error).__name__}
        print(json.dumps(payload, ensure_ascii=False, sort_keys=True) if args.json else json.dumps(payload, ensure_ascii=False, indent=2))
        raise SystemExit(0 if payload.get("status") in {"ok", "preview"} else 1)
    if args.command == "demo-search":
        raise SystemExit(
            _demo_search(
                args.model_dir,
                args.manifest,
                args.device,
                DevicePolicy(args.device_policy),
                args.output,
            )
        )
    raise SystemExit(_serve(args))


if __name__ == "__main__":
    multiprocessing.freeze_support()
    main()
