"""Milk across chains: the same cartons at Silpo (its MCP server) and at Megamarket (its public product pages).

A price is shown only for a milk both shops sell now, in the same pack: no price is better than a wrong one.
The Megamarket sample is cut from the shop's real page (26 December 2026).
"""

from __future__ import annotations

import datetime as dt
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import httpx
import pytest
import respx

from openua.catalog import Catalog
from openua.config import Settings
from openua.connectors.megamarket import parse_product
from openua.http import HOST_MIN_INTERVAL, Http
from openua.lake import Lake
from openua.recipes import RecipeError, fetch_source
from openua.views import ViewService

from .conftest import make_source

ROOT = Path(__file__).resolve().parents[1]
NOW = dt.datetime(2026, 12, 26, 21, 0)
PAGE = (ROOT / "tests" / "fixtures" / "sources" / "megamarket-milk.html").read_text(encoding="utf-8")
SHOP = "https://megamarket.ua/products"
EAN = "4823005209379"
MILKS = ["yahotynske-2.6-870", "prostonashe-2.5-870", "ferma-2.5-840", "molokiia-ultra-2.5-950"]


@pytest.fixture(scope="module")
def catalog() -> Catalog:
    return Catalog.load(ROOT / "catalog")


@pytest.fixture
def http() -> Http:
    return Http(timeout=5.0, user_agent="test", retries=0, min_interval=0, host_intervals={})


def shop_source(*products: tuple[str, str, str]) -> Any:
    listed = [{"milk": milk, "slug": slug, "ean": ean} for milk, slug, ean in products]
    return make_source("mega", recipe={"kind": "custom", "custom": "openua.connectors.megamarket:fetch_products",
                                       "url": SHOP, "params": {"products": listed}, "key": ["milk"]})


# ------------------------------------------------------------------ Megamarket's product page
def test_a_product_page_gives_the_price_of_one_pack_and_what_is_in_it() -> None:
    assert parse_product(PAGE) == {"ean": EAN, "title": "Молоко Яготинське пастеризоване 2.6% 870г", "price": 75.7,
                                   "fat": 2.6, "grams": 870}


def test_a_milk_that_is_sold_out_has_no_price() -> None:
    assert parse_product(PAGE.replace('<div class="price">75', '<div class="gone">75'))["price"] is None


@respx.mock
async def test_each_product_page_is_read_and_labelled(http: Http, settings: Settings) -> None:
    respx.get("https://megamarket.ua/robots.txt").mock(return_value=httpx.Response(200, text="User-agent: *\nDisallow: /api/\n"))
    respx.get(f"{SHOP}/a").mock(return_value=httpx.Response(200, text=PAGE))
    respx.get(f"{SHOP}/b").mock(return_value=httpx.Response(200, text=PAGE.replace(EAN, "111").replace("75<", "60<")))
    rows = (await fetch_source(shop_source(("one", "a", EAN), ("two", "b", "111")), http, settings)).records
    assert [(row["milk"], row["price"], row["url"]) for row in rows] == [("one", 75.7, f"{SHOP}/a"), ("two", 60.7, f"{SHOP}/b")]


@respx.mock
async def test_a_page_that_is_gone_or_sells_something_else_gives_no_price(http: Http, settings: Settings) -> None:
    respx.get("https://megamarket.ua/robots.txt").mock(return_value=httpx.Response(404))
    respx.get(f"{SHOP}/a").mock(return_value=httpx.Response(200, text=PAGE))
    respx.get(f"{SHOP}/gone").mock(return_value=httpx.Response(404))
    respx.get(f"{SHOP}/other").mock(return_value=httpx.Response(200, text=PAGE.replace(EAN, "999")))
    source = shop_source(("one", "a", EAN), ("two", "gone", "222"), ("three", "other", "333"))
    assert [row["milk"] for row in (await fetch_source(source, http, settings)).records] == ["one"]
    with pytest.raises(RecipeError, match="no product"):
        await fetch_source(shop_source(("three", "other", "333")), http, settings)


@respx.mock
async def test_a_refusal_stops_the_pull(http: Http, settings: Settings) -> None:
    robots = respx.get("https://megamarket.ua/robots.txt").mock(return_value=httpx.Response(200, text="User-agent: *\nDisallow: /products/\n"))
    page = respx.get(f"{SHOP}/a").mock(return_value=httpx.Response(200, text=PAGE))
    with pytest.raises(RecipeError, match=r"robots\.txt"):
        await fetch_source(shop_source(("one", "a", EAN)), http, settings)
    assert robots.called and not page.called


@respx.mock
async def test_a_bot_check_is_an_error_not_an_empty_shelf(http: Http, settings: Settings) -> None:
    respx.get("https://megamarket.ua/robots.txt").mock(return_value=httpx.Response(404))
    respx.get(f"{SHOP}/a").mock(return_value=httpx.Response(403, text="Just a moment..."))
    with pytest.raises(Exception, match="403"):
        await fetch_source(shop_source(("one", "a", EAN)), http, settings)


