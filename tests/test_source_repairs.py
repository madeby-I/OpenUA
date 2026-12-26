"""Sources whose publisher changed something: each catalog recipe reads a small recorded piece of the new answer.

The samples in ``tests/fixtures/sources`` are cut from the publishers' real files (December 2026).
"""

from __future__ import annotations

import io
import json
from pathlib import Path
from typing import Any

import httpx
import pytest
import respx
from openpyxl import Workbook

from openua.catalog import Source, load_catalog
from openua.config import Settings
from openua.http import Http
from openua.recipes import RecipeError, fetch_source
from openua.recipes.form_reports import newest_report

ROOT = Path(__file__).parents[1]
SAMPLES = Path(__file__).parent / "fixtures" / "sources"
SOURCES = {source.id: source for source in load_catalog(ROOT / "catalog")}


def sample(name: str) -> bytes:
    return (SAMPLES / name).read_bytes()


@pytest.fixture
def http() -> Http:
    return Http(timeout=5.0, user_agent="test", retries=0, min_interval=0, host_intervals={})


def ckan_dataset(source: Source, file_name: str, file_format: str, content: bytes) -> None:
    """The portal answers with one dataset card and its file."""
    base = source.recipe.ckan.get("base_url", "https://data.gov.ua")
    url = f"{base}/download/{file_name}"
    card = {"success": True, "result": {"title": "t", "resources": [{"id": "r", "name": file_name, "format": file_format, "url": url}]}}
    respx.get(f"{base}/api/3/action/package_search").mock(return_value=httpx.Response(200, json={"success": False}))
    respx.get(f"{base}/api/3/action/package_show").mock(return_value=httpx.Response(200, json=card))
    respx.get(url).mock(return_value=httpx.Response(200, content=content))


# ------------------------------------------------------------------ the Prosecutor General's forms
@respx.mock
async def test_the_crime_report_is_read_from_the_file_with_every_month(http: Http, settings: Settings) -> None:
    source = SOURCES["ogp-form1-criminal-offences-national"]
    ckan_dataset(source, "forma_1.json", "JSON", sample("ogp-forma-1.json"))
    rows = (await fetch_source(source, http, settings)).records
    assert {row["period"] for row in rows} == {"2026-11"}
    total = next(row for row in rows if row["subtable"] == "1")
    assert (total["level1"], total["value"]) == ("Усього кримінальних правопорушень", 529214)
    fraud = next(row for row in rows if row.get("level2") == "Шахрайство, ст. 190")
    assert (fraud["value"], fraud["tableCode"], fraud["row_num"]) == (37757, "1", "44")
    assert len({tuple(row[field] for field in source.recipe.key) for row in rows}) == len(rows)


def test_the_newest_report_wins_whatever_the_order() -> None:
    payload = json.loads(sample("ogp-forma-1.json"))
    payload["reports"].reverse()
    assert {row["period"] for row in newest_report(payload, "x")} == {"2026-11"}


@pytest.mark.parametrize("payload", [{"observations": [{"value": 1}]}, [], {"cells": [{"id": 0}], "reports": [{"values": {"0": 1}}]}])
def test_another_shape_is_an_error_not_an_empty_table(payload: Any) -> None:
    with pytest.raises(RecipeError):
        newest_report(payload, "x")


@respx.mock
async def test_a_workbook_the_portal_lists_as_csv_is_read_as_a_workbook(http: Http, settings: Settings) -> None:
    source = SOURCES["sumy-oblast-prosecutor-form1-offences"]
    book = Workbook()
    sheet = book.active
    sheet.title = "1"
    for _ in range(5):
        sheet.append(["title"])
    sheet.append(["А", None, "Б", 1, 2])
    sheet.append(["Усього кримінальних правопорушень", None, 1, 24750, 3679])
    content = io.BytesIO()
    book.save(content)
    ckan_dataset(source, "-1-2026.xlsx", "CSV", content.getvalue())
    rows = (await fetch_source(source, http, settings)).records
    assert [(row["label_1"], row["registered"], row["suspicion_served"]) for row in rows] == [("Усього кримінальних правопорушень", 24750, 3679)]


