"""The public OpenUA site as the MCP tools' backend, for a computer with no OpenUA server of its own.

The site is a published copy: it has pages, sources and their newest records, but no search and no SQL.
Only fixed addresses with a page or source id in them are asked for, never anything typed as a search.
"""

from __future__ import annotations

import asyncio
import copy
import datetime as dt
import json
import os
import re
import time
from typing import Any

import httpx

from .config import get_settings
from .http import HttpError, _read_capped, make_ssl_context
from .service import brief_listing, category_counts, page_tiles

SITE = "https://openua.pages.dev"
TIMEOUT_SECONDS = 6.0  # one whole request; it is tried twice at most
KEEP_SECONDS = 60.0
CLOSE = dt.timedelta(hours=1)  # check times this near each other are one round
MAX_BYTES = 8 * 1024 * 1024
_ID = re.compile(r"[a-z0-9][a-z0-9_-]{0,99}")
TOOLS = ("lake_stats", "list_views", "view", "list_sources", "describe_source", "categories", "get_records")


class LiveDown(RuntimeError):
    """The site gave no usable answer."""


class LiveCannot(RuntimeError):
    """The site has nothing that answers this."""


def site_url() -> str:
    """The site to ask, or "" when OPENUA_LIVE=0 switched it off."""
    if os.environ.get("OPENUA_LIVE", "").strip() == "0":
        return ""
    return (os.environ.get("OPENUA_LIVE_URL", "").strip() or SITE).rstrip("/")


def _time(stamp: Any) -> dt.datetime:
    """The site's times are UTC, written without saying so."""
    then = dt.datetime.fromisoformat(str(stamp))
    return then if then.tzinfo else then.replace(tzinfo=dt.UTC)


def _clock(stamp: Any) -> str:
    return f"{_time(stamp).astimezone(dt.UTC):%Y-%m-%d %H:%M} UTC"


