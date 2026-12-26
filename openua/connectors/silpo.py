"""Silpo full-assortment price index: every in-stock product in every top-level category of one store.

Silpo's storefront API (the same one the community Silpo MCP server wraps) pages at 100 items and
accepts one category per request, so a declarative recipe cannot express "the whole shelf".
Recipe: ``{"kind": "custom", "custom": "openua.connectors.silpo:fetch_prices",
"url": "https://sf-ecom-api.silpo.ua/v1/uk/branches/<branchId>"}``; ``params`` are added to every
product request (e.g. ``{"deliveryType": "DeliveryHome"}``).
"""

from __future__ import annotations

import asyncio
from typing import Any

from ..catalog import Source
from ..config import Settings
from ..http import Http
from ..recipes.base import FetchResult, RecipeError
from ..recipes.common import ensure_ok, parse_json

PAGE_SIZE = 100
MAX_PAGES_PER_CATEGORY = 80
CATEGORY_CONCURRENCY = 2
# Cross-cutting collections that only repeat products from the real categories.
SKIP_CATEGORIES = {"spetsialni-propozytsii-5189", "vlasni-marky-5202"}


def _number(value: Any) -> float | None:
    try:
        return None if value is None else float(value)
    except (TypeError, ValueError):
        return None


def slim_product(item: dict[str, Any], category: dict[str, Any], branch_id: str) -> dict[str, Any]:
    price = _number(item.get("displayPrice", item.get("price")))
    old_price = _number(item.get("displayOldPrice", item.get("oldPrice")))
    on_promo = bool(price is not None and old_price and old_price > price)
    return {
        "id": item.get("id"),
        "slug": item.get("slug"),
        "title": item.get("title"),
        "brand": item.get("brandTitle"),
        "price": price,
        "old_price": old_price if on_promo else None,
        "on_promo": on_promo,
        "discount_pct": round((1 - price / old_price) * 100, 1) if on_promo else None,
        "unit": item.get("ratio"),
        "pack": item.get("displayRatio"),
        "stock": _number(item.get("stock")),
        "section": item.get("sectionSlug"),
        "category": category.get("slug"),
        "category_title": category.get("title"),
        "rating": _number(item.get("guestProductRating")),
        "rating_count": item.get("guestProductRatingCount"),
        "branch_id": branch_id,
    }


async def _category_products(http: Http, base: str, category: dict[str, Any], params: dict[str, Any], branch_id: str) -> tuple[list[dict[str, Any]], int]:
    rows: list[dict[str, Any]] = []
    nbytes = 0
    offset = 0
    for _ in range(MAX_PAGES_PER_CATEGORY):
        response = await http.get(
            f"{base}/products",
            params={
                **params,
                "category": category["slug"],
                "includeChildCategories": "true",
                "inStock": "true",
                "sortBy": "popularity",
                "sortDirection": "desc",
                "limit": PAGE_SIZE,
                "offset": offset,
            },
        )
        ensure_ok(response, "silpo")
        nbytes += len(response.content)
        payload = parse_json(response.content, "silpo")
        items = payload.get("items") or []
        rows.extend(slim_product(item, category, branch_id) for item in items if isinstance(item, dict))
        total = payload.get("total") or 0
        offset += PAGE_SIZE
        if len(items) < PAGE_SIZE or offset >= total:
            break
    return rows, nbytes


async def fetch_prices(source: Source, http: Http, settings: Settings) -> FetchResult:
    base = source.recipe.url.rstrip("/")
    if "/branches/" not in base:
        raise RecipeError(f"{source.id}: recipe.url must be https://sf-ecom-api.silpo.ua/v1/uk/branches/<branchId>")
    branch_id = base.rsplit("/", 1)[-1]
    params = {"deliveryType": "DeliveryHome", **source.recipe.params}
    response = await http.get(f"{base}/categories", params={"deliveryType": params["deliveryType"]})
    ensure_ok(response, source.id)
    categories = [
        c for c in (parse_json(response.content, source.id).get("items") or [])
        if isinstance(c, dict) and not c.get("parentId") and c.get("slug") and c["slug"] not in SKIP_CATEGORIES
    ]
    if not categories:
        raise RecipeError(f"{source.id}: no top-level categories returned for branch {branch_id}")

    semaphore = asyncio.Semaphore(CATEGORY_CONCURRENCY)

    async def one(category: dict[str, Any]) -> tuple[list[dict[str, Any]], int]:
        async with semaphore:
            return await _category_products(http, base, category, params, branch_id)

    results = await asyncio.gather(*(one(c) for c in categories))
    cap = min(source.recipe.max_records, settings.max_records_per_fetch)
    seen: set[str] = set()
    records: list[dict[str, Any]] = []
    total_bytes = len(response.content)
    for rows, nbytes in results:
        total_bytes += nbytes
        for row in rows:
            if row["id"] and row["id"] not in seen:
                seen.add(row["id"])
                records.append(row)
    return FetchResult(
        records=records[:cap],
        raw_bytes=total_bytes,
        meta={"branch_id": branch_id, "categories": len(categories), "products": len(records)},
    )
