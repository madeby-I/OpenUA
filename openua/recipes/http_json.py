"""JSON over HTTP, with three pagination styles and an optional per-record expand step."""

from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass, field, replace
from typing import Any

from ..catalog import Source
from ..config import Settings
from ..http import Http, HttpError
from .base import FetchResult, RecipeError
from .common import (
    build_request,
    ensure_no_arcgis_error,
    ensure_ok,
    extract_records,
    fill_template,
    get_path,
    parse_json,
)

log = logging.getLogger(__name__)

MAX_PAGES_DEFAULT = 10
EMPTY_PAGE_RETRY_SECONDS = 1.5


@dataclass(frozen=True)
class _Call:
    """Everything one request of this source needs except the parameters that change per page."""

    http: Http
    method: str
    headers: dict[str, str]
    body: Any
    source_id: str
    records_path: str

    async def json(self, url: str, params: dict[str, Any]) -> tuple[Any, int]:
        if self.method == "POST":
            response = await self.http.post(url, params=params, headers=self.headers, json_body=self.body)
        else:
            response = await self.http.get(url, params=params, headers=self.headers)
        ensure_ok(response, self.source_id)
        payload = parse_json(response.content, self.source_id)
        ensure_no_arcgis_error(payload, url, self.source_id)
        return payload, len(response.content)

    async def page(self, url: str, params: dict[str, Any]) -> tuple[list[dict[str, Any]], int]:
        """One page of records; an empty page is retried once, since some APIs return one transiently."""
        payload, nbytes = await self.json(url, params)
        chunk = extract_records(payload, self.records_path)
        if not chunk:
            await asyncio.sleep(EMPTY_PAGE_RETRY_SECONDS)
            payload, more = await self.json(url, params)
            nbytes += more
            chunk = extract_records(payload, self.records_path)
        return chunk, nbytes


@dataclass
class _Pages:
    """Records collected across pages, with the bytes read and the pages fetched. ``cut``: the last page was
    full when a cap stopped the paging, so the publisher has more than was kept."""

    records: list[dict[str, Any]] = field(default_factory=list)
    nbytes: int = 0
    count: int = 0
    cut: bool = False


async def _by_page_number(call: _Call, url: str, params: dict[str, Any], rule: dict[str, Any], max_pages: int, cap: int) -> _Pages:
    """``in: body`` puts the page number into a JSON body instead of the query. With ``size``, a page shorter
    than that is the last one, so no request is spent on an empty page."""
    out, param, page = _Pages(), rule.get("param", "page"), int(rule.get("start", 1))
    in_body, size = rule.get("in") == "body", int(rule.get("size", 0))
    if in_body and not isinstance(call.body, dict):
        raise RecipeError(f"{call.source_id}: pagination in the body needs a JSON object body")
    while out.count < max_pages and len(out.records) < cap:
        if in_body:
            chunk, nbytes = await replace(call, body={**call.body, param: page}).page(url, params)
        else:
            chunk, nbytes = await call.page(url, {**params, param: page})
        out.nbytes += nbytes
        out.count += 1
        if not chunk:
            return out
        out.records.extend(chunk)
        if size and len(chunk) < size:
            return out
        page += 1
    out.cut = out.count > 0 and bool(out.records)
    return out


async def _by_offset(call: _Call, url: str, params: dict[str, Any], rule: dict[str, Any], max_pages: int, cap: int) -> _Pages:
    out = _Pages()
    param, limit_param = rule.get("param", "offset"), rule.get("limit_param", "limit")
    page_size, offset = int(rule.get("limit", 100)), int(rule.get("start", 0))
    while out.count < max_pages and len(out.records) < cap:
        chunk, nbytes = await call.page(url, {**params, param: offset, limit_param: page_size})
        out.nbytes += nbytes
        out.count += 1
        if not chunk:
            return out
        out.records.extend(chunk)
        if len(chunk) < page_size:
            return out
        offset += page_size
    out.cut = out.count > 0 and bool(out.records)
    return out


async def _by_next_url(call: _Call, url: str, params: dict[str, Any], rule: dict[str, Any], max_pages: int, cap: int) -> _Pages:
    out, path = _Pages(), rule.get("path", "next_page.uri")
    next_url: str | None = url
    while next_url and out.count < max_pages and len(out.records) < cap:
        payload, nbytes = await call.json(next_url, params)
        out.nbytes += nbytes
        chunk = extract_records(payload, call.records_path)
        out.count += 1
        if not chunk:
            return out
        out.records.extend(chunk)
        candidate = get_path(payload, path)
        next_url = candidate if isinstance(candidate, str) and candidate != next_url else None
        params = {}  # the next URL carries its own query
    out.cut = bool(next_url) and bool(out.records)
    return out


PAGINATION = {"page": _by_page_number, "offset": _by_offset, "next_url": _by_next_url}


async def fetch(source: Source, http: Http, settings: Settings) -> FetchResult:
    recipe = source.recipe
    url, params, headers, body = build_request(source)
    call = _Call(http, recipe.method, headers, body, source.id, recipe.records_path)
    rule = recipe.pagination or {}
    kind = rule.get("type")
    cap = min(recipe.max_records, settings.max_records_per_fetch)
    if not kind:
        payload, nbytes = await call.json(url, params)
        pages = _Pages(extract_records(payload, recipe.records_path), nbytes, 1)
    elif kind in PAGINATION:
        pages = await PAGINATION[kind](call, url, params, rule, int(rule.get("max_pages", MAX_PAGES_DEFAULT)), cap)
    else:
        raise RecipeError(f"{source.id}: unknown pagination type {kind!r}")
    records = pages.records[:cap]
    total_bytes = pages.nbytes
    cut = bool(kind) and (pages.cut or len(pages.records) > cap)
    if cut:
        log.info("%s: stopped at %d pages and %d records; the publisher has more", source.id, pages.count, len(records))
    meta: dict[str, Any] = {"pages": pages.count, "url": url, "cut": cut}
    if recipe.expand and records:
        records, expand_bytes = await _expand(source, http, records, headers)
        total_bytes += expand_bytes
        meta["expanded"] = len(records)
    return FetchResult(records=records, raw_bytes=total_bytes, meta=meta)


async def _expand(source: Source, http: Http, records: list[dict[str, Any]], headers: dict[str, str]) -> tuple[list[dict[str, Any]], int]:
    expand = source.recipe.expand
    assert expand is not None
    semaphore = asyncio.Semaphore(expand.concurrency)
    subset = records[: expand.max]
    total_bytes = 0

    async def _one(record: dict[str, Any]) -> dict[str, Any] | None:
        nonlocal total_bytes
        try:
            detail_url = fill_template(expand.url, record)
        except RecipeError:
            return None
        async with semaphore:
            try:
                response = await http.get(detail_url, headers=headers)
            except HttpError:
                return None
        if response.status >= 400:
            return None
        total_bytes += len(response.content)
        try:
            payload = parse_json(response.content, source.id)
        except RecipeError:
            return None
        detail = get_path(payload, expand.records_path)
        if isinstance(detail, list):
            detail = detail[0] if detail else None
        if not isinstance(detail, dict):
            return None
        return {**record, **detail} if expand.merge else detail

    results = await asyncio.gather(*(_one(r) for r in subset))
    expanded = [r for r in results if r is not None]
    return expanded + records[expand.max:], total_bytes
