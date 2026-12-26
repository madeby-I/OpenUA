"""The false numbers and labels a check of the live site found on 25 Dec 2026, one test per finding.

Each test renders the real page (views/*.json) over the real catalog entry, with rows shaped like the
publisher's, so a page that says something untrue fails here before it reaches a visitor.
"""

from __future__ import annotations

import datetime as dt
import re
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from openua.catalog import Catalog
from openua.lake import Lake
from openua.recipes.html import scrape
from openua.views import ViewService

ROOT = Path(__file__).resolve().parents[1]
NOW = dt.datetime(2026, 12, 25, 21, 50)


@pytest.fixture(scope="module")
def catalog() -> Catalog:
    return Catalog.load(ROOT / "catalog")


@pytest.fixture
def page(tmp_path: Path, catalog: Catalog) -> Iterator[Any]:
    """page(view_id, {source_id: rows}) -> the page as the API sends it."""
    lake = Lake(tmp_path / "lake.duckdb", tmp_path / "snaps", policy=catalog.policy)

    def render(view_id: str, data: dict[str, list[dict[str, Any]]], checked: dt.datetime = NOW,
               states: dict[str, dict[str, Any]] | None = None) -> dict[str, Any]:
        for source_id, rows in data.items():
            source = catalog.get(source_id)
            assert source is not None, source_id
            lake.ingest(source, rows)
            lake.update_state(source_id, total_records=len(rows), last_success_at=checked,
                              **(states or {}).get(source_id, {}))
        service = ViewService(ROOT / "views", lake, lambda: catalog, cache_seconds=0)
        service.clock = lambda: NOW
        return service.view(view_id)

    yield render
    lake.close()


def block(view: dict[str, Any], title_en: str) -> dict[str, Any]:
    found = [b for b in view["blocks"] if (b["title"] or {}).get("en") == title_en]
    assert found, [(b["title"] or {}).get("en") for b in view["blocks"]]
    return found[0]


# ---------------------------------------------------------------------- 1: a fall shown as a rise
AUTORIA_ROWS = """<section class="fuel-mid-common">
<div class="t-row size13 grey h"><div class="t-cell">Пальне</div><div class="t-cell">Ціна, грн/л</div><div class="t-cell">Динаміка</div></div>
<div class="t-row"><div class="t-cell"><a href="#">A-95</a></div><div class="t-cell bold size18">74.19</div>
<div class="t-cell rise  red"><svg class="svg"></svg>0.40</div></div>
<div class="t-row"><div class="t-cell"><a href="#"> ДП </a></div><div class="t-cell bold size18">86.44</div>
<div class="t-cell rise  green"><svg class="svg"></svg>1.71</div></div>
<div class="t-row"><div class="t-cell"><a href="#">Газ</a></div><div class="t-cell bold size18">54.50</div>
<div class="t-cell rise "><svg class="svg"></svg>0.00</div></div>
</section>"""


def autoria_rows(catalog: Catalog) -> list[dict[str, Any]]:
    rows = scrape(AUTORIA_ROWS, catalog.get("autoria-fuel-prices-national").recipe.selectors)
    return [{**row, "fuel": row["fuel"].strip()} for row in rows]


def test_1_a_green_arrow_on_auto_ria_is_a_fall(page, catalog: Catalog) -> None:
    # auto.ria prints "1.71" for both directions; the green arrow is turned upside down by its own style.
    parcel = {"Cost": 90, **{k: "x" for k in catalog.get("novaposhta-delivery-price-kyiv-lviv").recipe.key if k != "Cost"}}
    view = page("transport-shipping-costs", {"autoria-fuel-prices-national": autoria_rows(catalog),
                                             "novaposhta-delivery-price-kyiv-lviv": [parcel]})
    stats = block(view, "What it costs today")["rows"][0]
    assert stats["diesel_change"] == -1.71


def test_1_the_source_page_keeps_the_sign_too(tmp_path: Path, catalog: Catalog) -> None:
    from openua.display import build_sql

    source = catalog.get("autoria-fuel-prices-national")
    lake = Lake(tmp_path / "s.duckdb", tmp_path / "snaps")
    try:
        lake.ingest(source, autoria_rows(catalog))
        sql, pairs = build_sql(source, source.display)
        result = lake.query(sql, limit=10)
        names = {alias: field.key for alias, field in pairs}
        rows = [{names.get(c, c): v for c, v in zip(result["columns"], row)} for row in result["rows"]]
        assert {r["fuel"]: r["change"] for r in rows} == {"Бензин А-95": 0.40, "Дизельне паливо": -1.71, "Автогаз": 0.0}
    finally:
        lake.close()


def test_1_rows_pulled_before_the_fix_keep_the_page_and_drop_only_the_unsigned_change(page, catalog: Catalog) -> None:
    # Until the source is pulled again its rows have no trend: the other prices stay, the change has no sign to show.
    old = [{k: v for k, v in row.items() if k != "trend"} for row in autoria_rows(catalog)]
    parcel = {"Cost": 90, **{k: "x" for k in catalog.get("novaposhta-delivery-price-kyiv-lviv").recipe.key if k != "Cost"}}
    view = page("transport-shipping-costs", {"autoria-fuel-prices-national": old,
                                             "novaposhta-delivery-price-kyiv-lviv": [parcel]})
    stats = block(view, "What it costs today")["rows"][0]
    assert stats["a95"] == 74.19 and stats["parcel"] == 90
    assert stats["diesel_change"] is None


# ---------------------------------------------------------------------- 2: an English label about another period
# English says some Ukrainian words with digits: these pairs mean the same thing.
SAME_PERIOD = {"52-week": "рік", "12 months": "рік", "24 h": "добу", "24/7": "цілодоб", "10-day": "декад", "group-3": "третьої"}


