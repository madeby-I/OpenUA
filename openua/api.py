"""FastAPI application: REST API, MCP mount, copilot stream, and the static portal."""

from __future__ import annotations

import asyncio
import contextlib
import logging
import threading
from collections.abc import AsyncIterator, Callable
from typing import Any
from urllib.parse import urlsplit

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
from starlette.routing import Route

from . import __version__, routes
from .access import LOCAL_HOSTS, OwnerOnly, Shield, host_name, owner_guard
from .background import in_background
from .catalog import Catalog, CatalogError
from .config import Settings, get_settings
from .copilot import Copilot
from .demo import Answers
from .http import Http
from .lake import Lake
from .lake_copy import DailyCopy
from .lake_watch import LakeWatch
from .mcp_server import LocalBackend, build_server
from .online import LocalReader
from .push import HttpTransport, Pusher
from .scheduler import Scheduler
from .service import Service
from .translate import Store, TranslationWorker, Translator
from .translate_engines import make_engine
from .views import ViewError, ViewService

log = logging.getLogger("openua.api")
# One line per upstream request (and presigned download URLs) is noise; keep warnings only.
logging.getLogger("httpx").setLevel(logging.WARNING)

PUSH_STOP_SECONDS = 15


class PortalFiles(StaticFiles):
    """Portal assets, always revalidated (ETag) so a redeploy never serves stale CSS or modules."""

    async def get_response(self, path: str, scope: Any) -> Any:
        response = await super().get_response(path, scope)
        response.headers["Cache-Control"] = "no-cache"
        return response


def _start_translation(settings: Settings, store: Store) -> asyncio.Task[None] | None:
    """The background translation worker, only when OPENUA_TRANSLATE names an engine."""
    try:
        engine = make_engine(settings.translate_engine, settings.translate_model, settings.ollama_url)
    except ValueError as exc:
        log.error("translation stays off: %s", exc)
        return None
    if engine is None:
        return None
    log.info("translating new data with %s (%s)", engine.name, settings.translate_model)
    return asyncio.create_task(TranslationWorker(store, engine).run_forever())


def start_push(
    settings: Settings, service: Service, views: ViewService, translator: Translator
) -> tuple[asyncio.Task[Any], threading.Event]:
    """Keep the online copy fresh from inside the engine (OPENUA_PUSH_URL + key set)."""
    stop = threading.Event()
    transport = HttpTransport(settings.push_url, settings.push_key, stop=stop)
    unfinished = (lambda: translator.pages_waiting() > 0) if settings.translate_engine else None
    pusher = Pusher(LocalReader(service, views, translator), transport, settings.push_daily_rows, stop=stop, unfinished=unfinished)
    return asyncio.create_task(pusher.run_forever(settings.push_interval, round_seconds=settings.check_seconds), name="openua-push"), stop


async def stop_push(task: asyncio.Task[Any], stop: threading.Event) -> None:
    stop.set()
    try:
        await asyncio.wait_for(task, PUSH_STOP_SECONDS)
    except (TimeoutError, asyncio.CancelledError):
        log.warning("push: stopped in the middle of a push; the next start resumes it")


