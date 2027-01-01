"""The REST API's routes, grouped as the portal uses them: meta, sources, pages, data and the copilot.

``openua.api.create_app`` builds the application and calls each ``add_*`` function. Reading pages and
sources is open; SQL, search, fetching, reloading and the copilot need ``require_owner`` (see access.py).
"""

from __future__ import annotations

import asyncio
import collections
import hashlib
import json
import os
import time
from collections.abc import AsyncIterator, Callable
from typing import Any

from fastapi import Depends, FastAPI, HTTPException, Query, Request
from fastapi.encoders import jsonable_encoder
from fastapi.responses import HTMLResponse, JSONResponse, Response, StreamingResponse
from pydantic import BaseModel, Field, model_validator

from . import __version__
from .access import is_allowed
from .apidocs import render_reference
from .catalog import CatalogError
from .config import Settings
from .copilot import Copilot
from .display import render_preview
from .lake import QueryFailed, QueryRejected, QueryTimeout, utcnow
from .presentation import Display
from .service import Service
from .views import ViewError

Guard = Callable[[Request], None]

RATE_LIMIT_WINDOW_SECONDS = 60
PUSH_STOP_SECONDS = 15


class RateLimiter:
    """Small in-memory per-client limiter (requests per minute)."""

    def __init__(self, per_minute: int) -> None:
        self.per_minute = per_minute
        self._hits: dict[str, collections.deque[float]] = collections.defaultdict(collections.deque)

    def __call__(self, request: Request) -> None:
        client = request.client.host if request.client else "unknown"
        now = time.monotonic()
        bucket = self._hits[client]
        while bucket and now - bucket[0] > RATE_LIMIT_WINDOW_SECONDS:
            bucket.popleft()
        if len(bucket) >= self.per_minute:
            raise HTTPException(status_code=429, detail=f"rate limit: {self.per_minute} requests per minute")
        bucket.append(now)


# OPENUA_RATE_SCALE multiplies every limit (e.g. 20 on a dev box where tooling shares one client IP).
RATE_SCALE = max(float(os.environ.get("OPENUA_RATE_SCALE", "1") or 1), 0.1)
limit_reads = RateLimiter(int(600 * RATE_SCALE))
limit_queries = RateLimiter(int(120 * RATE_SCALE))
limit_fetches = RateLimiter(int(30 * RATE_SCALE))
limit_copilot = RateLimiter(int(20 * RATE_SCALE))
limit_mcp = RateLimiter(int(120 * RATE_SCALE))


class QueryBody(BaseModel):
    sql: str = Field(min_length=1, max_length=20_000)
    limit: int | None = Field(default=None, ge=1, le=10_000)


class ChatMessage(BaseModel):
    role: str = Field(pattern="^(user|assistant)$")
    content: str = Field(min_length=1, max_length=20_000)


MAX_CHAT_CHARS = 60_000  # message + history re-sent to the model on every tool round


class ChatBody(BaseModel):
    message: str = Field(min_length=1, max_length=8_000)
    history: list[ChatMessage] = Field(default_factory=list, max_length=40)
    lang: str = Field(default="uk", pattern="^(uk|en)$")

    @model_validator(mode="after")
    def _total_size(self) -> ChatBody:
        if len(self.message) + sum(len(m.content) for m in self.history) > MAX_CHAT_CHARS:
            raise ValueError(f"conversation too long (over {MAX_CHAT_CHARS} characters): start a new chat")
        return self


class PreviewBody(BaseModel):
    display: Display


def validated_json(request: Request, data: Any) -> Response:
    """JSON with an ETag; a client that already holds this exact answer gets an empty 304.
    The portal re-reads open pages every two minutes, so most of those reads cost nothing."""
    response = JSONResponse(jsonable_encoder(data))
    tag = '"' + hashlib.sha256(response.body).hexdigest()[:32] + '"'
    held = {t.strip().removeprefix("W/") for t in request.headers.get("if-none-match", "").split(",")}
    if tag in held:
        return Response(status_code=304, headers={"ETag": tag})
    response.headers["ETag"] = tag
    return response


def _service(request: Request) -> Service:
    return request.app.state.service



def add_error_handlers(app: FastAPI) -> None:
    """Unknown ids are 404; refused or failing SQL is 400; SQL over its time budget is 504."""
    @app.exception_handler(KeyError)
    async def _not_found(_: Request, exc: KeyError) -> JSONResponse:
        return JSONResponse({"detail": str(exc.args[0]) if exc.args else "not found"}, status_code=404)

    @app.exception_handler(QueryRejected)
    async def _rejected(_: Request, exc: QueryRejected) -> JSONResponse:
        return JSONResponse({"detail": str(exc)}, status_code=400)

    @app.exception_handler(QueryFailed)
    async def _failed(_: Request, exc: QueryFailed) -> JSONResponse:
        return JSONResponse({"detail": str(exc)}, status_code=400)

    @app.exception_handler(QueryTimeout)
    async def _timeout(_: Request, exc: QueryTimeout) -> JSONResponse:
        return JSONResponse({"detail": str(exc)}, status_code=504)