def label_pairs() -> Iterator[tuple[str, dict[str, str]]]:
    import json

    def walk(node: Any, where: str) -> Iterator[tuple[str, dict[str, str]]]:
        if isinstance(node, dict):
            if isinstance(node.get("uk"), str) and isinstance(node.get("en"), str):
                yield where, node
            for key, value in node.items():
                if key != "sql":
                    yield from walk(value, f"{where}/{key}")
        elif isinstance(node, list):
            for i, value in enumerate(node):
                yield from walk(value, f"{where}/{i}")

    for path in sorted((ROOT / "views").rglob("*.json")):
        yield from walk(json.loads(path.read_text(encoding="utf-8")), path.name)


def digits(text: str) -> list[str]:
    import re

    text = re.sub(r"(\d)[,\s\u00a0\u202f](\d{3})\b", r"\1\2", text)  # 1,000 and 1 000 are 1000
    return sorted(d for d in re.findall(r"\d+", text) if d != "1")  # "за 1 га" is "per ha"


def test_2_uk_and_en_labels_name_the_same_period_and_numbers() -> None:
    differ = []
    for where, text in label_pairs():
        en = text["en"]
        for phrase, word in SAME_PERIOD.items():
            if phrase in en and word in text["uk"].lower():
                en = en.replace(phrase, "")
        if digits(text["uk"]) != digits(en):
            differ.append(f"{where}: {text['uk']!r} / {text['en']!r}")
    assert differ == []


def test_2_the_outage_page_says_since_january_and_average_in_english(page) -> None:
    rows = [{"region_name": "Kiev City", "event_cnt": 40, "region_code": "a"},
            {"region_name": "Kharkiv", "event_cnt": 60, "region_code": "b"}]
    view = page("regions-outages", {"ioda-ukraine-oblast-outage-summary": rows})
    assert "1 January 2026" in view["headline"]["caption"]["en"]
    labels = {f["key"]: f["label"]["en"] for f in view["blocks"][0]["fields"]}
    assert labels["per_oblast"] == "Average per region"
    assert view["blocks"][0]["rows"][0]["per_oblast"] == 50


# ---------------------------------------------------------------------- 3: "0 people" where people are hidden
def test_3_people_the_policy_hides_are_not_counted_as_none(page) -> None:
    active = "123/2026 - active - 2036-01-01"
    common = {"sanctions": active, "countries": "ru", "first_seen": "2026-12-20T10:00:00"}
    rows = [{"id": "o1", "schema": "Company", "name": "ТОВ Приклад", **common},
            {"id": "p1", "schema": "Person", "name": "Іван Приклад", **common}]
    vessel = [{"id": "v1", "schema": "Vessel", "name": "Ship", **common}]
    view = page("business-sanctions", {"opensanctions-ua-nsdc": rows, "opensanctions-ua-war-sanctions": vessel,
                                       "opensanctions-ua-sfms-blacklist": vessel})
    stats = block(view, "Sanctions in numbers")
    assert stats["rows"][0]["orgs"] == 1
    shown = {f["key"]: stats["rows"][0].get(f["key"]) for f in stats["fields"]}
    assert "people" not in shown  # its zero only meant "hidden by the data policy"
    assert "people" in stats["note"]["en"].lower() and "люд" in stats["note"]["uk"].lower()


# ---------------------------------------------------------------------- 5: 44 million t of sunflower in 22.8 million t of elevators
def grain(product: str, indicator: str, value: float, period: str = "2026-M11") -> dict[str, Any]:
    return {"AGRICULTURAL_PRODUCT_TYPE": product, "INDICATOR": indicator, "OBS_VALUE": str(value), "FREQ": "M",
            "REGION": "UA00000000000000000", "TIME_PERIOD": period}


def test_5_a_stock_larger_than_every_elevator_is_not_shown(page) -> None:
    rows = [grain("_T", "APRO_GRAIN_SIMST_ENT_CP", 22803.8, "2025-M12")]
    for product, price, bought, stock in [("CORN", 7260.7, 1599662, 4345405), ("SEED_SUNFLOWER", 22338.2, 3122680, 44082136)]:
        rows += [grain(product, "APRI_GRAIN_PUR_AVRPRC", price), grain(product, "APRO_GRAIN_PUR_NR", bought),
                 grain(product, "APRO_GRAIN_AVA_ENT_NR", stock)]
    view = page("agro-elevators", {"ukrstat-grain-stocks-at-storage-enterprises": rows})
    table = {r["name"]: r for r in block(view, "Prices by crop and grade")["rows"]}
    assert table["CORN"]["stock"] == 4345.4  # thousand t, as published
    assert table["SEED_SUNFLOWER"]["stock"] is None and table["SEED_SUNFLOWER"]["bought"] == 3122.7


# ---------------------------------------------------------------------- 6: a count shown as money
COUNTED = re.compile(r"count\s*\((?:[^()]|\([^()]*\))*\)(?:\s*FILTER\s*\((?:[^()]|\([^()]*\))*\))?\s+AS\s+(\w+)", re.I)


def shown_values() -> Iterator[tuple[str, str, Any]]:
    from openua.views import load_hubs

    for hub in load_hubs(ROOT / "views"):
        for view in hub.views:
            if view.headline:
                yield f"{view.id} headline", view.headline.sql, view.headline.value
            for i, item in enumerate(view.blocks, 1):
                card = item.card
                extra = [f for f in ([card.value, card.badge, card.date, *card.meta] if card else []) if f]
                for field in [*item.fields, *extra]:
                    yield f"{view.id} block {i}", item.sql, field


def test_6_no_count_is_shown_as_money_or_a_percentage() -> None:
    wrong = [f"{where}: {field.key} as {field.format}" for where, sql, field in shown_values()
             if field.format in {"money", "percent"} and field.key in COUNTED.findall(sql)]
    assert wrong == []


PAGE_SIZE_KEYS = {"limit", "size", "per_page", "pageSize", "page_size", "rows", "$top", "top", "resultRecordCount"}
AGGREGATE_CALL = re.compile(r"\b(count|sum|avg|mean|median|quantile_cont|quantile_disc|quantile|mode)\s*\(", re.I)