# ------------------------------------------------------------------ Kyiv's GIS server moved (December 2026)
GONE_HOST = "gisserver.kyivcity.gov.ua"
NEW_SERVER = "https://gis.kyivcity.gov.ua/server/rest/services/"
KYIV_MOVED = [
    "kyiv-trade-spots-vacant", "kyiv-trade-spots-leased", "kyiv-invincibility-points", "kyiv-parking-lots",
    "kyiv-heritage-sites", "kmda-kyiv-transit-stops", "kmda-kyiv-marshrutka-route-stops", "kmda-kyiv-metro-stations",
    "kmda-kyiv-metro-station-hours", "kmda-kyiv-metro-first-last-trains", "kmda-kyiv-metro-headways",
    "kmda-kyiv-city-express-timetable",
]
# Not on the new server yet; the city's portal still links the old address (2026-12-26).
KYIV_NOT_REPUBLISHED = {"kyiv-road-closures", "kyiv-schools-map", "kyiv-school-catchment-zones", "kmda-kyiv-tourist-routes"}


@pytest.mark.parametrize("source_id", KYIV_MOVED)
def test_a_moved_kyiv_layer_is_read_from_the_new_server(source_id: str) -> None:
    source = SOURCES[source_id]
    assert source.recipe.url.startswith(NEW_SERVER) and source.recipe.url.endswith("/query")
    assert GONE_HOST not in (source.docs_url or "") + (source.website or "")


def test_only_the_layers_the_city_has_not_republished_keep_the_old_address() -> None:
    assert {sid for sid, source in SOURCES.items() if GONE_HOST in (source.recipe.url or "")} == KYIV_NOT_REPUBLISHED


@respx.mock
async def test_the_vacant_trade_spots_are_read_from_the_new_layer(http: Http, settings: Settings) -> None:
    source = SOURCES["kyiv-trade-spots-vacant"]
    respx.get(url__startswith=source.recipe.url).mock(return_value=httpx.Response(200, content=sample("kyiv-gis-trade-spots-vacant.geojson")))
    rows = (await fetch_source(source, http, settings)).records
    assert (rows[0]["id_object"], rows[0]["type_object"], rows[0]["status_object"]) == ("ОБ-П-000107", "Поштомат", "Вільно")
    assert len(rows) == 2 and all(row["_lon"] and row["_lat"] for row in rows)


@respx.mock
async def test_metro_station_hours_come_from_their_new_table_number(http: Http, settings: Settings) -> None:
    source = SOURCES["kmda-kyiv-metro-station-hours"]
    assert source.recipe.url.endswith("/transport_public/MapServer/21/query")
    respx.get(url__startswith=source.recipe.url).mock(return_value=httpx.Response(200, content=sample("kyiv-gis-metro-station-hours.json")))
    rows = (await fetch_source(source, http, settings)).records
    assert set(source.sample_fields) <= set(rows[0])
    assert (rows[0]["name"], rows[0]["open_max"], rows[0]["close_min"]) == ("Героїв Дніпра", "05:25", "23:22")


# ------------------------------------------------------------------ IODA: at most 20 entities for a window over 28 days
@respx.mock
async def test_oblast_outages_are_asked_for_in_groups_of_at_most_twenty_regions(http: Http, settings: Settings) -> None:
    source = SOURCES["ioda-ukraine-oblast-outage-events"]
    asked: list[list[str]] = []

    def answer(request: httpx.Request) -> httpx.Response:
        codes = request.url.params["entityCode"].split(",")
        asked.append(codes)
        assert "relatedTo" not in request.url.params and len(codes) <= 20
        event = {"location": f"region/{codes[0]}", "datasource": "bgp", "method": "median", "start": 1767229500, "duration": 60, "score": 1.0}
        return httpx.Response(200, json={"data": [event] if request.url.params["page"] == "0" else []})

    respx.get(source.recipe.url).mock(side_effect=answer)
    rows = (await fetch_source(source, http, settings)).records
    regions = {code for group in asked for code in group}
    assert regions == {str(code) for code in range(4353, 4380)}
    assert [(row["location"], row["region_group"]) for row in rows] == [("region/4353", "4353-4372"), ("region/4373", "4373-4379")]


