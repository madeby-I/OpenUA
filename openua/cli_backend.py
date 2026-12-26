"""Where the command line reads and writes: a running server's API, or the lake itself.

DuckDB allows one writing process per file, so when a server is up the CLI goes through its HTTP API.
"""

from __future__ import annotations

import asyncio
import sys
from typing import Any

import httpx

from .catalog import Catalog
from .config import get_settings
from .http import Http
from .lake import Lake, QueryFailed
from .scheduler import Scheduler
from .service import Service


def server_up(api_url: str) -> bool:
    try:
        return httpx.get(f"{api_url}/api/health", timeout=1.5).status_code == 200
    except httpx.HTTPError:
        return False


class Remote:
    """Talk to a running OpenUA API."""

    def __init__(self, api_url: str) -> None:
        self.base = api_url.rstrip("/")
        self.client = httpx.Client(timeout=600.0)

    def list_sources(self, q: str, category: str | None) -> list[dict[str, Any]]:
        params = {"q": q}
        if category:
            params["category"] = category
        return self.client.get(f"{self.base}/api/sources", params=params).raise_for_status().json()

    def fetch(self, source_id: str, accept: bool = False) -> dict[str, Any]:
        params = {"accept": "true"} if accept else {}
        return self.client.post(f"{self.base}/api/sources/{source_id}/fetch", params=params).raise_for_status().json()

    def query(self, sql: str, limit: int) -> dict[str, Any]:
        response = self.client.post(f"{self.base}/api/query", json={"sql": sql, "limit": limit})
        if response.status_code >= 400:
            raise QueryFailed(response.json().get("detail", response.text))
        return response.json()


class Local:
    """Open the lake in this process (only when no server holds it)."""

    def __init__(self) -> None:
        self.settings = get_settings()
        self.catalog = Catalog.load(self.settings.catalog_dir)
        self.lake = Lake(self.settings.db_path, self.settings.snapshots_dir, self.settings.snapshot_keep, policy=self.catalog.policy)
        self.http = Http(timeout=self.settings.http_timeout, user_agent=self.settings.user_agent)
        self.scheduler = Scheduler(self.catalog, self.lake, self.http, self.settings)
        self.service = Service(self.settings, self.catalog, self.lake, self.scheduler)

    def list_sources(self, q: str, category: str | None) -> list[dict[str, Any]]:
        return self.service.list_sources(q, category)

    def query(self, sql: str, limit: int) -> dict[str, Any]:
        return self.service.query(sql, limit)

    def close(self) -> None:
        asyncio.run(self.http.aclose())
        self.lake.close()


def backend() -> Remote | Local:
    """The running server when there is one, else the lake opened here."""
    settings = get_settings()
    if server_up(settings.api_url):
        print(f"(using running server at {settings.api_url})", file=sys.stderr)
        return Remote(settings.api_url)
    return Local()
