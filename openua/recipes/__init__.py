"""Fetch recipes: turn a catalog :class:`Source` into a list of records.

Each recipe kind maps to an async function ``(source, http, settings) -> FetchResult``.
"""

from __future__ import annotations

import logging
from collections.abc import Awaitable, Callable

from ..catalog import Source
from ..config import Settings
from ..http import Http
from .base import FetchResult, RecipeError
from .common import apply_transform
from .period import stamp_period

log = logging.getLogger("openua.recipes")

Fetcher = Callable[[Source, Http, Settings], Awaitable[FetchResult]]


def _registry() -> dict[str, Fetcher]:
    from . import ckan, custom, feeds, html, http_json, mcp_tool, tabular

    return {
        "http_json": http_json.fetch,
        "csv": tabular.fetch_csv,
        "xlsx": tabular.fetch_xlsx,
        "rss": feeds.fetch_rss,
        "xml": feeds.fetch_xml,
        "geojson": feeds.fetch_geojson,
        "ckan": ckan.fetch,
        "html": html.fetch,
        "mcp": mcp_tool.fetch,
        "custom": custom.fetch,
    }


async def _each(fetcher: Fetcher, source: Source, http: Http, settings: Settings) -> FetchResult:
    """One run per variant (``recipe.each``), in order; each run's records carry the variant's labels."""
    records: list[dict] = []
    raw_bytes = 0
    for variant in source.recipe.each:
        body = {**(source.recipe.body or {}), **variant.body} if variant.body else source.recipe.body
        recipe = source.recipe.model_copy(update={"each": [], "params": {**source.recipe.params, **variant.params}, "body": body})
        result = await fetcher(source.model_copy(update={"recipe": recipe}), http, settings)
        records += [{**record, **variant.add} for record in result.records]
        raw_bytes += result.raw_bytes
    return FetchResult(records=records, raw_bytes=raw_bytes)


async def fetch_source(source: Source, http: Http, settings: Settings) -> FetchResult:
    """Run the recipe for a source and apply its transform and record cap."""
    fetchers = _registry()
    fetcher = fetchers.get(source.recipe.kind)
    if fetcher is None:
        raise RecipeError(f"unknown recipe kind {source.recipe.kind!r}")
    result = await (_each(fetcher, source, http, settings) if source.recipe.each else fetcher(source, http, settings))
    records = apply_transform(result.records, source.recipe.transform)
    records = stamp_period(records, source.recipe.period, result.meta, source.recipe.url, source.id)
    cap = min(source.recipe.max_records, settings.max_records_per_fetch)
    if len(records) > cap:
        log.info("%s: capping %d records to %d", source.id, len(records), cap)
        records = records[:cap]
    return FetchResult(records=records, raw_bytes=result.raw_bytes, meta=result.meta)


__all__ = ["FetchResult", "RecipeError", "fetch_source"]