def _lifespan(settings: Settings) -> Callable[[FastAPI], contextlib.AbstractAsyncContextManager[None]]:
    """Open the catalog, lake, scheduler, translator, push and MCP session at start; close them at stop."""

    @contextlib.asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        try:
            catalog = Catalog.load(settings.catalog_dir)
        except CatalogError as exc:
            log.error("catalog failed to load: %s", exc)
            raise
        lake = Lake(settings.db_path, settings.snapshots_dir, settings.snapshot_keep, policy=catalog.policy)
        http = Http(timeout=settings.http_timeout, user_agent=settings.user_agent)
        scheduler = Scheduler(catalog, lake, http, settings)
        service = Service(settings, catalog, lake, scheduler)
        app.state.settings = settings
        app.state.service = service
        app.state.copilot = Copilot(service, settings.model, settings.fallbacks_enabled)
        try:
            app.state.views = ViewService(settings.views_dir, lake, lambda: service.catalog, answers=Answers.load(settings.data_dir))
            app.state.copilot.views = app.state.views  # the copilot reads the same curated pages people see
        except ViewError as exc:
            log.error("views failed to load: %s", exc)
            raise
        # The masked copy SQL reads (public_records); until a source is built its raw JSON is simply not shown.
        public_refresh = asyncio.create_task(in_background(lake.refresh_public))
        if settings.scheduler_enabled:
            scheduler.start()
        store = Store(settings.translations_path)
        app.state.translator = Translator(store)
        app.state.copilot.translator = app.state.translator  # English twins of page rows for English readers
        translating = _start_translation(settings, store)
        push = start_push(settings, service, app.state.views, app.state.translator) if settings.push_enabled else None
        copies = app.state.daily_copy = service.copies = (
            DailyCopy(lake, settings.copy_dir, settings.copy_at, settings.copy_busy_lock) if settings.copy_dir else None
        )
        copying = asyncio.create_task(copies.run_forever(), name="openua-copy") if copies else None
        loop = asyncio.get_running_loop()

        def stop_working() -> None:
            """A failed lake can store nothing: ask no publisher and send nothing until the program has ended."""
            loop.call_soon_threadsafe(scheduler.halt)
            if push is not None:
                push[1].set()

        watch = app.state.lake_watch = LakeWatch(lake, stop_working)
        watch.start()
        log.info("OpenUA %s: %d sources, lake at %s", __version__, len(catalog), settings.db_path)
        mcp_server = getattr(app.state, "mcp_server", None)
        if mcp_server is not None:
            backend: LocalBackend = app.state.mcp_backend  # mounted before the engine existed: give it the engine now
            backend.service, backend.views, backend.translator = service, app.state.views, app.state.translator
            async with mcp_server.session_manager.run():
                yield
        else:
            yield
        watch.stop()
        if copying is not None:
            copying.cancel()  # a check that runs is ended with it
            await asyncio.gather(copying, return_exceptions=True)
        if push is not None:
            await stop_push(*push)
        if translating is not None:
            translating.cancel()
        await scheduler.stop()
        try:
            await public_refresh  # never close the lake under a rebuild
        except Exception:  # logged; the copy is rebuilt at the next start
            log.exception("masked copy refresh failed")
        await http.aclose()
        lake.close()
        store.close()

    return lifespan


def _mount_mcp(app: FastAPI, settings: Settings) -> None:
    """MCP over Streamable HTTP at /mcp, behind the same owner check as the other costly endpoints."""
    backend = LocalBackend(None)
    mcp_server = build_server(backend)
    app.state.mcp_backend = backend
    app.state.mcp_server = mcp_server
    from mcp.server.transport_security import TransportSecuritySettings

    mcp_app = mcp_server.streamable_http_app(
        streamable_http_path="/mcp",
        stateless_http=True,
        json_response=True,
        transport_security=TransportSecuritySettings(enable_dns_rebinding_protection=False),
    )
    # A Route (not a Mount) so POST /mcp is served directly, without a 307 to /mcp/.
    app.router.routes.append(Route("/mcp", endpoint=OwnerOnly(mcp_app, settings.allowed_users, routes.limit_mcp), methods=["GET", "POST", "DELETE"]))


def allowed_hosts(settings: Settings) -> frozenset[str]:
    """localhost, the configured names, and the address the server itself is configured with."""
    own = [settings.host, urlsplit(settings.api_url).netloc]
    named = [f"[{h}]" if h.count(":") > 1 and not h.startswith("[") else h for h in [*settings.allowed_hosts, *own]]
    return LOCAL_HOSTS | {host_name(h) for h in named}


def create_app(settings: Settings | None = None) -> FastAPI:
    """The whole application: the engine starts and stops with it (see ``lifespan``)."""
    settings = settings or get_settings()
    app = FastAPI(
        title="OpenUA", version=__version__, lifespan=_lifespan(settings), docs_url=None, redoc_url=None,
        openapi_url="/api/openapi.json",
    )
    # Same-origin by default: the portal never needs CORS, and "*" would let any web page a tailnet
    # user opens drive the copilot. Opt in per origin with OPENUA_CORS_ORIGINS.
    if settings.cors_origins:
        app.add_middleware(CORSMiddleware, allow_origins=list(settings.cors_origins), allow_methods=["GET", "POST"], allow_headers=["content-type"])
    # Added last, so it runs first.
    app.add_middleware(
        Shield, hosts=allowed_hosts(settings), tailnet=bool(settings.allowed_users), origins=settings.cors_origins,
        open_network=bool(settings.allowed_users) or settings.allow_open,
    )
    require_owner = owner_guard(settings.allowed_users)
    routes.add_error_handlers(app)
    routes.add_meta_routes(app, settings, require_owner)
    routes.add_source_routes(app, require_owner)
    routes.add_page_routes(app, require_owner)
    routes.add_data_routes(app, require_owner)
    routes.add_copilot_route(app, require_owner)
    if settings.mcp_http_enabled:
        _mount_mcp(app, settings)
    if settings.web_dir.is_dir():
        app.mount("/", PortalFiles(directory=str(settings.web_dir), html=True), name="portal")
    return app


app = create_app()