# ------------------------------------------------------------------ the catalog
def test_the_shop_is_asked_at_the_pace_its_robots_txt_names() -> None:
    assert HOST_MIN_INTERVAL["megamarket.ua"] >= 3  # Crawl-delay: 3


def test_both_shops_are_asked_for_the_same_milks_a_few_times_a_day(catalog: Catalog) -> None:
    silpo, mega = catalog.require("silpo-mcp-milk"), catalog.require("megamarket-milk-prices")
    assert [call["label"] for call in silpo.recipe.mcp["calls"] if call.get("record") is not False] == MILKS
    assert [product["milk"] for product in mega.recipe.params["products"]] == MILKS
    for source in (silpo, mega):
        assert source.min_check_seconds == source.refresh_seconds >= 21_600  # not on every 15-minute round
        assert catalog.verdict(source).licence == "unofficial"  # the public copy carries a preview, not the records


def test_minfins_milk_page_is_off_now_that_no_page_reads_it(catalog: Catalog) -> None:
    source = catalog.require("minfin-supermarket-milk-prices")
    assert source.fetchability() == (False, "disabled in catalog")
    for path in (ROOT / "views").glob("*.json"):
        assert "minfin_supermarket_milk" not in path.read_text(encoding="utf-8"), path.name


# ------------------------------------------------------------------ the table on the page
def silpo_row(milk: str, price: float, pack: str = "870г", stock: int = 5) -> dict[str, Any]:
    return {"_call": milk, "id": milk, "title": milk, "price": price, "displayRatio": pack, "stock": stock}


def mega_row(milk: str, price: float | None, grams: int = 870) -> dict[str, Any]:
    return {"milk": milk, "ean": milk, "title": milk, "price": price, "grams": grams, "fat": 2.5, "url": f"{SHOP}/{milk}"}


@pytest.fixture
def table(tmp_path: Path, catalog: Catalog) -> Iterator[Any]:
    """table(silpo rows, megamarket rows) -> the block "Milk across chains" as the API sends it."""
    lake = Lake(tmp_path / "lake.duckdb", tmp_path / "snaps", policy=catalog.policy)

    def render(silpo: list[dict[str, Any]], mega: list[dict[str, Any]]) -> dict[str, Any]:
        for source_id, rows, checked in (("silpo-mcp-milk", silpo, NOW), ("megamarket-milk-prices", mega, NOW - dt.timedelta(hours=2))):
            lake.ingest(catalog.require(source_id), rows)
            lake.update_state(source_id, total_records=len(rows), last_success_at=checked)
        service = ViewService(ROOT / "views", lake, lambda: catalog, cache_seconds=0)
        service.clock = lambda: NOW
        blocks = service.view("prices-basket")["blocks"]
        return next(b for b in blocks if b["title"]["en"] == "Milk across chains")

    yield render
    lake.close()


def rows_of(block: dict[str, Any]) -> list[tuple[Any, ...]]:
    return [(row["milk"], row["chain"], row["price"], row["per_kg"]) for row in block["rows"]]


def test_the_same_milk_stands_side_by_side_with_the_cheaper_shop_first(table: Any) -> None:
    block = table([silpo_row("yahotynske-2.6-870", 79.49), silpo_row("ferma-2.5-840", 56.9, "840г")],
                  [mega_row("yahotynske-2.6-870", 75.7), mega_row("ferma-2.5-840", 54.7, 840)])
    assert rows_of(block) == [
        ("ferma-2.5-840", "megamarket", 54.7, 65.12), ("ferma-2.5-840", "silpo", 56.9, 67.74),
        ("yahotynske-2.6-870", "megamarket", 75.7, 87.01), ("yahotynske-2.6-870", "silpo", 79.49, 91.37)]


def test_a_milk_only_one_shop_has_now_is_left_out(table: Any) -> None:
    block = table(
        [silpo_row("yahotynske-2.6-870", 79.49), silpo_row("prostonashe-2.5-870", 61.9),
         silpo_row("ferma-2.5-840", 56.9, "840г", stock=0), silpo_row("molokiia-ultra-2.5-950", 99, "1000г")],
        [mega_row("yahotynske-2.6-870", 75.7), mega_row("prostonashe-2.5-870", None),
         mega_row("ferma-2.5-840", 54.7, 840), mega_row("molokiia-ultra-2.5-950", 83.9, 950)])
    assert {row[0] for row in rows_of(block)} == {"yahotynske-2.6-870"}  # sold out, sold out, another pack: no pair


def test_every_milk_and_shop_is_named_in_both_languages_and_the_older_check_is_shown(table: Any) -> None:
    block = table([silpo_row("yahotynske-2.6-870", 79.49)], [mega_row("yahotynske-2.6-870", 75.7)])
    names = {field["key"]: field.get("map") or {} for field in block["fields"]}
    assert set(names["milk"]) == set(MILKS) and set(names["chain"]) == {"silpo", "megamarket"}
    assert all(text["uk"] and text["en"] for key in ("milk", "chain") for text in names[key].values())
    assert block["checked"].startswith("2026-12-26T19:00") or block["checked"].startswith("2026-12-26 19:00")