def add_meta_routes(app: FastAPI, settings: Settings, require_owner: Guard) -> None:
    @app.get("/api/docs", include_in_schema=False, response_class=HTMLResponse)
    async def api_docs() -> HTMLResponse:
        """A reference that works without outside files (see apidocs.py)."""
        return HTMLResponse(render_reference(app.openapi()))

    @app.get("/api/health")
    async def health(request: Request) -> Response:
        """503 once the lake cannot be used any more: the program is about to end and start again."""
        ok = request.app.state.lake_watch.failure is None
        facts = {"ok": ok, "version": __version__, "time": utcnow().isoformat()}
        if (copies := request.app.state.daily_copy) is not None:
            facts["copy"] = await asyncio.to_thread(copies.status)
        return JSONResponse(facts if ok else {**facts, "error": "the database failed"}, status_code=200 if ok else 503)

    @app.get("/api/stats", dependencies=[Depends(limit_reads)])
    async def stats(request: Request, service: Service = Depends(_service)) -> Response:
        data = await asyncio.to_thread(service.stats)
        # Tell the portal whether THIS viewer may use the copilot, so it can say so instead of failing.
        data["copilot"] = {**data.get("copilot", {}), "allowed": is_allowed(settings.allowed_users, request.headers)}
        data["repo_url"] = settings.repo_url  # the About page's "code" link; empty hides it
        return validated_json(request, data)

    @app.get("/api/categories", dependencies=[Depends(limit_reads)])
    async def categories(service: Service = Depends(_service)) -> list[dict[str, Any]]:
        return await asyncio.to_thread(service.categories)

    @app.get("/api/scheduler", dependencies=[Depends(limit_reads)])
    async def scheduler_status(service: Service = Depends(_service)) -> dict[str, Any]:
        return await asyncio.to_thread(service.scheduler.status)

    @app.get("/api/fetches", dependencies=[Depends(limit_reads)])
    async def fetches(
        service: Service = Depends(_service), limit: int = Query(50, ge=1, le=500), source_id: str | None = None
    ) -> list[dict[str, Any]]:
        return await asyncio.to_thread(service.lake.recent_fetches, limit, source_id)

    @app.post("/api/reload", dependencies=[Depends(require_owner), Depends(limit_fetches)])
    async def reload_catalog(request: Request, service: Service = Depends(_service)) -> dict[str, Any]:
        try:
            catalog = await asyncio.to_thread(service.reload)
            views = await asyncio.to_thread(request.app.state.views.reload)
        except (CatalogError, ViewError) as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return {**catalog, **views}

    @app.get("/api/tables", dependencies=[Depends(limit_reads)])
    async def tables(service: Service = Depends(_service)) -> list[dict[str, Any]]:
        return await asyncio.to_thread(service.tables)


def add_source_routes(app: FastAPI, require_owner: Guard) -> None:
    @app.get("/api/sources", dependencies=[Depends(limit_reads)])
    async def list_sources(
        request: Request,
        service: Service = Depends(_service),
        q: str = "",
        category: str | None = None,
        status: str | None = None,
        fields: str = Query("full", pattern="^(full|brief)$", description="brief: the portal's slim table of every source"),
    ) -> Response:
        listing = service.list_sources_slim if fields == "brief" else service.list_sources
        return validated_json(request, await asyncio.to_thread(listing, q, category, status))

    @app.get("/api/checks", dependencies=[Depends(limit_reads)])
    async def checks(request: Request, service: Service = Depends(_service)) -> Response:
        """When each source was last checked: {source id: time in UTC}."""
        return validated_json(request, await asyncio.to_thread(service.checks))

    @app.get("/api/catalog.json", dependencies=[Depends(limit_reads)])
    async def catalog_json(service: Service = Depends(_service)) -> list[dict[str, Any]]:
        return service.catalog_export()

    @app.get("/api/sources/{source_id}", dependencies=[Depends(limit_reads)])
    async def describe_source(source_id: str, request: Request, service: Service = Depends(_service)) -> Response:
        return validated_json(request, await asyncio.to_thread(service.describe_source, source_id))

    @app.get("/api/sources/{source_id}/schema", dependencies=[Depends(limit_reads)])
    async def source_schema(source_id: str, service: Service = Depends(_service)) -> dict[str, Any]:
        source = service.catalog.require(source_id)
        columns = await asyncio.to_thread(service.lake.schema, source.typed_table)  # a read may wait: never on the event loop
        return {"source_id": source.id, "typed_table": source.typed_table, "columns": columns}

    @app.get("/api/sources/{source_id}/records", dependencies=[Depends(limit_reads)])
    async def source_records(
        source_id: str,
        service: Service = Depends(_service),
        limit: int = Query(50, ge=1, le=1000),
        offset: int = Query(0, ge=0),
        q: str | None = None,
    ) -> dict[str, Any]:
        return await asyncio.to_thread(service.get_records, source_id, limit, offset, q)

    @app.post("/api/sources/{source_id}/fetch", dependencies=[Depends(require_owner), Depends(limit_fetches)])
    async def fetch_source(source_id: str, accept: bool = False, service: Service = Depends(_service)) -> dict[str, Any]:
        # accept=true stores a pull the shrink guard would hold (the owner has checked the upstream change)
        return await service.fetch_now(source_id, accept=accept)


