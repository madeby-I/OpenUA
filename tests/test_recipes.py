from __future__ import annotations

import io
import zipfile

import httpx
import pytest
import respx

from openua.config import Settings
from openua.http import Http
from openua.recipes import RecipeError, fetch_source
from openua.recipes.common import apply_transform, extract_records, fill_template
from openua.recipes.feeds import geojson_records, parse_feed
from openua.recipes.html import scrape
from openua.recipes.tabular import parse_csv, parse_xlsx

from .conftest import make_source


@pytest.fixture
def http() -> Http:
    return Http(timeout=5.0, user_agent="test", retries=0, min_interval=0)


@respx.mock
async def test_page_pagination_retries_one_transient_empty_page(http: Http, settings: Settings) -> None:
    route = respx.get("https://example.test/list", params={"page": "2"})
    route.side_effect = [httpx.Response(200, json={"items": []}), httpx.Response(200, json={"items": [{"id": 2}]})]
    respx.get("https://example.test/list", params={"page": "1"}).mock(return_value=httpx.Response(200, json={"items": [{"id": 1}]}))
    respx.get("https://example.test/list", params={"page": "3"}).mock(return_value=httpx.Response(200, json={"items": []}))
    source = make_source(
        "flaky",
        recipe={"kind": "http_json", "url": "https://example.test/list", "records_path": "items", "key": ["id"],
                "pagination": {"type": "page", "param": "page", "max_pages": 5}},
    )
    result = await fetch_source(source, http, settings)
    assert [r["id"] for r in result.records] == [1, 2]