# ------------------------------------------------------------------ publishers that answer only from Ukraine
@pytest.mark.parametrize(
    "source_id", ["work-ua-salary-by-sector", "ternopil-temporary-structures", "wog-fuel-stations", "wog-station-fuel-prices"]
)
def test_a_source_that_answers_only_from_ukraine_says_so_and_is_still_tried(source_id: str) -> None:
    source = SOURCES[source_id]
    assert source.status == "geo-blocked" and "Answers only from Ukraine" in (source.notes or "")
    assert source.fetchability()[0]


# ------------------------------------------------------------------ fewer rows is the truth, not a broken pull
VEHICLE_FEEDS = ["lvivavtodor-api-vehicles-centre", "easyway-chernivtsi-vehicle-positions", "easyway-rivne-vehicle-positions",
                 "easyway-kamianske-vehicle-positions"]
ARCGIS_SOURCES = sorted(i for i, s in SOURCES.items() if "/rest/services/" in s.recipe.url)


@pytest.mark.parametrize("source_id", VEHICLE_FEEDS)
def test_vehicles_at_night_may_shrink(source_id: str) -> None:
    from openua.guard import PreviousPull, hold_reason

    source = SOURCES[source_id]
    assert source.volatile
    assert hold_reason([{"id": 1, "route_name": "3"}], PreviousPull(count=40, page_columns={"route_name"}), source.volatile) is None


@pytest.mark.parametrize("source_id", VEHICLE_FEEDS)
@respx.mock
async def test_a_vehicle_feed_that_answers_an_error_keeps_its_vehicles(source_id: str, http: Http, settings: Settings) -> None:
    from openua.guard import PreviousPull, hold_reason

    source = SOURCES[source_id]
    respx.route().mock(return_value=httpx.Response(200, json={"error": "Server error"}))
    records = (await fetch_source(source, http, settings)).records
    previous = PreviousPull(count=40, page_columns={"route_name", "route", "id"})
    assert hold_reason(records, previous, source.volatile)


def test_upcoming_fairs_are_not_volatile_so_an_empty_answer_never_empties_the_prices_page() -> None:
    from openua.guard import PreviousPull, hold_reason

    source = SOURCES["kyiv-fair-trade-zones-upcoming"]
    assert not source.volatile
    assert hold_reason([], PreviousPull(count=685), source.volatile)


def test_every_kyiv_gis_layer_is_found_by_the_error_check() -> None:
    assert len(ARCGIS_SOURCES) >= 18 and "kyiv-fair-trade-zones-upcoming" in ARCGIS_SOURCES


@pytest.mark.parametrize("source_id", ARCGIS_SOURCES)
@respx.mock
async def test_an_arcgis_error_sent_as_http_200_is_a_failed_pull(source_id: str, http: Http, settings: Settings) -> None:
    source = SOURCES[source_id]
    error = {"error": {"code": 500, "message": "Unable to complete operation.", "details": []}}
    respx.get(url__startswith=source.recipe.url).mock(return_value=httpx.Response(200, json=error))
    with pytest.raises(RecipeError, match="Unable to complete operation"):
        await fetch_source(source, http, settings)


def test_a_table_the_statistics_service_withdrew_is_no_longer_asked_for() -> None:
    source = SOURCES["ukrstat-sdmx-air-pollutant-ghg-emissions"]
    assert source.fetchability() == (False, "disabled in catalog")
    assert "DF_ACCOUNT_OF_EMISSIONS_INTO_ATMOSPHERIC_AIR" in (source.notes or "")