def one_page_only(source: Any) -> int | None:
    """The page size of a JSON recipe that asks for one page and never pages: whatever it counts stops there."""
    from urllib.parse import parse_qsl, urlsplit

    recipe = source.recipe
    if recipe.kind != "http_json" or recipe.pagination:
        return None
    asked = {**dict(parse_qsl(urlsplit(recipe.url or "").query)), **(recipe.params or {}),
             **(recipe.body if isinstance(recipe.body, dict) else {})}
    sizes = [int(v) for k, v in asked.items() if k in PAGE_SIZE_KEYS and str(v).isdigit()]
    return sizes[0] if sizes else None


def aggregates(sql: str) -> list[str]:
    """Every count, sum, average, median or quantile in the SQL that sums up rows; a window (OVER) only ranks."""
    found = []
    for match in AGGREGATE_CALL.finditer(sql):
        depth, i = 1, match.end()
        while i < len(sql) and depth:
            depth += {"(": 1, ")": -1}.get(sql[i], 0)
            i += 1
        rest = sql[i:]
        if (more := re.match(r"\s*FILTER\s*\(", rest, re.I)):
            depth, j = 1, more.end()
            while j < len(rest) and depth:
                depth += {"(": 1, ")": -1}.get(rest[j], 0)
                j += 1
            rest = rest[j:]
        if not re.match(r"\s*OVER\b", rest, re.I):
            found.append(match.group(1).lower())
    return found


def says_what_is_shown(item: Any, size: int) -> bool:
    """The item's own words name the page it was worked out from ("the 100 latest"), in both languages."""
    text = getattr(item, "note", None) or getattr(item, "caption", None)
    return bool(text) and all(re.search(rf"\b{size}\b", getattr(text, lang) or "") for lang in ("uk", "en"))


def summed_over_one_page(catalog: Catalog) -> list[str]:
    from openua.policy import TYPED_TABLE_RE
    from openua.views import load_hubs

    wrong = []
    for hub in load_hubs(ROOT / "views"):
        for view in hub.views:
            items = ([("headline", view.headline)] if view.headline else []) + [
                (f"block {i}", b) for i, b in enumerate(view.blocks, 1)]
            for where, item in items:
                sql = item.sql or ""
                if not aggregates(sql):
                    continue
                for table in dict.fromkeys(TYPED_TABLE_RE.findall(sql)):
                    source = catalog.get(table.replace("_", "-"))
                    if source is not None and (size := one_page_only(source)) and not says_what_is_shown(item, size):
                        wrong.append(f"{view.id} {where}: sums up {source.id}, one page of {size}")
    return wrong


def test_aggregates_skip_windows_and_reach_nested_counts() -> None:
    assert aggregates("SELECT count(DISTINCT (title.uk_UA, value.amount)) AS lots FROM t") == ["count"]
    assert aggregates("SELECT count(*) FILTER (WHERE x = 1) AS n, median(a / b) AS m FROM t") == ["count", "median"]
    assert aggregates("SELECT CASE WHEN count(*) OVER (PARTITION BY place) > 1 THEN 1 END FROM t") == []
    assert aggregates("SELECT row_number() OVER (ORDER BY x), max(day) AS as_of FROM t") == []


def test_6_nothing_on_a_page_is_summed_up_from_one_page_of_results(catalog: Catalog) -> None:
    # 71 state + 29 municipal lots = 100 = the one page asked for; Prozorro.Sale counted 138 the same morning.
    # A median or a count over one page is a false total unless the page says it is the newest N.
    assert summed_over_one_page(catalog) == []


# Pulls that keep only part of the publisher's list on purpose. Whatever a page sums up or ranks over one of them
# must say which part, in both languages (pattern for uk, pattern for en).
PART_ONLY = {
    # the portal search gives 20 a page and its total stops at 1000: the newest 200 are kept
    "prozorro-portal-medical-tenders": (r"200", r"200"),
    "prozorro-portal-active-tenders": (r"200|найнов", r"200|newest"),
    # the NSZU file is sorted by company code; the first 50,000 rows stop at code 30066694 (26 Dec 2026)
    "nszu-pharmacy-reimbursement-payments": (r"50 000", r"50,000"),
    # the register file is in time order; its first 50,000 rows cover 1 to 9 January
    "mvs-vehicle-registrations": (r"1 січня|на початку року", r"1 January|early this year"),
}
RANKED_OVER_PART = {  # lists that pick the biggest or soonest out of the part that was kept
    ("health-medical-tenders", "Biggest open tenders"), ("health-medical-tenders", "Closing soon"),
    ("latest-tenders", "Biggest open tenders"), ("latest-tenders", "Closing soon"),
    ("health-affordable-medicines", "Pharmacies the National Health Service paid the most"),
}


def item_words(item: Any, lang: str) -> str:
    texts = [getattr(item, name, None) for name in ("caption", "title", "note")]
    return " ".join(getattr(t, lang) or "" for t in texts if t)


def test_6_b_a_page_over_part_of_a_list_says_which_part(catalog: Catalog) -> None:
    from openua.policy import TYPED_TABLE_RE
    from openua.views import load_hubs

    silent, ranked = [], set()
    for hub in load_hubs(ROOT / "views"):
        for view in hub.views:
            for item in ([view.headline] if view.headline else []) + list(view.blocks):
                sql = item.sql or ""
                title = item.title.en if getattr(item, "title", None) else None
                must = aggregates(sql) or (view.id, title) in RANKED_OVER_PART
                ranked |= {(view.id, title)} & RANKED_OVER_PART
                for table in dict.fromkeys(TYPED_TABLE_RE.findall(sql)):
                    marks = PART_ONLY.get(table.replace("_", "-"))
                    if must and marks and not all(re.search(m, item_words(item, lang))
                                                  for m, lang in zip(marks, ("uk", "en"), strict=True)):
                        silent.append(f"{view.id} {title or 'headline'}")
    assert ranked == RANKED_OVER_PART
    assert silent == []


