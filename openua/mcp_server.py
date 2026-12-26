"""OpenUA as an MCP server.

Two ways to run it:

* mounted inside the API process at ``/mcp`` (Streamable HTTP) — same lake, no extra process;
* standalone over stdio (``openua mcp`` / ``python -m openua.mcp_server``) for Claude Code, Codex,
  Claude Desktop and other local clients. It talks to the running API over HTTP, so the DuckDB file
  has exactly one writer; with no server running it reads the public site, and the bundled sample for what the site cannot
  answer or when it cannot be reached (standalone.py, live.py).
"""

from __future__ import annotations

import asyncio
import json
import os
from typing import Any, Protocol
from urllib.parse import quote

import httpx
from mcp.server.mcpserver import MCPServer

from . import __version__
from .config import get_settings
from .copilot_lang import localize
from .service import brief_row, page_tiles

INSTRUCTIONS = (
    "OpenUA is a live open-data lake of Ukrainian public data for entrepreneurs. "
    "For common questions (exchange rates, tenders, prices, budget) start with list_views and read_view: they are "
    "the portal's curated pages. Otherwise use list_sources or search_records, then query_sql (DuckDB dialect; typed tables are named "
    "t_<source_id with underscores>; the records table holds JSON for every source). Cite source ids."
)


class Backend(Protocol):
    async def list_sources(self, q: str, category: str) -> Any: ...
    async def describe_source(self, source_id: str) -> Any: ...
    async def get_records(self, source_id: str, limit: int, q: str) -> Any: ...
    async def query_sql(self, sql: str, limit: int) -> Any: ...
    async def search_records(self, q: str, limit: int) -> Any: ...
    async def fetch_now(self, source_id: str) -> Any: ...
    async def lake_stats(self) -> Any: ...
    async def categories(self) -> Any: ...
    async def catalog(self) -> Any: ...
    async def hubs(self) -> Any: ...
    async def hub(self, hub_id: str) -> Any: ...
    async def view(self, view_id: str) -> Any: ...
    async def list_views(self) -> Any: ...


async def _list_views(backend: Backend) -> list[dict[str, Any]]:
    return page_tiles([(hub, await backend.hub(hub["id"])) for hub in await backend.hubs()])


class LocalBackend:
    """Tools answered in this process (the API mounts it at /mcp and attaches the engine at start)."""

    def __init__(self, service: Any, views: Any = None, translator: Any = None) -> None:
        self.service = service
        self.views = views  # ViewService, attached by the API once the hubs are loaded
        self.translator = translator  # English twins of page rows, as /api/views sends them

    async def list_sources(self, q: str, category: str) -> Any:
        return await asyncio.to_thread(self.service.list_sources_brief, q, category or None)

    async def describe_source(self, source_id: str) -> Any:
        return await asyncio.to_thread(self.service.describe_source, source_id)

    async def get_records(self, source_id: str, limit: int, q: str) -> Any:
        return await asyncio.to_thread(self.service.get_records, source_id, limit, 0, q or None)

    async def query_sql(self, sql: str, limit: int) -> Any:
        return await asyncio.to_thread(self.service.query, sql, limit)

    async def search_records(self, q: str, limit: int) -> Any:
        return await asyncio.to_thread(self.service.search, q, limit)

    async def fetch_now(self, source_id: str) -> Any:
        return await self.service.fetch_now(source_id)

    async def lake_stats(self) -> Any:
        return await asyncio.to_thread(self.service.stats)

    async def categories(self) -> Any:
        return await asyncio.to_thread(self.service.categories)

    async def catalog(self) -> Any:
        return await asyncio.to_thread(self.service.catalog_export)

    async def hubs(self) -> Any:
        return await asyncio.to_thread(self.views.list_hubs)

    async def hub(self, hub_id: str) -> Any:
        return await asyncio.to_thread(self.views.hub, hub_id)

    async def list_views(self) -> Any:
        return await _list_views(self)

    async def view(self, view_id: str) -> Any:
        data = await asyncio.to_thread(self.views.view, view_id)
        return data if self.translator is None else await asyncio.to_thread(self.translator.view, data)