# ------------------------------------------------------------------ refused for every client, from Ukraine too
def test_sources_that_refuse_every_client_are_switched_off_with_a_reason() -> None:
    from openua.policy import Policy

    policy = Policy.load(ROOT / "catalog")
    for source_id in ["dpsu-border-checkpoints", "president-ua-news-rss", "dream-reconstruction-projects", "ukrforest-felling-tickets-latest"]:
        assert policy.off_reason(source_id) == "refused"
        spec = policy.spec(source_id)
        assert spec is not None and spec.reason is not None
        assert spec.reason.uk and spec.reason.en and spec.note


# ------------------------------------------------------------------ each crime figure carries its own form's month
def test_the_at_companies_figure_carries_the_month_of_form_5_not_form_1() -> None:
    import duckdb

    page = next(v for v in json.loads((ROOT / "views" / "100-security.json").read_text(encoding="utf-8"))["views"]
                if v["id"] == "security-crime")
    con = duckdb.connect()
    columns = "tableCode VARCHAR, metricCode VARCHAR, level1 VARCHAR, level2 VARCHAR, level3 VARCHAR, subtable_name VARCHAR, value BIGINT, period VARCHAR"
    for table, period, rows in [
        ("t_ogp_form1_criminal_offences_national", "2026-11",
         [("Усього кримінальних правопорушень", None, None, "Розділ VI. Кримінальні правопорушення проти власності", 65561),
          ("Усього кримінальних правопорушень", None, None, "", 529214)]),
        ("t_ogp_form5_offences_at_enterprises_by_kved", "2026-06",
         [("Усього", None, None, "", 15000), ("Державне управління й оборона", None, None, "", 1000), ("Торгівля", None, None, "", 9000)]),
    ]:
        con.execute(f"CREATE TABLE {table} ({columns})")
        con.executemany(f"INSERT INTO {table} VALUES ('1', 'm1', ?, ?, ?, ?, ?, '{period}')", rows)

    def figures(block: dict[str, Any]) -> dict[str, Any]:
        cursor = con.execute(block["sql"])
        return dict(zip([d[0] for d in cursor.description], cursor.fetchone()))

    months = {}
    for block in page["blocks"]:
        if block["type"] == "stats":
            row = figures(block)
            months |= {field["key"]: (row[field["key"]], row[block["as_of"]]) for field in block["fields"]}
    assert months["at_companies"] == (14000, "2026-06")
    assert months["property"] == (65561, "2026-11")


# ------------------------------------------------------------------ IODA's window is pinned, so its words name the day
IODA_FROM = "1767225600"  # 2026-01-01: from then on, "this year" would also count 2026 in 2027
RELATIVE_YEAR = ("this year", "year to date", "з початку року", "цього року")


def test_ioda_wording_names_the_first_day_it_is_asked_from() -> None:
    ioda = [s for sid, s in SOURCES.items() if sid.startswith("ioda-")]
    pinned = [s for s in ioda if IODA_FROM in json.dumps(s.recipe.model_dump())]
    assert len(pinned) == len(ioda) == 5
    wrong = []
    for source in pinned:
        words = json.dumps({k: v for k, v in source.model_dump().items() if k != "notes"}, ensure_ascii=False).lower()
        wrong += [f"{source.id}: {w}" for w in RELATIVE_YEAR if w in words]
    assert wrong == []
    page = next(v for v in json.loads((ROOT / "views" / "150-regions.json").read_text(encoding="utf-8"))["views"]
                if v["id"] == "regions-outages")
    said = [page["headline"]["caption"]] + [b["note"] for b in page["blocks"] if b.get("note")] + [
        f["label"] for b in page["blocks"] for f in b["fields"] if "1" in f["label"]["en"]]
    since = [s for s in said if "since" in s["en"].lower()]
    assert since and all("1 January 2026" in s["en"] and "1 січня 2026" in s["uk"] for s in since), since
