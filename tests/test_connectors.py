from __future__ import annotations

import datetime as dt
import re
import sys
from pathlib import Path

import httpx
import pytest
import respx

from openua.config import Settings
from openua.connectors.granica import CROSSINGS, fetch_waits, parse_reading
from openua.connectors.silpo import slim_product
from openua.http import Http
from openua.recipes import RecipeError, fetch_source

from .conftest import make_source

BASE = "https://sf-ecom-api.silpo.ua/v1/uk/branches/b-1"


@pytest.fixture
def http() -> Http:
    return Http(timeout=5.0, user_agent="test", retries=0, min_interval=0)


def test_slim_product_marks_promos() -> None:
    row = slim_product({"id": "p", "title": "Milk", "displayPrice": 40, "displayOldPrice": 50, "ratio": "шт"}, {"slug": "dairy", "title": "Dairy"}, "b-1")
    assert row["on_promo"] is True and row["discount_pct"] == 20.0 and row["old_price"] == 50.0
    plain = slim_product({"id": "q", "price": 40, "oldPrice": 40}, {"slug": "dairy"}, "b-1")
    assert plain["on_promo"] is False and plain["old_price"] is None and plain["discount_pct"] is None


@respx.mock
async def test_silpo_prices_walks_categories_and_pages(http: Http, settings: Settings) -> None:
    respx.get(f"{BASE}/categories").mock(return_value=httpx.Response(200, json={"items": [
        {"id": "1", "slug": "dairy", "title": "Dairy", "parentId": None},
        {"id": "2", "slug": "milk", "title": "Milk", "parentId": "1"},
        {"id": "3", "slug": "bread", "title": "Bread", "parentId": None},
        {"id": "4", "slug": "spetsialni-propozytsii-5189", "title": "Promo", "parentId": None},
    ]}))
    dairy_page_1 = [{"id": f"d{i}", "title": f"Dairy {i}", "price": 10 + i} for i in range(100)]
    dairy_page_2 = [{"id": "d100", "title": "Dairy 100", "price": 5}, {"id": "shared", "title": "Shared", "price": 1}]

    def products(request: httpx.Request) -> httpx.Response:
        category = request.url.params["category"]
        offset = int(request.url.params["offset"])
        assert category != "spetsialni-propozytsii-5189"
        if category == "dairy":
            items = dairy_page_1 if offset == 0 else dairy_page_2
            return httpx.Response(200, json={"items": items, "total": 102})
        return httpx.Response(200, json={"items": [{"id": "shared", "title": "Shared", "price": 1}, {"id": "b1", "title": "Loaf", "price": 30}], "total": 2})

    respx.get(f"{BASE}/products").mock(side_effect=products)
    source = make_source("silpo-test", recipe={"kind": "custom", "custom": "openua.connectors.silpo:fetch_prices", "url": BASE, "key": ["id"]})
    result = await fetch_source(source, http, settings)
    ids = [r["id"] for r in result.records]
    assert len(ids) == len(set(ids)) == 103  # 102 dairy + b1; "shared" counted once
    assert result.meta["categories"] == 2
    assert {r["category"] for r in result.records} == {"dairy", "bread"}


async def test_silpo_prices_rejects_non_branch_url(http: Http, settings: Settings) -> None:
    source = make_source("silpo-bad", recipe={"kind": "custom", "custom": "openua.connectors.silpo:fetch_prices", "url": "https://example.test/x"})
    with pytest.raises(RecipeError, match="branches"):
        await fetch_source(source, http, settings)


async def test_mcp_recipe_runs_setup_call_without_recording(http: Http, settings: Settings) -> None:
    server = Path(__file__).with_name("fake_mcp_server.py")
    source = make_source(
        "fake-mcp",
        recipe={
            "kind": "mcp",
            "key": ["id"],
            "mcp": {
                "command": sys.executable,
                "args": [str(server)],
                "calls": [
                    {"tool": "choose_store", "arguments": {"city": "Kyiv"}, "record": False},
                    {"tool": "get_price", "arguments": {"slug": "milk"}, "label": "milk"},
                    {"tool": "get_price", "arguments": {"slug": "bread"}, "label": "bread"},
                ],
            },
        },
    )
    result = await fetch_source(source, http, settings)
    assert [(r["id"], r["store"], r["price"], r["_call"]) for r in result.records] == [
        ("milk", "Kyiv", 10.5, "milk"),
        ("bread", "Kyiv", 20.0, "bread"),
    ]


def _granica_answer(truck: str, car: str, bus: str) -> str:
    fields = {"czas_osobowe_wyjazd": car, "czas_ciezarowe_wyjazd": truck, "czas_osobowe_wjazd": "-",
              "czas_ciezarowe_wjazd": "-", "czas_autokary_wyjazd": bus, "czas_autokary_wjazd": "-"}
    return "<dane_out_wszystko>" + "".join(f'<{k} xsi:type="xsd:string">{v}</{k}>' for k, v in fields.items()) + "</dane_out_wszystko>"


def test_a_border_reading_leaves_out_what_is_not_known() -> None:
    assert parse_reading(_granica_answer("45", "", "0")) == {"truck_hours": 45.0, "bus_hours": 0.0}
    assert parse_reading(_granica_answer("-", "1,5", "")) == {"car_hours": 1.5}


@respx.mock
async def test_border_waits_take_the_newest_reading_of_every_crossing(http: Http, settings: Settings) -> None:
    asked: list[tuple[str, str, str]] = []

    def answer(request: httpx.Request) -> httpx.Response:
        body = request.content.decode()
        crossing, day, hour = (re.search(f"<{tag}>([^<]*)<", body)[1] for tag in ("jednostka", "dzien", "godzina"))
        asked.append((crossing, day, hour))
        if crossing == "zosin":
            return httpx.Response(200, text=_granica_answer("", "", ""))  # closed: never a reading
        if hour == "01":  # the night's reading is not in yet
            return httpx.Response(200, text=_granica_answer("", "", ""))
        return httpx.Response(200, text=_granica_answer("16", "0", "1"))

    url = "https://granica.example/soap"
    respx.post(url).mock(side_effect=answer)
    source = make_source("granica-test", recipe={"kind": "custom", "custom": "openua.connectors.granica:fetch_waits", "url": url, "key": ["id"]})
    just_after_midnight = dt.datetime(2026, 12, 25, 0, 30, tzinfo=dt.UTC)  # 01:30 in Poland
    result = await fetch_waits(source, http, settings, now=just_after_midnight)

    assert {r["id"] for r in result.records} == set(CROSSINGS) - {"zosin"}
    assert result.meta == {"without_a_reading": 1}
    korczowa = next(r for r in result.records if r["id"] == "korczowa")
    assert korczowa["truck_hours"] == 16.0 and korczowa["car_hours"] == 0.0 and korczowa["bus_hours"] == 1.0
    assert (korczowa["date"], korczowa["hour"]) == ("2026-12-24", 22)  # the reading before midnight, dated the day before
    assert ("korczowa", "25", "01") in asked and ("korczowa", "24", "22") in asked


@respx.mock
async def test_border_waits_with_no_reading_at_all_is_an_error(http: Http, settings: Settings) -> None:
    url = "https://granica.example/soap"
    respx.post(url).mock(return_value=httpx.Response(200, text=_granica_answer("", "-", "")))
    source = make_source("granica-test", recipe={"kind": "custom", "custom": "openua.connectors.granica:fetch_waits", "url": url, "key": ["id"]})
    with pytest.raises(RecipeError, match="no crossing has a reading"):
        await fetch_waits(source, http, settings)