# Publisher totals asked once each on 26 Dec 2026 (limit 1, current_count / totalNoticeCount). A source a page
# sums up must page through them with room to grow, at most 15 pages a pull.
PUBLISHER_TOTALS = {
    "prozorro-sale-small-privatization-active": 138,
    "prozorro-sale-active-auctions": 917,  # the four kinds of sale the page shows, open for bids
    "prozorro-sale-land-sale-active": 661,
    "prozorro-sale-state-property-lease-active": 382,
    "prozorro-sale-commercial-property-lease-active": 873,
    "prozorro-sale-arrested-land-active": 1044,
    "prozorro-sale-land-rental-active": 1023,
    "ted-notices-ukraine-performance": 1583,
}


@pytest.mark.parametrize("source_id", sorted(PUBLISHER_TOTALS))
def test_6_a_paged_source_holds_the_publishers_whole_list(catalog: Catalog, source_id: str) -> None:
    recipe = catalog.get(source_id).recipe
    rule = recipe.pagination or {}
    assert rule.get("type") == "page" and rule.get("in") == "body", source_id
    size, pages = int(rule["size"]), int(rule["max_pages"])
    assert size == recipe.body["limit"] and pages <= 15
    room = min(size * pages, recipe.max_records)
    assert room >= 1.4 * PUBLISHER_TOTALS[source_id], (source_id, room)


# The mini checks every source every 15 minutes (OPENUA_CHECK_SECONDS=900). Read in full that often, these lists
# asked Prozorro.Sale for 216 pages an hour. Their lots stay open for 11 to 32 days, so they wait an hour between
# checks (catalog "min_check_seconds"); small privatisation (2 pages) and every other source keep the 15 minutes.
AN_HOUR_BETWEEN_CHECKS = {
    "prozorro-sale-active-auctions", "prozorro-sale-land-sale-active", "prozorro-sale-land-rental-active",
    "prozorro-sale-arrested-land-active", "prozorro-sale-state-property-lease-active",
    "prozorro-sale-commercial-property-lease-active", "ted-notices-ukraine-performance",
}
# Two shops are asked for the same four milks: a few pages, four times a day.
SIX_HOURS_BETWEEN_CHECKS = {"silpo-mcp-milk", "megamarket-milk-prices"}
# 76 on 26 Dec 2026: 52 from the six big lists, 8 from small privatisation, 16 from its four one-page sources.
SALE_PAGES_PER_HOUR = 80


def test_6_only_the_big_paged_lists_and_the_shops_wait_longer_between_checks(catalog: Catalog) -> None:
    assert {s.id for s in catalog if s.min_check_seconds} == AN_HOUR_BETWEEN_CHECKS | SIX_HOURS_BETWEEN_CHECKS
    for source_id in AN_HOUR_BETWEEN_CHECKS:
        source = catalog.get(source_id)
        # checked every hour, a number is "late" after three missed checks, as everywhere else
        assert source.min_check_seconds == source.refresh_seconds == 3_600, source_id


def _round_of_15_minutes(catalog: Catalog, tmp_path: Path, settings: Any) -> Any:
    from dataclasses import replace

    from openua.http import Http
    from openua.scheduler import Scheduler

    return Scheduler(catalog, Lake(tmp_path / "pace.duckdb", tmp_path / "snaps"), Http(min_interval=0),
                     replace(settings, check_seconds=900))


def test_6_prozorro_sale_is_asked_about_76_pages_an_hour_on_a_15_minute_round(catalog: Catalog, tmp_path: Path,
                                                                               settings: Any) -> None:
    scheduler = _round_of_15_minutes(catalog, tmp_path, settings)
    try:
        hourly, every = 0.0, {}
        for source in catalog:
            if "prozorro.sale" not in source.recipe.url or not catalog.fetchability(source)[0]:
                continue
            every[source.id] = scheduler.interval(source)
            rule = source.recipe.pagination
            pages = PUBLISHER_TOTALS[source.id] // int(rule["size"]) + 1 if rule else 1
            hourly += pages * 3_600 / every[source.id]
        assert {k for k, v in every.items() if v == 3_600} == AN_HOUR_BETWEEN_CHECKS - {"ted-notices-ukraine-performance"}
        assert {k for k, v in every.items() if v != 3_600} == {k for k, v in every.items() if v == 900}
        assert every["prozorro-sale-small-privatization-active"] == 900
        assert hourly <= SALE_PAGES_PER_HOUR, round(hourly, 1)
    finally:
        scheduler.lake.close()


# ---------------------------------------------------------------------- 7: the dollar without the day it is for
def nbu(cc: str, rate: float, day: str = "28.12.2026") -> dict[str, Any]:
    return {"r030": 840, "txt": cc, "rate": rate, "cc": cc, "exchangedate": day}


def test_7_the_official_dollar_says_which_day_it_is_for(page) -> None:
    # set on Friday 26 Dec for Monday 28 Dec: "checked 11 min ago" alone read as today's rate
    rates = [nbu("USD", 44.8204), nbu("EUR", 47.94), nbu("CNY", 6.1), nbu("CHF", 52.3)]
    view = page("exchange-rates", {"nbu-exchange-rates": rates})
    assert view["headline"]["value"] == 44.8204
    assert view["headline"]["as_of"] == {"value": "2026-12-28", "precision": "day"}
    others = block(view, "Official rates of other currencies")
    assert others["as_of"] == {"value": "2026-12-28", "precision": "day"}
    assert all("valid_on" not in row for row in others["rows"])


# ---------------------------------------------------------------------- 8: "checked 11 min ago" over data 13 h old
def test_8_live_data_is_as_new_as_the_oldest_source_it_reads(page) -> None:
    future = {"endDate": "2026-12-29T22:59:00+02:00"}
    portal = [{"id": "a", "title": "Ремонт", "value": {"amount": 108_100_000.0, "currency": "UAH"}, "tenderPeriod": future}]
    latest = [{"id": "b", "status": "active.tendering", "value": {"amount": 5_000.0, "currency": "UAH"}, "tenderPeriod": future}]
    view = page("latest-tenders", {"prozorro-tenders-latest": latest}, checked=dt.datetime(2026, 12, 25, 21, 39))
    view = page("latest-tenders", {"prozorro-portal-active-tenders": portal}, checked=dt.datetime(2026, 12, 25, 9, 7))
    head = view["headline"]
    assert head["value"] == 108_100_000.0
    assert head["as_of"] == {"value": "2026-12-25T09:07:00", "precision": "live"}  # not 21:39
    # the line under it says when THAT source was checked, not "checked 11 min ago" from the other one
    assert head["checked"] == "2026-12-25T09:07:00"
    assert head.get("checked_source", head["source"]["id"]) == "prozorro-portal-active-tenders"
    # but it gets the old-number dot only as it did before: when even the newest check is late
    assert head["stale"] is False