def add_page_routes(app: FastAPI, require_owner: Guard) -> None:
    """Topics, pages and source previews, with English twins added for English readers."""
    @app.get("/api/hubs", dependencies=[Depends(limit_reads)])
    async def hubs(request: Request) -> Response:
        data = await asyncio.to_thread(request.app.state.views.list_hubs)
        return validated_json(request, await asyncio.to_thread(request.app.state.translator.hubs, data))

    @app.get("/api/hubs/{hub_id}", dependencies=[Depends(limit_reads)])
    async def hub(hub_id: str, request: Request) -> Response:
        data = await asyncio.to_thread(request.app.state.views.hub, hub_id)
        return validated_json(request, await asyncio.to_thread(request.app.state.translator.hub, data))

    @app.get("/api/views/{view_id}", dependencies=[Depends(limit_reads)])
    async def view(view_id: str, request: Request) -> Response:
        data = await asyncio.to_thread(request.app.state.views.view, view_id)
        return validated_json(request, await asyncio.to_thread(request.app.state.translator.view, data))

    @app.get("/api/sources/{source_id}/preview", dependencies=[Depends(limit_reads)])
    async def source_preview(source_id: str, request: Request, service: Service = Depends(_service)) -> Response:
        data = await asyncio.to_thread(service.preview, source_id)  # the data policy applies there
        return validated_json(request, await asyncio.to_thread(request.app.state.translator.preview, data))

    @app.post("/api/sources/{source_id}/preview", dependencies=[Depends(require_owner), Depends(limit_queries)])
    async def source_preview_dry_run(source_id: str, body: PreviewBody, service: Service = Depends(_service)) -> dict[str, Any]:
        """Render a proposed display spec without saving it (used when writing catalog display specs)."""
        source = service.catalog.require(source_id)
        return await asyncio.to_thread(render_preview, service.lake, source, body.display)


def add_data_routes(app: FastAPI, require_owner: Guard) -> None:
    @app.post("/api/query", dependencies=[Depends(require_owner), Depends(limit_queries)])
    async def query(body: QueryBody, service: Service = Depends(_service)) -> dict[str, Any]:
        return await asyncio.to_thread(service.query, body.sql, body.limit)

    @app.get("/api/search", dependencies=[Depends(require_owner), Depends(limit_queries)])
    async def search(
        service: Service = Depends(_service),
        q: str = Query(min_length=1, max_length=500),
        limit: int = Query(50, ge=1, le=500),
        source_id: str | None = None,
    ) -> dict[str, Any]:
        return await asyncio.to_thread(service.search, q, limit, source_id)


def add_copilot_route(app: FastAPI, require_owner: Guard) -> None:
    @app.post("/api/copilot/chat", dependencies=[Depends(require_owner), Depends(limit_copilot)])
    async def copilot_chat(body: ChatBody, request: Request) -> StreamingResponse:
        settings_: Settings = request.app.state.settings
        if not settings_.copilot_enabled:
            raise HTTPException(status_code=503, detail="copilot is disabled (OPENUA_COPILOT=0)")
        if not settings_.anthropic_key_present:
            raise HTTPException(status_code=503, detail="copilot needs ANTHROPIC_API_KEY in the server environment")
        copilot: Copilot = request.app.state.copilot

        async def events() -> AsyncIterator[bytes]:
            async for event in copilot.chat([m.model_dump() for m in body.history], body.message, body.lang):
                yield f"data: {json.dumps(event, ensure_ascii=False, default=str)}\n\n".encode()

        return StreamingResponse(
            events(),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
        )