@respx.mock
async def test_page_pagination_in_a_post_body_stops_at_a_short_page(http: Http, settings: Settings) -> None:
    # Prozorro.Sale takes the page in the JSON body and gives at most 100 per page: 138 open lots are two pages
    import json

    asked: list[dict] = []

    def answer(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        asked.append(body)
        start = (body["page"] - 1) * 100
        return httpx.Response(200, json={"payload": [{"_id": i} for i in range(start, min(start + 100, 138))]})

    respx.post("https://example.test/search").mock(side_effect=answer)
    source = make_source(
        "lots",
        recipe={"kind": "http_json", "url": "https://example.test/search", "method": "POST", "records_path": "payload",
                "key": ["_id"], "body": {"limit": 100, "page": 1, "filters": []}, "max_records": 1000,
                "pagination": {"type": "page", "param": "page", "in": "body", "size": 100, "max_pages": 10}},
    )
    result = await fetch_source(source, http, settings)
    assert len(result.records) == 138
    assert [b["page"] for b in asked] == [1, 2]  # no third request for an empty page
    assert all(b["filters"] == [] and b["limit"] == 100 for b in asked)


@respx.mock
async def test_page_pagination_that_hits_its_page_cap_says_the_list_is_cut(
    http: Http, settings: Settings, caplog: pytest.LogCaptureFixture
) -> None:
    # TED pages 250 notices at a time; if the hard cap of pages is reached on a full page, more are left over,
    # and a count over the table would stop there again without anyone noticing
    import json

    def answer(request: httpx.Request) -> httpx.Response:
        page = json.loads(request.content)["page"]
        return httpx.Response(200, json={"notices": [{"id": f"{page}-{i}"} for i in range(250)]})

    respx.post("https://example.test/notices").mock(side_effect=answer)
    source = make_source(
        "notices",
        recipe={"kind": "http_json", "url": "https://example.test/notices", "method": "POST", "records_path": "notices",
                "key": ["id"], "body": {"query": "x", "limit": 250, "page": 1}, "max_records": 3000,
                "pagination": {"type": "page", "param": "page", "in": "body", "size": 250, "max_pages": 2}},
    )
    with caplog.at_level("INFO", logger="openua.recipes.http_json"):
        result = await fetch_source(source, http, settings)
    assert len(result.records) == 500
    assert result.meta["cut"] is True
    assert "notices: stopped at 2 pages" in caplog.text


@respx.mock
async def test_page_pagination_that_reaches_a_short_page_is_whole(http: Http, settings: Settings) -> None:
    respx.post("https://example.test/notices").mock(
        return_value=httpx.Response(200, json={"notices": [{"id": 1}, {"id": 2}]}))
    source = make_source(
        "notices",
        recipe={"kind": "http_json", "url": "https://example.test/notices", "method": "POST", "records_path": "notices",
                "key": ["id"], "body": {"limit": 250, "page": 1}, "max_records": 3000,
                "pagination": {"type": "page", "param": "page", "in": "body", "size": 250, "max_pages": 12}},
    )
    result = await fetch_source(source, http, settings)
    assert len(result.records) == 2 and result.meta["pages"] == 1 and result.meta["cut"] is False


async def test_host_pacing_spaces_request_starts() -> None:
    import time

    paced = Http(min_interval=0.2, host_intervals={})
    started = time.monotonic()
    for _ in range(3):
        await paced._pace("https://a.test/x")
    assert time.monotonic() - started >= 0.39
    other = time.monotonic()
    await paced._pace("https://b.test/x")
    assert time.monotonic() - other < 0.05  # different host is not throttled


def test_extract_records_paths() -> None:
    payload = {"data": {"items": [{"id": 1}, 2]}, "map": {"a": {"x": 1}, "b": {"x": 2}}, "one": {"id": 9}}
    assert extract_records(payload, "data.items") == [{"id": 1}, {"value": 2}]
    assert extract_records(payload, "map.*") == [{"_key": "a", "x": 1}, {"_key": "b", "x": 2}]
    assert extract_records(payload, "one") == [{"id": 9}]
    assert extract_records(payload, "missing.path") == []
    assert extract_records([{"id": 1}], "") == [{"id": 1}]


def test_a_wrapper_that_comes_and_goes() -> None:
    wrapped = {"hydra:totalItems": 1, "hydra:member": [{"id": 1}]}
    assert extract_records(wrapped, "hydra:member?") == extract_records([{"id": 1}], "hydra:member?") == [{"id": 1}]
    assert extract_records([], "hydra:member?") == extract_records({"hydra:member": []}, "hydra:member?") == []


def test_an_error_object_in_place_of_the_wrapper_is_an_error() -> None:
    """Lviv's outages are volatile: an empty answer empties the page. An error object must not read as "none off"."""
    with pytest.raises(RecipeError, match=r"no hydra:member .*detail, status"):
        extract_records({"status": 503, "detail": "Service Unavailable"}, "hydra:member?")


def test_an_error_answer_in_a_list_is_not_data() -> None:
    """The World Bank answers [page, rows]; its errors are lists too, and must not replace the rows we have."""
    assert extract_records([{"page": 1, "total": 1}, [{"value": 5}]], "1") == [{"value": 5}]
    assert extract_records([{"message": [{"id": "120", "value": "Invalid value"}]}], "1") == []
    assert extract_records([{"page": 0, "pages": 0, "total": 0}, None], "1") == []


def test_apply_transform_and_template() -> None:
    records = [{"a": 1, "b": {"c": 2}, "drop_me": 0}]
    out = apply_transform(records, {"flatten": True, "drop": ["drop_me"], "rename": {"b.c": "bc"}, "add": {"src": "x"}})
    assert out == [{"a": 1, "bc": 2, "src": "x"}]
    assert fill_template("https://h/{id}/{meta.k}", {"id": 5, "meta": {"k": "v"}}) == "https://h/5/v"
    with pytest.raises(RecipeError):
        fill_template("{missing}", {})


def test_transform_cut_removes_plates_and_vins_but_keeps_the_car() -> None:
    cut = {"title": [
        r",?\s*(номер державної реєстрації|державний номер|реєстраційний номер)[\s:]*[A-ZА-ЯІЇЄ]{2}\s?\d{4}\s?[A-ZА-ЯІЇЄ]{2}",
        r",?\s*(номер кузова|кузов)[\s:]*[A-ZА-ЯІЇЄ0-9]{17}",
    ]}
    records = [{"title": "Автомобіль TOYOTA CAMRY, 2016, номер державної реєстрації  АА 0000 АА, номер кузова: XXXXXXXXXXXXXXXXX", "price": "1"}]
    assert apply_transform(records, {"cut": cut}) == [{"title": "Автомобіль TOYOTA CAMRY, 2016", "price": "1"}]
    assert apply_transform([{"title": None}], {"cut": cut}) == [{"title": None}]
    with pytest.raises(RecipeError, match="cut"):
        apply_transform(records, {"cut": {"title": ["("]}})


def test_transform_lookup_adds_fields_named_by_a_value() -> None:
    cities = {"cityId": {"1": {"city": "Київ", "city_en": "Kyiv"}, "115": {"city": "Одеса", "city_en": "Odesa"}}}
    records = [{"cityId": 115, "median": 9000}, {"cityId": 1}, {"cityId": 999}, {"other": 1}]
    out = apply_transform(records, {"lookup": cities})
    assert out == [
        {"cityId": 115, "median": 9000, "city": "Одеса", "city_en": "Odesa"},
        {"cityId": 1, "city": "Київ", "city_en": "Kyiv"},
        {"cityId": 999},  # an unknown value adds nothing
        {"other": 1},
    ]
    assert records[0] == {"cityId": 115, "median": 9000}  # the input is not changed
    renamed = apply_transform([{"id": 1}], {"rename": {"id": "cityId"}, "lookup": cities})
    assert renamed == [{"cityId": 1, "city": "Київ", "city_en": "Kyiv"}]  # looks up the renamed field
    with pytest.raises(RecipeError, match="lookup"):
        apply_transform(records, {"lookup": {"cityId": {"1": "Київ"}}})


@respx.mock
async def test_http_json_with_pagination_and_expand(http: Http, settings: Settings) -> None:
    respx.get("https://example.test/list", params={"page": "1"}).mock(return_value=httpx.Response(200, json={"items": [{"id": 1}, {"id": 2}]}))
    respx.get("https://example.test/list", params={"page": "2"}).mock(return_value=httpx.Response(200, json={"items": [{"id": 3}]}))
    respx.get("https://example.test/list", params={"page": "3"}).mock(return_value=httpx.Response(200, json={"items": []}))
    for i in (1, 2, 3):
        respx.get(f"https://example.test/item/{i}").mock(return_value=httpx.Response(200, json={"data": {"id": i, "name": f"n{i}"}}))
    source = make_source(
        "paged",
        recipe={
            "kind": "http_json",
            "url": "https://example.test/list",
            "records_path": "items",
            "key": ["id"],
            "pagination": {"type": "page", "param": "page", "max_pages": 5},
            "expand": {"url": "https://example.test/item/{id}", "records_path": "data", "max": 10},
        },
    )
    result = await fetch_source(source, http, settings)
    assert [r["name"] for r in result.records] == ["n1", "n2", "n3"]
    assert result.meta["pages"] == 3


@respx.mock
async def test_http_json_next_url_and_auth_header(http: Http, settings: Settings, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("OPENUA_TEST_KEY", "secret")
    first = respx.get("https://example.test/t").mock(
        return_value=httpx.Response(200, json={"data": [{"id": "a"}], "next_page": {"uri": "https://example.test/t2"}})
    )
    respx.get("https://example.test/t2").mock(return_value=httpx.Response(200, json={"data": [{"id": "b"}], "next_page": {"uri": "https://example.test/t2"}}))
    source = make_source(
        "nexturl",
        auth={"type": "free-key", "env": "OPENUA_TEST_KEY", "header": "Authorization", "prefix": "Bearer "},
        recipe={"kind": "http_json", "url": "https://example.test/t", "records_path": "data", "key": ["id"], "pagination": {"type": "next_url", "path": "next_page.uri", "max_pages": 5}},
    )
    result = await fetch_source(source, http, settings)
    assert [r["id"] for r in result.records] == ["a", "b"]
    assert first.calls[0].request.headers["Authorization"] == "Bearer secret"


@respx.mock
async def test_http_error_becomes_recipe_error(http: Http, settings: Settings) -> None:
    respx.get("https://example.test/a.json").mock(return_value=httpx.Response(503, text="down"))
    with pytest.raises(RecipeError, match="HTTP 503"):
        await fetch_source(make_source(), http, settings)


@respx.mock
async def test_record_cap_is_applied(http: Http, settings: Settings) -> None:
    respx.get("https://example.test/a.json").mock(return_value=httpx.Response(200, json=[{"id": i} for i in range(50)]))
    source = make_source(recipe={"kind": "http_json", "url": "https://example.test/a.json", "key": ["id"], "max_records": 7})
    result = await fetch_source(source, http, settings)
    assert len(result.records) == 7


def test_parse_csv_sniffs_delimiter_and_cp1251() -> None:
    text = "Назва;Ціна\nХліб;25,5\nМолоко;40\n".encode("cp1251")
    rows = parse_csv(text)
    assert rows == [{"Назва": "Хліб", "Ціна": "25,5"}, {"Назва": "Молоко", "Ціна": "40"}]
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr("readme.txt", "ignore")
        archive.writestr("data.csv", "a,b\n1,2\n")
    assert parse_csv(buffer.getvalue()) == [{"a": "1", "b": "2"}]
    assert parse_csv(b"a,a,\n1,2,3\n") == [{"a": "1", "a_2": "2", "col_3": "3"}]


def test_parse_xlsx() -> None:
    from openpyxl import Workbook

    workbook = Workbook()
    sheet = workbook.active
    sheet.append(["title", "n"])
    sheet.append(["x", 1])
    sheet.append([None, None])
    sheet.append(["y", 2])
    buffer = io.BytesIO()
    workbook.save(buffer)
    assert parse_xlsx(buffer.getvalue()) == [{"title": "x", "n": 1}, {"title": "y", "n": 2}]


def test_parse_feed() -> None:
    feed = b"""<?xml version="1.0"?><rss version="2.0"><channel><title>T</title>
    <item><title>A &amp; B</title><link>https://x/1</link><guid>g1</guid><pubDate>Wed, 24 Sep 2026 10:00:00 +0000</pubDate>
    <description>&lt;p&gt;Hello&lt;/p&gt; world</description></item></channel></rss>"""
    records, meta = parse_feed(feed)
    assert meta["feed_title"] == "T"
    assert records[0]["id"] == "g1" and records[0]["title"] == "A & B"
    assert records[0]["summary"] == "Hello world"
    assert records[0]["published_at"] == "2026-09-24T10:00:00Z"


def test_geojson_records() -> None:
    payload = {"map": {"features": [
        {"type": "Feature", "properties": {"name": "p"}, "geometry": {"type": "Point", "coordinates": [30.5, 50.4]}},
        {"type": "Feature", "properties": {"name": "poly"}, "geometry": {"type": "Polygon", "coordinates": [[[0, 0], [2, 0], [2, 2], [0, 2]]]}},
    ]}}
    records = geojson_records(payload, "map.features")
    assert records[0]["_lon"] == 30.5 and records[0]["_lat"] == 50.4
    assert records[1]["_lon"] == 1.0 and records[1]["_geometry_type"] == "Polygon"


def test_scrape_table_and_fields() -> None:
    html = """<table><tr><th>Name</th><th>Price</th></tr><tr><td>Bread</td><td>25</td></tr><tr><td>Milk</td><td>40</td></tr></table>
    <ul><li class="p"><a href="/x">X</a><span>1</span></li></ul>"""
    assert scrape(html, {"rows": "table tr"}) == [{"Name": "Bread", "Price": "25"}, {"Name": "Milk", "Price": "40"}]
    fields = {"rows": "li.p", "fields": {"name": "a", "link": {"css": "a", "attr": "href"}, "n": "span"}}
    assert scrape(html, fields) == [{"name": "X", "link": "/x", "n": "1"}]
    with pytest.raises(RecipeError):
        scrape(html, {})


@respx.mock
async def test_each_runs_one_request_per_variant_and_labels_its_records(http: Http, settings: Settings) -> None:
    route = respx.post("https://example.test/search")
    route.side_effect = lambda request: httpx.Response(200, json={"total": 7 if b'"61-64"' in request.content else 3, "data": []})
    source = make_source(
        "per-region",
        recipe={"kind": "http_json", "method": "POST", "url": "https://example.test/search", "body": {"status": "open"},
                "each": [{"add": {"region": "kharkiv"}, "body": {"region": "61-64"}},
                         {"add": {"region": "lviv"}, "body": {"region": "79-82"}}]},
    )
    result = await fetch_source(source, http, settings)
    assert [(r["region"], r["total"]) for r in result.records] == [("kharkiv", 7), ("lviv", 3)]
    assert all(b'"status"' in call.request.content for call in route.calls)  # the shared body stays


@respx.mock
async def test_each_merges_params_into_the_shared_ones(http: Http, settings: Settings) -> None:
    respx.get("https://example.test/budget", params={"year": "2026", "code": "02"}).mock(return_value=httpx.Response(200, json=[{"v": 1}]))
    respx.get("https://example.test/budget", params={"year": "2026", "code": "26"}).mock(return_value=httpx.Response(200, json=[{"v": 2}]))
    source = make_source(
        "budgets",
        recipe={"kind": "http_json", "url": "https://example.test/budget", "params": {"year": "2026"},
                "each": [{"add": {"oblast": "vinnytsia"}, "params": {"code": "02"}}, {"add": {"oblast": "kyiv"}, "params": {"code": "26"}}]},
    )
    result = await fetch_source(source, http, settings)
    assert [(r["oblast"], r["v"]) for r in result.records] == [("vinnytsia", 1), ("kyiv", 2)]


def test_each_variant_must_say_what_it_adds() -> None:
    with pytest.raises(ValueError):
        make_source("bad", recipe={"kind": "http_json", "url": "https://example.test/x", "each": [{"params": {"a": "1"}}]})