def test_8_live_data_turns_old_when_even_its_newest_check_is_late(page) -> None:
    future = {"endDate": "2026-12-29T22:59:00+02:00"}
    portal = [{"id": "a", "title": "Ремонт", "value": {"amount": 108_100_000.0, "currency": "UAH"}, "tenderPeriod": future}]
    latest = [{"id": "b", "status": "active.tendering", "value": {"amount": 5_000.0, "currency": "UAH"}, "tenderPeriod": future}]
    page("latest-tenders", {"prozorro-tenders-latest": latest}, checked=dt.datetime(2026, 12, 25, 12, 0))
    head = page("latest-tenders", {"prozorro-portal-active-tenders": portal}, checked=dt.datetime(2026, 12, 25, 9, 7))["headline"]
    assert head["as_of"] == {"value": "2026-12-25T09:07:00", "precision": "live"}
    assert head["stale"] is True  # the newest check is almost 10 h old, due every 30 min


# ---------------------------------------------------------------------- 10: the next auction given as the date of the data
FUTURE_EVENT = re.compile(r"next|auction|onset|starts|deadline|closing|expires|until", re.I)


def test_10_no_list_is_dated_by_an_event_still_to_come() -> None:
    from openua.views import load_hubs

    dated_by_event = [f"{view.id} block {i}: {item.as_of}" for hub in load_hubs(ROOT / "views") for view in hub.views
                      for i, item in enumerate(view.blocks, 1) if item.as_of and FUTURE_EVENT.search(item.as_of)]
    assert dated_by_event == []


# ---------------------------------------------------------------------- 13: two counts of the same clinics
def test_13_the_two_clinic_counts_say_what_each_counts(page) -> None:
    # A sole trader's name and ids are hidden by the data policy, so the contracts cannot be joined to them:
    # the money page counts companies only and has to say so; the list counts everyone.
    def provider(i: str, kind: str, name: str) -> dict[str, Any]:
        return {"legal_entity_id": i, "legal_entity_edrpou": i, "property_type": kind, "registration_area": "КИЇВСЬКА",
                "legal_entity_name": name}

    def contract(n: str, i: str, name: str, ends: str) -> dict[str, Any]:
        return {"contract_number": n, "legal_entity_id": i, "legal_entity_edrpou": i, "legal_entity_name": name,
                "package_contract_price": "10.0", "contract_end_date": ends}

    providers = [provider("a", "Комунальна", "КНП a"), provider("b", "Приватна (без ФОП)", "ТОВ b"),
                 provider("1234567890", "ФОП", "ФОП Іваненко Іван Іванович")]
    contracts = [contract("1", "a", "КНП a", "2027-12-31"), contract("2", "b", "ТОВ b", "2026-01-31"),
                 contract("3", "1234567890", "ФОП Іваненко Іван Іванович", "2027-12-31")]
    money = page("health-nszu-money", {"nszu-pmg-contracts": contracts, "nszu-pmg-contracted-providers": providers})
    clinics = page("health-clinics", {"nszu-pmg-contracted-providers": providers,
                                      "nszu-pmg-provider-divisions": [{"id": "d", "residence_settlement_type": "село"}],
                                      "nszu-primary-care-doctors": [{"id": "x", "party_temp_id": "x"}]})
    in_force, listed = block(money, "Medical guarantees program"), clinics["blocks"][0]
    assert in_force["rows"][0]["providers"] == 1  # the company in force; the sole trader cannot be counted
    assert listed["rows"][0]["providers"] == 3 and listed["rows"][0]["private_n"] == 2
    labels = [next(f["label"] for f in b["fields"] if f["key"] == "providers") for b in (in_force, listed)]
    assert labels[0]["en"] == "Providers with a contract in force" and "чинним" in labels[0]["uk"]
    assert labels[1]["en"] == "Providers on the NSZU list" and "переліку" in labels[1]["uk"]
    assert "sole traders" in in_force["note"]["en"] and "ФОП" in in_force["note"]["uk"]
    assert "sole traders included" in listed["note"]["en"]
    private = next(f["label"] for f in in_force["fields"] if f["key"] == "private_n")
    assert private == {"uk": "З них приватних", "en": "Of them private"}  # not "and sole proprietors": they are never in it


# ---------------------------------------------------------------------- 14: "Just posted", a day old and out of order
def test_14_newest_vacancies_come_newest_first(page) -> None:
    def vacancy(i: str, company: str, salary: float | None, at: str) -> dict[str, Any]:
        return {"id0": i, "vacname": f"Посада {i}", "companyname": company, "salarytxt": "грн" if salary else "",
                "salary": salary or 0, "reg_date": at, "cityname": "Київ", "branchnname": "торгівля", "vac_url": f"https://x/{i}"}
    rows = [vacancy("a", "A", 30000, "2026-12-25 00:47:00"), vacancy("b", "B", None, "2026-12-25 04:50:00"),
            vacancy("c", "C", 21500, "2026-12-25 00:33:00")]
    view = page("jobs-vacancies", {"dcz-vacancies-newest-all-sources": rows})
    cards = block(view, "Newest vacancies")
    assert [c["company"] for c in cards["rows"]] == ["B", "A", "C"]
    assert "щойно" not in cards["title"]["uk"].lower()


# ---------------------------------------------------------------------- 17: 14 regions known, 10 listed
def test_17_the_outage_table_has_room_for_every_region_it_can_know() -> None:
    from openua.views import load_hubs

    view = next(v for h in load_hubs(ROOT / "views") for v in h.views if v.id == "energy-outages")
    table = next(b for b in view.blocks if b.title and b.title.en == "Schedules by region")
    assert table.limit >= len(view.sources)  # one region per source at most