class HttpBackend:
    def __init__(self, api_url: str) -> None:
        self.base = api_url.rstrip("/")
        self._client = httpx.AsyncClient(timeout=120.0)

    async def _get(self, path: str, **params: Any) -> Any:
        response = await self._client.get(self.base + path, params={k: v for k, v in params.items() if v not in (None, "")})
        response.raise_for_status()
        return response.json()

    async def _post(self, path: str, body: dict[str, Any] | None = None) -> Any:
        response = await self._client.post(self.base + path, json=body or {})
        response.raise_for_status()
        return response.json()

    async def list_sources(self, q: str, category: str) -> Any:
        rows = await self._get("/api/sources", q=q, category=category)
        limit = 120
        slim = [brief_row(r) for r in rows[:limit]]
        result = {"total": len(rows), "shown": len(slim), "sources": slim}
        if len(rows) > limit:
            result["hint"] = "Truncated. Filter with q (free text) and/or category; list_categories shows the categories."
        return result

    async def describe_source(self, source_id: str) -> Any:
        return await self._get(f"/api/sources/{source_id}")

    async def get_records(self, source_id: str, limit: int, q: str) -> Any:
        return await self._get(f"/api/sources/{source_id}/records", limit=limit, q=q)

    async def query_sql(self, sql: str, limit: int) -> Any:
        return await self._post("/api/query", {"sql": sql, "limit": limit})

    async def search_records(self, q: str, limit: int) -> Any:
        return await self._get("/api/search", q=q, limit=limit)

    async def fetch_now(self, source_id: str) -> Any:
        return await self._post(f"/api/sources/{source_id}/fetch")

    async def lake_stats(self) -> Any:
        return await self._get("/api/stats")

    async def categories(self) -> Any:
        return await self._get("/api/categories")

    async def catalog(self) -> Any:
        return await self._get("/api/catalog.json")

    async def hubs(self) -> Any:
        return await self._get("/api/hubs")

    async def hub(self, hub_id: str) -> Any:
        return await self._get(f"/api/hubs/{quote(hub_id, safe='')}")

    async def list_views(self) -> Any:
        return await _list_views(self)

    async def view(self, view_id: str) -> Any:
        return await self._get(f"/api/views/{quote(view_id, safe='')}")


def _totals(stats: dict[str, Any]) -> dict[str, Any]:
    """The statistics without their two per-source lists, which are too long for an assistant to read."""
    for part, rows in (("lake", "per_source"), ("scheduler", "upcoming")):
        if isinstance(stats.get(part), dict):
            stats = {**stats, part: {key: value for key, value in stats[part].items() if key != rows}}
    return stats


def build_server(backend: Backend, note: str = "") -> MCPServer:
    """The tools over any backend; ``note`` tells the assistant what is special about this one."""
    server = MCPServer("openua", instructions=f"{INSTRUCTIONS} {note}".strip(), version=__version__)

    @server.tool(name="list_views", description="The portal's curated pages by topic (view_id, titles, one-line summary). Prefer these for common questions.")
    async def list_views() -> list[dict[str, Any]]:
        return await backend.list_views()

    @server.tool(name="read_view", description="Read one curated page exactly as people see it: headline number and every block with its rows. "
                 "lang 'en' or 'uk' gives the page in that one language (English names and labels where the site has them).")
    async def read_view(view_id: str, lang: str = "") -> dict[str, Any]:
        data = await backend.view(view_id)
        return localize(data, lang) if lang in {"en", "uk"} else data

    @server.tool(name="list_sources", description="List OpenUA data sources with fetch state (at most 120 per call). Optional free-text q and category filter.")
    async def list_sources(q: str = "", category: str = "") -> dict[str, Any]:
        return await backend.list_sources(q, category)

    @server.tool(name="list_categories", description="Categories in the catalog with source counts.")
    async def list_categories() -> list[dict[str, Any]]:
        return await backend.categories()

    @server.tool(name="describe_source", description="Full detail for one source: fields, typed-table schema, sample records, fetch history.")
    async def describe_source(source_id: str) -> dict[str, Any]:
        return await backend.describe_source(source_id)

    @server.tool(name="get_records", description="Latest records of one source as JSON; q filters by text.")
    async def get_records(source_id: str, limit: int = 25, q: str = "") -> dict[str, Any]:
        return await backend.get_records(source_id, limit, q)

    @server.tool(name="query_sql", description="Read-only DuckDB SQL over the site's data (SELECT/WITH). Typed tables: t_<source_id_with_underscores>. Always LIMIT.")
    async def query_sql(sql: str, limit: int = 200) -> dict[str, Any]:
        return await backend.query_sql(sql, limit)

    @server.tool(name="search_records", description="Full-text search across every record of every source.")
    async def search_records(q: str, limit: int = 25) -> dict[str, Any]:
        return await backend.search_records(q, limit)

    @server.tool(name="fetch_now", description="Refresh one source from upstream right now.")
    async def fetch_now(source_id: str) -> dict[str, Any]:
        return await backend.fetch_now(source_id)

    @server.tool(name="lake_stats", description="Overall lake totals and scheduler status. For numbers per source use list_sources or describe_source.")
    async def lake_stats() -> dict[str, Any]:
        return _totals(await backend.lake_stats())

    @server.resource("openua://catalog", name="catalog", description="The full source catalog as JSON", mime_type="application/json")
    async def catalog_resource() -> str:
        return json.dumps(await backend.catalog(), ensure_ascii=False)

    return server


def main() -> None:
    if os.environ.get("OPENUA_API_URL"):  # an address was given: that server or an error, never the sample instead
        build_server(HttpBackend(get_settings().api_url)).run("stdio")
        return
    from .standalone import serve_stdio

    asyncio.run(serve_stdio())


if __name__ == "__main__":
    main()