def _ago(stamp: Any) -> str:
    minutes = max(0, int((dt.datetime.now(dt.UTC) - _time(stamp)).total_seconds() // 60))
    count = f"{minutes} min" if minutes < 120 else f"{minutes // 60} h" if minutes < 2880 else f"{minutes // 1440} days"
    return f"{count} ago"


def age(stamp: Any) -> str:
    """'2026-12-26T22:27:55' -> '2026-12-26 22:27 UTC, 8 min ago'."""
    return f"{_clock(stamp)}, {_ago(stamp)}"


def later(*stamps: Any) -> Any:
    """The later of the times given, as the pages' lastCheck does; None when there is none."""
    return max((stamp for stamp in stamps if stamp), key=_time, default=None)


def page_times(times: dict[str, Any]) -> str:
    """One line about the check times of a page's sources: the oldest when they are close together, else
    the typical one with the stragglers named."""
    order = sorted(times.items(), key=lambda item: _time(item[1]))
    typical = order[len(order) // 2][1]
    older = [(name, at) for name, at in order if _time(typical) - _time(at) > CLOSE]
    if not older:
        return age(order[0][1])
    return f"{age(typical)}; older: {', '.join(f'{name} {_ago(at)}' for name, at in older[:3])}"


class LiveBackend:
    """Each tool returns ``(answer, where it is from and how old)``."""

    def __init__(self, base: str, timeout: float = TIMEOUT_SECONDS) -> None:
        self.base = base
        self._timeout = timeout
        self._client: httpx.AsyncClient | None = None
        self._kept: dict[str, tuple[float, Any]] = {}

    async def answer(self, tool: str, *args: Any) -> tuple[Any, str]:
        if tool not in TOOLS:
            raise LiveCannot(tool)
        try:
            return await getattr(self, f"_{tool}")(*args)
        except (KeyError, TypeError, ValueError, AttributeError) as exc:  # an answer in a shape we do not know
            raise LiveDown(f"unexpected answer: {exc!r}") from exc

    async def _get(self, path: str) -> Any:
        kept = self._kept.get(path)
        if kept and time.monotonic() - kept[0] < KEEP_SECONDS:
            return kept[1]
        if self._client is None:  # redirects are not followed (httpx's default), so no other host is ever asked
            self._client = httpx.AsyncClient(verify=make_ssl_context(), headers={"User-Agent": get_settings().user_agent})
        for attempt in (1, 2):
            try:
                body = await asyncio.wait_for(self._read(f"{self.base}/api/{path}"), self._timeout)
                data = json.loads(body)
            except (httpx.TransportError, TimeoutError) as exc:
                if attempt == 2:
                    raise LiveDown(type(exc).__name__) from exc
            except (httpx.HTTPError, httpx.InvalidURL, HttpError, ValueError) as exc:
                raise LiveDown(str(exc)) from exc
            else:
                self._kept[path] = (time.monotonic(), data)
                return data
        raise AssertionError("unreachable")

    async def _read(self, url: str) -> bytes:
        assert self._client is not None
        async with self._client.stream("GET", url, timeout=self._timeout) as response:
            if response.status_code == 404:
                raise LiveCannot("not on the site")
            if response.status_code != 200:
                raise LiveDown(f"HTTP {response.status_code}")
            return await _read_capped(response, MAX_BYTES)

    def _line(self, when: str, verb: str = "updated") -> str:
        return f"live site {self.base}, {verb} {when}"

    async def _site_line(self) -> str:
        return (await self._lake_stats())[1]

    async def _checks(self) -> dict[str, Any]:
        """When the site last checked each source. It sends a page or a source again only when the figures
        change, so their own times are only a floor. Empty when the list cannot be had."""
        try:
            checks = await self._get("checks")
            return {name: at for name, at in checks.items() if _time(at)}
        except (LiveDown, LiveCannot, ValueError, AttributeError):
            return {}

    async def _lake_stats(self) -> tuple[Any, str]:
        stats = await self._get("stats")
        if not isinstance(stats.get("sources"), int):
            raise LiveDown("not OpenUA's statistics")
        return dict(stats), self._line(age(stats["updated"]))

    async def _list_views(self) -> tuple[Any, str]:
        hubs = await self._get("hubs")
        ids = [_known(hub["id"]) for hub in hubs]
        full = await asyncio.gather(*(self._get(f"hubs/{hub_id}") for hub_id in ids))
        out = page_tiles(zip(hubs, full, strict=True))
        if not out:
            raise LiveDown("no pages")
        return out, await self._site_line()

    async def _view(self, view_id: str) -> tuple[Any, str]:
        page = await self._get(f"views/{_known(view_id)}")
        if page["id"] != view_id or not isinstance(page["blocks"], list):
            raise LiveDown("not that page")
        dated = ((page.get("headline") or {}).get("as_of") or {}).get("value")
        checks = await self._checks()
        sources = page.get("sources") or []
        times = {source["id"]: later(source.get("updated"), checks.get(source["id"])) for source in sources}
        times = {name: at for name, at in times.items() if at}
        if times and any(name in checks for name in times):
            line = self._line(page_times(times), "checked")
        else:
            line = self._line(age(page["updated"]), "last changed")
        if any(name in checks for name in times):
            page = _checked(page, checks, times)
        return dict(page), line + (f"; headline number dated {dated}" if dated else "")

    async def _rows(self) -> list[dict[str, Any]]:
        rows = await self._get("sources")
        if not rows or not all(isinstance(row, dict) and "id" in row for row in rows):
            raise LiveDown("not a list of sources")
        return rows

    async def _list_sources(self, q: str, category: str) -> tuple[Any, str]:
        rows = [r for r in await self._rows() if not category or r["category"] == category]
        listing, checks = brief_listing(rows, q), await self._checks()
        for row in listing["sources"]:
            if row["last_fetch_at"]:
                row["last_fetch_at"] = later(row["last_fetch_at"], checks.get(row["id"]))
        return listing, await self._site_line()

    async def _categories(self) -> tuple[Any, str]:
        rows = await self._rows()
        return category_counts((r["category"], r["state"]["total_records"]) for r in rows), await self._site_line()

    async def _describe_source(self, source_id: str) -> tuple[Any, str]:
        detail = await self._get(f"sources/{_known(source_id)}")
        if detail["id"] != source_id:
            raise LiveDown("not that source")
        line = await self._source_line(source_id, detail["state"])
        checked = (await self._checks()).get(source_id)
        if not checked:
            return dict(detail), line
        state = dict(detail["state"])
        state["last_success_at"] = later(state["last_success_at"], checked)
        if state.get("last_fetch_at"):
            state["last_fetch_at"] = later(state["last_fetch_at"], checked)
        return {**detail, "state": state}, line

    async def _source_line(self, source_id: str, state: dict[str, Any]) -> str:
        checked = (await self._checks()).get(source_id)
        at = later(state["last_success_at"], checked)
        if not at:
            return f"live site {self.base}, this source has no data there"
        if not checked:
            return self._line(age(at), "last changed")
        changed = state.get("last_change_at")
        return self._line(age(at), "checked") + (f"; data last changed {_clock(changed)}" if changed else "")

    async def _get_records(self, source_id: str, limit: int, q: str) -> tuple[Any, str]:
        if q:  # search words are never sent, and a handful of records cannot be searched honestly
            raise LiveCannot("get_records with q")
        detail, line = await self._describe_source(source_id)
        records = detail["sample"][: max(1, limit)]
        total = detail["state"]["total_records"]
        answer = {"source_id": source_id, "typed_table": detail["typed_table"], "policy": detail["policy"],
                  "total": total, "limit": limit, "offset": 0, "records": records}
        return answer, f"{line}; the site gives only the newest records: {len(records)} of {total} here"


def _checked(page: dict[str, Any], checks: dict[str, Any], times: dict[str, Any]) -> dict[str, Any]:
    """A copy of the page (the kept one stays as sent) with each check time brought up to the checks list."""
    page = copy.deepcopy(page)
    for item in [page.get("headline"), *page["blocks"]]:
        if not item:
            continue
        at = checks.get(item.get("checked_source") or (item.get("source") or {}).get("id"))
        for key in ("checked", "updated"):
            if item.get(key):
                item[key] = later(item[key], at)
    for source in page["sources"]:
        if source["id"] in times:
            source["updated"] = times[source["id"]]
    page["updated"] = later(*times.values())
    return page


def _known(value: Any) -> str:
    """An id, and nothing else, may become part of an address."""
    if not isinstance(value, str) or not _ID.fullmatch(value):
        raise LiveCannot("not an id")
    return value