# ---------------------------------------------------------------------- 18: 87.8 % rounded to 88 and shown as 88.0 %
ROUNDED = re.compile(r"round\(((?:[^()]|\((?:[^()]|\([^()]*\))*\))*?)(?:,\s*(\d+))?\)\s+AS\s+(\w+)", re.I)
DEFAULT_DIGITS = {"percent": 1}  # what web/js/format.js shows when a field names no digits


def test_18_no_value_is_rounded_before_it_is_shown_with_more_decimals() -> None:
    twice = []
    for where, sql, field in shown_values():
        rounded = {m.group(3): int(m.group(2) or 0) for m in ROUNDED.finditer(sql)}
        shown = field.digits if field.digits is not None else DEFAULT_DIGITS.get(field.format)
        if field.key in rounded and shown is not None and shown > rounded[field.key]:
            twice.append(f"{where}: {field.key} rounded to {rounded[field.key]}, shown with {shown}")
    assert twice == []


def test_18_budget_revenue_keeps_its_decimals(page) -> None:
    def line(code: str, done: float, plan: float) -> dict[str, Any]:
        return {"BUDG_TYP": "D", "FUND_TYP": "T", "REP_PERIOD": "11.2026", "COD_INCO": code,
                "DONE_PERIOD_AMT": str(done), "PLAN_CORR_YEAR_AMT": str(plan)}
    rows = [line("10000000", 2204e9, 2510e9), line("20000000", 100e9, 131.6e9)]
    view = page("economy-budget", {"openbudget-state-revenues-monthly": rows})
    table = {r["item"]: r for r in block(view, "State budget revenue against plan")["rows"]}
    assert round(table["Податки"]["pct"], 1) == 87.8


# ---------------------------------------------------------------------- 19: two pages called "State budget"
def test_19_no_two_pages_share_a_title() -> None:
    from openua.views import load_hubs

    seen: dict[tuple[str, str], str] = {}
    twins = []
    for hub in load_hubs(ROOT / "views"):
        for view in hub.views:
            for lang in ("uk", "en"):
                key = (lang, getattr(view.title, lang).casefold())
                if key in seen:
                    twins.append(f"{view.id} and {seen[key]}: {key[1]!r}")
                seen.setdefault(key, view.id)
    assert twins == []


# ---------------------------------------------------------------------- 21: headlines without the date of their number
def test_21_every_headline_says_what_its_number_is_for() -> None:
    from openua.views import load_hubs, missing_as_of

    assert [m for m in missing_as_of(load_hubs(ROOT / "views")) if m.endswith("headline")] == []


def test_21_the_bond_yield_is_dated_by_its_auction(page) -> None:
    rows = [{"AuctionNum": 1, "StockCode": "UA4000000001", "ValCode": "UAH", "AvgLevel": 16.17, "AuctionDate": "22.12.2026", "RepayDate": "01.12.2027", "Attraction": 1e9}]
    view = page("finance-bonds", {"nbu-ovdp-auction-results": rows})
    assert view["headline"]["value"] == 16.17
    assert view["headline"]["as_of"] == {"value": "2026-12-22", "precision": "day"}


def test_21_single_tax_payers_are_a_monthly_count_not_a_day_that_turns_amber(page) -> None:
    # "kilk na 2026-10-01" is the monthly file of October: as a day it turned amber 11 days into every month
    rows = [{"grup": "1", "kilk na 2026-10-01": "149,6"}, {"grup": "3", "kilk na 2026-10-01": "843,1"}]
    view = page("business-newcomers", {"dps-single-tax-counts-monthly": rows})
    assert view["headline"]["value"] == 992_700
    assert view["headline"]["as_of"] == {"value": "2026-10", "precision": "month"}
    assert view["headline"]["stale"] is False
    assert block(view, "Single tax by group")["as_of"] == {"value": "2026-10", "precision": "month"}


# ---------------------------------------------------------------------- 28: Ukrainian number style in English
def test_28_fuel_regions_send_the_price_as_a_number(page) -> None:
    rows = [{"region": "Сумська", "a95": "76,90", "a95_plus": "", "a92": "", "diesel": "", "lpg": ""},
            {"region": "Рівненська", "a95": "75,48", "a95_plus": "", "a92": "", "diesel": "", "lpg": ""}]
    view = page("prices-fuel", {"minfin-fuel-prices-by-region": rows})
    row = block(view, "Cheapest and most expensive regions")["rows"][0]
    assert (row["cheap"], row["cheap_price"], row["dear"], row["dear_price"]) == ("Рівненська", 75.48, "Сумська", 76.9)
    fields = {f["key"]: f for f in block(view, "Cheapest and most expensive regions")["fields"]}
    assert fields["cheap"]["map"]["Сумська"]["en"] == "Sumy region" and fields["dear_price"]["format"] == "money"


def test_28_medicine_doses_read_as_english_in_english(page) -> None:
    rows = [{"row_no": "Знеболення", "inn": None, "form": None, "who_ddd": None, "atc_code": None},
            {"row_no": "1", "inn": "Тимолол (Timolol)", "form": "краплі очні", "who_ddd": "0,2 ml ****", "atc_code": "S01ED01"},
            {"row_no": "2", "inn": "Інсулін (Insulin)", "form": "розчин", "who_ddd": "1 уп ****", "atc_code": "A10AB01"}]
    view = page("health-medicines-list", {"moz-reimbursable-medicines-list": rows})
    doses = {r["inn__en"]: (r["ddd"], r["ddd__en"]) for r in block(view, "Medicines by condition")["rows"]}
    assert doses == {"Timolol": ("0,2 ml", "0.2 ml"), "Insulin": ("1 уп", "1 pack")}
    # the list is dated by our check, not by "latest published": the newest pull is not the order's date
    assert block(view, "Medicines by condition")["as_of"]["precision"] == "live"


