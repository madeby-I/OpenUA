"""Megamarket: today's shelf price of a few named products, read from the shop's public product pages.

The shop has no API for this, and its ``robots.txt`` allows ``/products/`` at one page per 3 seconds (the HTTP
layer keeps that pace). Recipe: ``{"kind": "custom", "custom": "openua.connectors.megamarket:fetch_products",
"url": "https://megamarket.ua/products", "params": {"products": [{"milk": "<label>", "slug": "<page>",
"ean": "<barcode>"}]}}``. The barcode is checked on every pull: a page that is gone, or sells something else by now,
gives no price.
"""

from __future__ import annotations

import logging
import re
from typing import Any

from selectolax.lexbor import LexborHTMLParser

from ..catalog import Source
from ..config import Settings
from ..http import Http, decode_bytes
from ..recipes.base import FetchResult, RecipeError
from ..recipes.common import ensure_ok
from ..robots import RobotsDenied

log = logging.getLogger("openua.connectors.megamarket")

PRICE = re.compile(r"^(\d+)(?:[.,](\d{1,2}))?")
FAT = re.compile(r"(\d+(?:[.,]\d+)?)\s*%")
GRAMS = re.compile(r"(\d+)\s*г\b")


def _number(match: re.Match[str] | None) -> float | None:
    return float(".".join(part for part in match.groups() if part).replace(",", ".")) if match else None


def parse_product(html_text: str) -> dict[str, Any]:
    """Barcode, name, the price of one pack (None when sold out), and the fat and weight its name states."""
    tree = LexborHTMLParser(html_text)

    def text(css: str) -> str:
        node = tree.css_first(f".product_view .product_info {css}")
        return re.sub(r"\s+", "", node.text()) if css.endswith(".price") and node else node.text(strip=True) if node else ""

    title = text("h1")
    grams = GRAMS.search(title)
    return {"ean": text(".sku span"), "title": title, "price": _number(PRICE.match(text("form.variants .price"))),
            "fat": _number(FAT.search(title)), "grams": int(grams[1]) if grams else None}


async def fetch_products(source: Source, http: Http, settings: Settings) -> FetchResult:
    base = source.recipe.url.rstrip("/")
    records: list[dict[str, Any]] = []
    raw_bytes = 0
    for wanted in source.recipe.params.get("products") or []:
        url = f"{base}/{wanted['slug']}"
        try:
            await http.robots.ensure_allowed(http, url, settings.user_agent, source.id)
        except RobotsDenied as exc:
            raise RecipeError(str(exc)) from exc
        response = await http.get(url)
        if response.status == 404:
            log.warning("%s: %s is gone", source.id, url)
            continue
        ensure_ok(response, source.id)
        raw_bytes += len(response.content)
        product = parse_product(decode_bytes(response.content))
        if product["ean"] != wanted["ean"]:
            log.warning("%s: %s now sells %s, not %s", source.id, url, product["ean"] or "nothing", wanted["ean"])
            continue
        records.append({"milk": wanted["milk"], **product, "url": url})
    if not records:
        raise RecipeError(f"{source.id}: no product page could be read")
    return FetchResult(records=records, raw_bytes=raw_bytes)