# ---------------------------------------------------------------------- 29: small text slips
def test_29_gold_is_not_read_as_part_of_the_months_change(page) -> None:
    rows = [{"dt": dt_, "id_api": i, "tzep": "x", "value": v} for dt_, i, v in
            [("20261101", "RES_OffReserveAssets", 49_070.0), ("20261201", "RES_OffReserveAssets", 56_400.0), ("20261201", "RES_Gold", 3_240.0)]]
    view = page("economy-reserves", {"nbu-international-reserves": rows})
    stats = block(view, "The country's foreign currency")
    labels = {f["key"]: f["label"] for f in stats["fields"]}
    assert stats["rows"][0]["change"] == 7.33 and stats["rows"][0]["gold"] == 3.24
    assert labels["gold"] == {"uk": "Золото в резервах", "en": "Gold in the reserves"}
    assert labels["change"]["en"] == "Change over the month"


def test_29_grant_amounts_are_written_the_english_way(page) -> None:
    def grant(i: str, amount: str, cur: str) -> dict[str, Any]:
        attrs = [{"categoryAttribute": {"attribute": {"name": n}}, "value": v}
                 for n, v in [("grantAmount", amount), ("currency", cur), ("finalProgramTerm", "до 28.12.2026")]]
        return {"id": i, "title": f"Грант {i}", "companyName": "Дія.Бізнес", "externalLink": f"https://x/{i}", "serviceAttributes": attrs}
    view = page("business-grants", {"diia-business-grant-programs": [grant("a", "1000000", "UAH"), grant("b", "300000", "EUR")],
                                    "nbu-exchange-rates": [{"r030": 978, "cc": "EUR", "rate": 47.94, "exchangedate": "28.12.2026"}]})
    rows = block(view, "Apply before it closes")["rows"]
    assert {(r["amount_text"], r["amount_text__en"]) for r in rows} == {("1 млн ₴", "₴1 million"), ("300 тис. €", "€300 thousand")}


def test_29_a_lot_without_a_title_says_what_is_sold(page) -> None:
    lot = {"_id": "1", "auctionId": "BRE001-UA-20261225-17081", "status": "active_tendering", "sellingMethod": "bankRuptcy-english",
           "title": {"uk_UA": None}, "description": {"uk_UA": None}, "value": {"amount": 1_315_200.0},
           "tenderPeriod": {"endDate": "2027-01-03T20:00:00+02:00"},
           "items": [{"classification": {"description": {"uk_UA": "Корпоративні права Товариства з обмеженою відповідальністю"}},
                      "description": {"uk_UA": "Склад майна: частка, що належить приватній особі"}, "address": {"region": {"uk_UA": "Київ"}}}]}
    view = page("tenders-asset-sales", {"prozorro-sale-active-auctions": [lot]})
    rows = block(view, "Bankruptcies and public property")["rows"]
    assert rows[0]["title"] == "Корпоративні права Товариства з обмеженою відповідальністю"  # not the owner's details


def test_10_coming_fairs_are_dated_by_their_check_not_by_the_next_fair(page) -> None:
    # finding 9 came from this: a fair on 26 Dec dated the whole list "official rate for 26 Dec 2026"
    fair = {"objectid": 1, "address_kd": "вул. Ревуцького, 27", "organizer": "КП", "goods_type_kd": "Овочі", "price": 600,
            "status_text": "Запланований", "date_release": 1_798_272_000_000}  # 26 Dec 2026, 10:00 in Kyiv
    view = page("prices-fair-stalls", {"kyiv-fair-trade-zones-upcoming": [fair]})
    where = block(view, "Where and when")
    assert where["as_of"]["precision"] == "live"
    assert where["rows"][0]["day"] == "2026-12-26"  # the fair's own day stays on its card


# ---------------------------------------------------------------------- 3 again: counts that quietly leave out hidden people
def test_3_a_count_of_ids_the_policy_hides_says_whom_it_leaves_out(catalog: Catalog) -> None:
    from openua.views import load_hubs

    rules = catalog.policy._rules
    silent = []
    for hub in load_hubs(ROOT / "views"):
        for view in hub.views:
            items = ([view.headline] if view.headline else []) + list(view.blocks)
            for item in items:
                fields = [item.value] if item is view.headline else list(item.fields)
                note = getattr(item, "note", None)
                for source_id, rule in rules.items():
                    if not re.search(rf"\bt_{source_id.replace('-', '_')}\b", item.sql):
                        continue
                    for steps in rule.person_hide:
                        column = re.escape(steps[0][0])
                        for m in re.finditer(rf'count\s*\(\s*DISTINCT\s*(?:\w+\.)?"?{column}"?\s*\)', item.sql, re.I):
                            alias = re.search(r"\sAS\s+(\w+)", item.sql[m.end():])  # the value it becomes
                            label = next((f.label for f in fields if alias and f.key == alias.group(1)), None)
                            caption, title = getattr(item, "caption", None), getattr(item, "title", None)
                            words = " ".join(t.uk for t in (label, note, caption, title) if t)
                            if not re.search(r"ФОП|[Кк]омпані", words):
                                silent.append(f"{view.id}: {alias and alias.group(1)} counts {steps[0][0]} of {source_id}")
    assert silent == []


# ---------------------------------------------------------------------- 11: 138 lots, but 85 state + 52 municipal
def privatisation_lot(n: int, ownership: str, method: str = "smallPrivatization-english") -> dict[str, Any]:
    return {"_id": f"lot{n}", "auctionId": f"SPE001-UA-{n}", "status": "active_tendering", "ownershipType": ownership,
            "sellingMethod": method, "value": {"amount": 100_000.0 + n, "currency": "UAH"},
            "tenderPeriod": {"endDate": "2030-01-20T18:00:00+02:00"}, "title": {"uk_UA": f"Будівля {n}"},
            "items": [{"address": {"region": {"uk_UA": "Івано-Франківська обл."}, "locality": {"uk_UA": "с. Грушка"}}}]}


def test_11_privatisation_lots_of_every_ownership_add_up_to_the_headline(page) -> None:
    lots = [privatisation_lot(1, "state"), privatisation_lot(2, "state", "smallPrivatization-dutch"),
            privatisation_lot(3, "municipal"), privatisation_lot(4, "compatible")]  # as SPE001-UA-20261225-20251
    view = page("tenders-privatisation", {"prozorro-sale-small-privatization-active": lots})
    stats = block(view, "Open for bids")["rows"][0]
    assert view["headline"]["value"] == 4
    assert (stats["state_lots"], stats["municipal_lots"], stats["other_lots"]) == (1 + 1, 1, 1)
    labels = {f["key"]: f["label"] for f in block(view, "Open for bids")["fields"]}
    assert labels["other_lots"] == {"uk": "Лотів іншої форми власності", "en": "Other ownership lots"}
    cards = block(view, "Bids close first")
    assert next(m for m in cards["card"]["meta"] if m["key"] == "ownership")["map"]["compatible"]["en"] == "Other"
    assert block(view, "Cheapest lots")["note"] is None  # was "Among the 100 newest lots": it reads them all now


def test_11_no_other_ownership_line_when_every_lot_is_state_or_municipal(page) -> None:
    view = page("tenders-privatisation", {"prozorro-sale-small-privatization-active":
                                          [privatisation_lot(1, "state"), privatisation_lot(2, "municipal")]})
    assert block(view, "Open for bids")["rows"][0]["other_lots"] is None  # the portal leaves an empty figure out


# ---------------------------------------------------------------------- 12: "Fresh lots" 677 against the publisher's 917
def sale_lot(n: int, price: float, title: str | None = None) -> dict[str, Any]:
    return {"_id": f"s{n}", "auctionId": f"BRE001-UA-{n}", "status": "active_tendering", "sellingMethod": "basicSell-english",
            "value": {"amount": price, "currency": "UAH"}, "tenderPeriod": {"endDate": "2030-01-20T18:00:00+02:00"},
            "title": {"uk_UA": title or f"Лот {n}"}}


def test_12_asset_sales_headline_counts_lots_from_20_thousand_and_says_so(page) -> None:
    sales = [sale_lot(1, 50_000.0, "Склад"), sale_lot(2, 50_000.0, "Склад"),  # one lot listed twice
             sale_lot(3, 5_000.0)]  # under the floor, as 226 of the publisher's 917 on 26 Dec 2026
    setam = [{"title": "Земельна ділянка", "link": "/auction/1", "start_date": "7 Січня 2030", "start_price_uah": "30 000.00"},
             {"title": "Гараж", "link": "/auction/2", "start_date": "7 Січня 2030", "start_price_uah": "9 000.00"}]
    page("tenders-asset-sales", {"setam-seized-property-auctions": setam})
    head = page("tenders-asset-sales", {"prozorro-sale-active-auctions": sales})["headline"]
    assert head["value"] == 2
    assert head["caption"] == {"uk": "Лотів від 20 тис. ₴ чекають покупців", "en": "Lots from ₴20 thousand awaiting buyers"}


# ---------------------------------------------------------------------- 2 again: no old-number dot that main does not show
# Ivan, 26 Dec 2026: "Keep the green dot. Don't even introduce Amber." These items are dated differently from main
# (by their check, or by a date main did not have), so their line names that date while the dot keeps main's rule.
STALE_AS_ON_MAIN = {
    ("agro-land-rent", "Upcoming auctions"): "auction_at",
    ("agro-weather", "Weather warnings"): "onset",
    ("prices-fair-stalls", "Where and when"): "day",
    ("tenders-asset-sales", "SETAM: next auctions"): "auction_day",
    ("business-inspections", "Inspections starting soon"): "starts",
    ("realestate-land-auctions", "Up for auction now"): "next_at",
    ("realestate-premises-lease", "Up for auction now"): "next_at",
    ("exchange-rates", "headline"): "check",
    ("exchange-rates", "Official rates of other currencies"): "check",
    ("regions-internet", "headline"): "never",
    ("regions-internet", "Biggest networks"): "never",
    ("regions-internet", "Where wired internet is weakest"): "never",
    ("finance-bonds", "headline"): "never",
    ("business-newcomers", "headline"): "never",
    ("business-newcomers", "Single tax by group"): "never",
}


def test_2_items_dated_unlike_main_keep_mains_dot() -> None:
    from openua.views import load_hubs

    found = {}
    for hub in load_hubs(ROOT / "views"):
        for view in hub.views:
            for item in ([view.headline] if view.headline else []) + list(view.blocks):
                if item.stale_by:
                    found[(view.id, "headline" if item is view.headline else item.title.en)] = item.stale_by
    assert found == STALE_AS_ON_MAIN


def test_2_a_list_of_coming_auctions_is_not_marked_old_when_its_check_is_late(page) -> None:
    lot = {"title": "Земельна ділянка", "link": "/auction/1", "start_date": "7 Січня 2030", "start_price_uah": "30 000.00",
           "guarantee_uah": "1 500.00", "region": "Київ"}
    setam = block(page("tenders-asset-sales", {"setam-seized-property-auctions": [lot]},
                       checked=NOW - dt.timedelta(days=3)), "SETAM: next auctions")
    assert setam["rows"] and setam["as_of"] == {"value": "2026-12-22T21:50:00", "precision": "live"}
    assert setam["stale"] is False  # on main its date was the next auction, never in the past


def test_2_a_page_main_did_not_date_gets_no_dot(page) -> None:
    rows = [{"settlement_id": 1, "is_fixed": 0, "hidden": 0}]
    head = page("regions-internet", {"brdo-fixed-internet-coverage-settlements": rows},
                checked=NOW - dt.timedelta(days=30))["headline"]
    assert head["stale"] is False


def test_2_the_official_dollar_turns_old_by_its_check_as_on_main(page) -> None:
    rates = [nbu("USD", 44.8204, "19.12.2026"), nbu("EUR", 47.94, "19.12.2026")]  # a rate set a week ago
    head = page("exchange-rates", {"nbu-exchange-rates": rates})["headline"]
    assert head["as_of"] == {"value": "2026-12-19", "precision": "day"} and head["stale"] is False  # checked now
    late = page("exchange-rates", {"nbu-exchange-rates": rates}, checked=NOW - dt.timedelta(days=4))["headline"]
    assert late["stale"] is True
