from __future__ import annotations

import datetime as dt
import json
from pathlib import Path
from typing import Any

import pytest

from openua.catalog import Catalog
from openua.display import auto_display, build_sql, render_preview
from openua.lake import Lake, QueryFailed
from openua.mcp_server import LocalBackend, build_server
from openua.presentation import Display
from openua.views import ViewError, ViewService, load_hubs

from .conftest import make_source

ROOT = Path(__file__).resolve().parents[1]
TEXT = {"uk": "Тест", "en": "Test"}


def hub_doc(hub_id: str = "money", views: list | None = None) -> dict:
    return {
        "id": hub_id,
        "title": TEXT,
        "summary": TEXT,
        "icon": "coins",
        "categories": ["finance"],
        "views": views if views is not None else [{
            "id": "rates",
            "title": TEXT,
            "summary": TEXT,
            "sources": ["rates-src"],
            "headline": {"sql": "SELECT rate AS usd FROM t_rates_src WHERE cc = 'USD'", "value": {"key": "usd", "format": "money", "unit": "₴"}},
            "blocks": [
                {"type": "table", "sql": "SELECT cc, rate FROM t_rates_src ORDER BY cc", "fields": [
                    {"key": "cc", "label": TEXT}, {"key": "rate", "label": TEXT, "format": "money"}]},
                {"type": "stats", "sql": "SELECT count(*) AS n FROM t_missing_table", "fields": [{"key": "n", "label": TEXT}]},
            ],
        }],
    }


@pytest.fixture
def rates_lake(tmp_path: Path):
    lake = Lake(tmp_path / "l.duckdb", tmp_path / "snaps")
    source = make_source("rates-src", recipe={"kind": "http_json", "url": "https://x/", "key": ["cc"]})
    lake.ingest(source, [{"cc": "USD", "rate": 41.5, "txt": "Долар"}, {"cc": "EUR", "rate": 45.1, "txt": "Євро"}])
    lake.update_state(source.id, total_records=2)
    yield lake, source
    lake.close()


def test_load_hubs_validates_shapes(tmp_path: Path) -> None:
    folder = tmp_path / "views"
    folder.mkdir()
    (folder / "a.json").write_text(json.dumps(hub_doc()), encoding="utf-8")
    assert [h.id for h in load_hubs(folder)] == ["money"]
    (folder / "b.json").write_text(json.dumps(hub_doc("other")), encoding="utf-8")  # same view id "rates"
    with pytest.raises(ViewError, match="duplicate view id"):
        load_hubs(folder)
    bad = hub_doc("bad", [{"id": "x", "title": TEXT, "summary": TEXT, "sources": ["s"], "blocks": [{"type": "bars", "sql": "SELECT 1 AS a", "fields": [{"key": "a"}]}]}])
    (folder / "b.json").write_text(json.dumps(bad), encoding="utf-8")
    with pytest.raises(ViewError, match="bars"):
        load_hubs(folder)
    assert load_hubs(tmp_path / "nope") == []


def test_view_service_renders_rows_headline_and_degrades(tmp_path: Path, rates_lake) -> None:
    lake, source = rates_lake
    folder = tmp_path / "views"
    folder.mkdir()
    (folder / "a.json").write_text(json.dumps(hub_doc()), encoding="utf-8")
    service = ViewService(folder, lake, lambda: Catalog([source]))
    hubs = service.list_hubs()
    assert hubs[0]["headline"]["value"] == 41.5 and hubs[0]["sources"] == 1
    hub = service.hub("money")
    assert hub["tiles"][0]["headline"]["field"]["format"] == "money"
    assert hub["sources"][0]["available"] is True
    view = service.view("rates")
    table, broken = view["blocks"]
    assert table["rows"] == [{"cc": "EUR", "rate": 45.1}, {"cc": "USD", "rate": 41.5}]
    assert broken["rows"] == [] and broken["unavailable"] is True  # a failing block never leaks an error
    assert view["sources"][0]["name"] == "Source A"
    with pytest.raises(KeyError):
        service.view("nope")


def test_every_headline_tile_and_page_says_when_its_data_was_checked(tmp_path: Path, rates_lake) -> None:
    lake, source = rates_lake
    slow = make_source("slow-src", refresh_seconds=3600)
    lake.update_state(source.id, last_success_at=dt.datetime(2026, 12, 24, 16, 0))
    lake.update_state(slow.id, last_success_at=dt.datetime(2026, 12, 20, 9, 30))
    doc = hub_doc()
    doc["views"][0]["sources"] = ["rates-src", "slow-src", "not-in-catalog"]
    folder = tmp_path / "views"
    folder.mkdir()
    (folder / "a.json").write_text(json.dumps(doc), encoding="utf-8")
    service = ViewService(folder, lake, lambda: Catalog([source, slow]))

    view = service.view("rates")
    # The latest check over the page's sources, and the one furthest behind its own refresh interval.
    assert view["updated"] == "2026-12-24T16:00:00"
    assert view["behind"] == {"id": "slow-src", "updated": "2026-12-20T09:30:00", "every": 3600}
    assert view["headline"]["updated"] == "2026-12-24T16:00:00"
    assert view["headline"]["behind"] == view["behind"]
    tile = service.hub("money")["tiles"][0]
    assert tile["updated"] == "2026-12-24T16:00:00" and tile["headline"]["updated"] == "2026-12-24T16:00:00"
    listed = service.list_hubs()[0]
    assert listed["updated"] == "2026-12-24T16:00:00" and listed["headline"]["behind"]["every"] == 3600


def test_a_page_whose_sources_were_never_checked_has_no_time(tmp_path: Path, rates_lake) -> None:
    lake, source = rates_lake
    folder = tmp_path / "views"
    folder.mkdir()
    (folder / "a.json").write_text(json.dumps(hub_doc()), encoding="utf-8")
    view = ViewService(folder, lake, lambda: Catalog([source])).view("rates")
    assert view["updated"] is None and view["behind"] is None
    assert view["headline"]["value"] == 41.5  # the number itself is still shown


def test_auto_display_picks_readable_fields() -> None:
    schema = [
        {"column": "id", "type": "VARCHAR"},
        {"column": "title", "type": "VARCHAR"},
        {"column": "amount", "type": "DOUBLE"},
        {"column": "dateModified", "type": "TIMESTAMP"},
        {"column": "status", "type": "VARCHAR"},
        {"column": "buyer", "type": "VARCHAR"},
        {"column": "items", "type": "STRUCT(a VARCHAR)[]"},
    ]
    sample = {
        "title": ["Ремонт даху школи №3", "Закупівля бензину А-95", "Послуги з охорони"],
        "status": ["active.tendering", "complete", "active.tendering"],
        "buyer": ["Київська міська рада", "КП «Водоканал»", "Львівська ОДА"],
    }
    spec = auto_display(schema, sample)
    assert spec is not None
    assert spec.title.key == "title" and spec.value.key == "amount" and spec.date.key == "dateModified"
    assert spec.badge.key == "status" and spec.badge.format == "code" and spec.subtitle.key == "buyer"


def test_auto_display_flattens_structs_and_skips_ids() -> None:
    schema = [
        {"column": "archiveId", "type": "VARCHAR"},
        {"column": "title", "type": "STRUCT(uk_UA VARCHAR, en_US VARCHAR)"},
        {"column": "sellingEntity", "type": 'STRUCT("name" STRUCT(uk_UA VARCHAR), identifier STRUCT(id VARCHAR))'},
        {"column": "value", "type": "STRUCT(amount DOUBLE, currency VARCHAR)"},
        {"column": "leaseDuration", "type": "VARCHAR"},
    ]
    sample = {
        "archiveId": ["6ab7a182923e407d0cb05529", "6ab7a182923e407d0cb05530"],
        "title.uk_UA": ["Земельна ділянка 2 га, Київська обл.", "Ділянка під сінокіс"],
        "sellingEntity.name.uk_UA": ["Держгеокадастр", "Бориспільська міська рада"],
        "leaseDuration": ["P14Y0M0D", "P7Y0M0D"],
    }
    spec = auto_display(schema, sample)
    assert spec.title.key == "title.uk_UA" and spec.title.label.uk == "Назва"
    assert spec.subtitle.key == "sellingEntity.name.uk_UA"
    assert spec.value.key == "value.amount"
    assert all(m.key != "archiveId" for m in spec.meta)


def test_build_sql_and_render_preview(rates_lake) -> None:
    lake, source = rates_lake
    display = Display.model_validate({
        "title": {"key": "txt"},
        "value": {"key": "rate", "format": "money", "unit": "₴"},
        "badge": {"key": "cc", "map": {"USD": TEXT}},
        "where": "rate > 42",
        "order_by": "rate",
    })
    sql, slots = build_sql(source, display)
    assert 'FROM "t_rates_src" WHERE rate > 42 ORDER BY rate DESC NULLS LAST' in sql
    assert [a for a, _ in slots] == ["title", "value", "badge"]
    preview = render_preview(lake, source, display)
    assert preview["items"] == [{"title": "Євро", "value": {"value": 45.1, "label": None, "format": "money", "unit": "₴", "digits": None, "map": None, "better": None},
                                 "badge": {"value": "EUR", "label": None, "format": "text", "unit": "", "digits": None, "map": {"USD": TEXT}, "better": None}}]
    assert preview["title_field"]["format"] == "text"
    auto = render_preview(lake, source)
    assert auto["auto"] is True and len(auto["items"]) == 2
    table = Display.model_validate({"kind": "table", "title": {"key": "txt", "label": TEXT}, "meta": [{"key": "missing", "expr": "NULL"}]})
    rows = render_preview(lake, source, table)
    assert rows["title_field"]["label"] == TEXT
    assert all(len(item["meta"]) == 1 and item["meta"][0]["value"] is None for item in rows["items"])  # columns stay aligned


@pytest.mark.asyncio
async def test_mcp_reads_the_same_pages_people_see(tmp_path: Path, rates_lake) -> None:
    lake, source = rates_lake
    folder = tmp_path / "views"
    folder.mkdir()
    (folder / "a.json").write_text(json.dumps(hub_doc()), encoding="utf-8")
    views = ViewService(folder, lake, lambda: Catalog([source]))
    server = build_server(LocalBackend(None, views))
    listed = await server.call_tool("list_views", {})
    page = await server.call_tool("read_view", {"view_id": "rates"})
    assert "rates" in str(listed) and "41.5" in str(page)


def test_pages_and_source_cards_show_html_entities_as_characters(tmp_path: Path) -> None:
    lake = Lake(tmp_path / "e.duckdb", tmp_path / "esnaps")
    source = make_source("news-src", recipe={"kind": "rss", "url": "https://x/"})
    lake.ingest(source, [{"id": 1, "title": "ТОВ &quot;Ромашка&quot; &amp; партнери &#39;24", "n": 3}])
    folder = tmp_path / "views"
    folder.mkdir()
    page = hub_doc(views=[{"id": "news", "title": TEXT, "summary": TEXT, "sources": ["news-src"], "blocks": [
        {"type": "table", "sql": "SELECT title, n FROM t_news_src", "fields": [{"key": "title", "label": TEXT}]}]}])
    (folder / "a.json").write_text(json.dumps(page), encoding="utf-8")
    try:
        rows = ViewService(folder, lake, lambda: Catalog([source])).view("news")["blocks"][0]["rows"]
        assert rows == [{"title": "ТОВ \"Ромашка\" & партнери '24", "n": 3}]
        card = render_preview(lake, source, Display.model_validate({"title": {"key": "title"}}))
        assert card["items"][0]["title"] == "ТОВ \"Ромашка\" & партнери '24"
    finally:
        lake.close()


# ---------------------------------------------------------------------- as_of: the data's own date
PUBLISHER = {"publisher": "National Bank of Ukraine (source: Ukrstat)", "publisher_uk": "Національний банк України (дані Держстату)"}


def dated_doc(caption_stale: dict | None = None) -> dict:
    doc = hub_doc()
    view = doc["views"][0]
    view["headline"] = {
        "sql": "SELECT rate AS usd, period FROM t_dated_src WHERE cc = 'USD'",
        "value": {"key": "usd", "format": "money"}, "caption": {"uk": "Курс зараз", "en": "Rate now"}, "as_of": "period",
        **({"caption_stale": caption_stale} if caption_stale else {}),
    }
    view["sources"] = ["dated-src"]
    view["blocks"] = [
        {"type": "table", "title": {"uk": "Курси зараз", "en": "Rates now"}, "as_of": "period",
         "sql": "SELECT cc, rate, period FROM t_dated_src ORDER BY cc", "fields": [{"key": "cc", "label": TEXT}, {"key": "rate", "label": TEXT}]},
        {"type": "list", "as_of": "live", "sql": "SELECT cc FROM t_dated_src ORDER BY cc", "fields": [{"key": "cc", "label": TEXT}]},
        {"type": "stats", "sql": "SELECT count(*) AS n FROM t_dated_src", "fields": [{"key": "n", "label": TEXT}]},
    ]
    return doc


@pytest.fixture
def dated(tmp_path: Path):
    lake = Lake(tmp_path / "d.duckdb", tmp_path / "snaps")
    source = make_source("dated-src", refresh_seconds=7 * 86400, recipe={"kind": "http_json", "url": "https://x/", "key": ["cc"]}, **PUBLISHER)
    lake.ingest(source, [{"cc": "USD", "rate": 41.5, "period": "2026-11"}, {"cc": "EUR", "rate": 45.1, "period": "2026-08"}])
    lake.update_state(source.id, total_records=2, last_success_at=dt.datetime(2026, 12, 24, 17, 38))

    def build(doc: dict, now: dt.datetime) -> ViewService:
        folder = tmp_path / f"views-{now:%Y%m%d}"
        folder.mkdir(exist_ok=True)
        (folder / "a.json").write_text(json.dumps(doc), encoding="utf-8")
        service = ViewService(folder, lake, lambda: Catalog([source]), cache_seconds=0)
        service.clock = lambda: now
        return service

    yield build
    lake.close()


def test_headline_and_blocks_say_what_period_their_numbers_are_for(dated) -> None:
    view = dated(dated_doc(), dt.datetime(2026, 12, 25, 10, 0)).view("rates")
    nbu = {"id": "dated-src", "name": "National Bank of Ukraine", "name_uk": "Національний банк України"}
    head = view["headline"]
    assert head["as_of"] == {"value": "2026-11", "precision": "month"}
    assert head["stale"] is False and head["source"] == nbu and head["caption"]["en"] == "Rate now"
    table, live, plain = view["blocks"]
    assert table["as_of"] == {"value": "2026-11", "precision": "month"}  # the newest of a repeated column
    assert table["source"] == nbu and table["title"]["en"] == "Rates now"
    assert all("period" not in row for row in table["rows"])  # the date column is never a table column
    assert live["as_of"] == {"value": "2026-12-24T17:38:00", "precision": "live"} and live["stale"] is False
    assert plain["as_of"] is None and plain["checked"] == "2026-12-24T17:38:00" and plain["source"] == nbu


def test_the_named_publisher_is_the_pages_own_not_the_exchange_rate(tmp_path: Path) -> None:
    lake = Lake(tmp_path / "p.duckdb", tmp_path / "psnaps")
    recipe = {"kind": "http_json", "url": "https://x/", "key": ["n"]}
    sources = [make_source(i, recipe=recipe, publisher=who, publisher_uk="") for i, who in
               [("nbu-exchange-rates", "National Bank of Ukraine"), ("grants-a", "Diia.Business"), ("grants-b", "House of Europe")]]
    for source in sources:
        lake.ingest(source, [{"n": 1}])
    block = {"type": "stats", "fields": [{"key": "n", "label": TEXT}]}
    view = {"id": "grants", "title": TEXT, "summary": TEXT, "sources": ["grants-a", "nbu-exchange-rates"], "blocks": [
        {**block, "sql": "SELECT g.n * r.n AS n FROM t_nbu_exchange_rates r, t_grants_a g"},
        {**block, "sql": "SELECT a.n FROM t_grants_b b, t_nbu_exchange_rates r, t_grants_a a"},
        {**block, "sql": "SELECT n FROM t_nbu_exchange_rates"}]}
    folder = tmp_path / "views"
    folder.mkdir()
    (folder / "a.json").write_text(json.dumps(hub_doc(views=[view])), encoding="utf-8")
    try:
        blocks = ViewService(folder, lake, lambda: Catalog(sources)).view("grants")["blocks"]
        assert [(b["source"]["name"], b["source"].get("more")) for b in blocks] == [
            ("Diia.Business", None), ("Diia.Business", 1), ("National Bank of Ukraine", None)]
    finally:
        lake.close()


def test_a_live_line_names_the_publisher_whose_check_it_shows(tmp_path: Path) -> None:
    # "Silpo + 1 more checked 2 d ago" showed Ukrstat's weekly check under Silpo's name (release review, 26 Dec 2026)
    lake = Lake(tmp_path / "c.duckdb", tmp_path / "csnaps")
    recipe = {"kind": "http_json", "url": "https://x/", "key": ["n"]}
    shop, stat = (make_source(i, recipe=recipe, publisher=who, publisher_uk="") for i, who in
                  [("shop-prices", "Silpo"), ("cpi", "State Statistics Service")])
    for source, at in ((shop, dt.datetime(2026, 12, 25, 9, 0)), (stat, dt.datetime(2026, 12, 23, 9, 0))):
        lake.ingest(source, [{"n": 1}])
        lake.update_state(source.id, total_records=1, last_success_at=at)
    view = {"id": "basket", "title": TEXT, "summary": TEXT, "sources": ["shop-prices", "cpi"], "blocks": [
        {"type": "stats", "fields": [{"key": "n", "label": TEXT}], "as_of": "live",
         "sql": "SELECT s.n + c.n AS n FROM t_shop_prices s, t_cpi c"}]}
    folder = tmp_path / "views"
    folder.mkdir()
    (folder / "a.json").write_text(json.dumps(hub_doc(views=[view])), encoding="utf-8")
    try:
        live = ViewService(folder, lake, lambda: Catalog([shop, stat])).view("basket")["blocks"][0]
        assert live["checked"] == "2026-12-23T09:00:00"
        assert (live["source"]["id"], live["source"]["name"], live["source"].get("more")) == ("cpi", "State Statistics Service", 1)
    finally:
        lake.close()


def test_old_data_says_so_and_loses_its_now(dated) -> None:
    service = dated(dated_doc(), dt.datetime(2027, 6, 1, 10, 0))
    view = service.view("rates")
    assert view["headline"]["stale"] is True
    assert view["headline"]["caption"] == {"uk": "Курс", "en": "Rate"}
    assert view["blocks"][0]["stale"] is True and view["blocks"][0]["title"] == {"uk": "Курси", "en": "Rates"}
    assert view["blocks"][1]["stale"] is True  # live data whose checks stopped months ago
    own = dated(dated_doc({"uk": "Останній курс", "en": "Latest rate"}), dt.datetime(2027, 6, 2, 10, 0)).view("rates")
    assert own["headline"]["caption"] == {"uk": "Останній курс", "en": "Latest rate"}
    assert service.list_hubs()[0]["headline"]["as_of"]["value"] == "2026-11"
    assert service.hub("money")["tiles"][0]["headline"]["stale"] is True


def test_a_value_that_holds_until_the_next_change_is_not_old(dated) -> None:
    doc = dated_doc()
    doc["views"][0]["headline"]["since"] = True
    head = dated(doc, dt.datetime(2026, 12, 25, 10, 0)).view("rates")["headline"]
    assert head["as_of"]["since"] is True and head["stale"] is False
    late = dated(doc, dt.datetime(2027, 6, 1, 10, 0)).view("rates")["headline"]
    assert late["stale"] is True  # the checks stopped, so nobody knows whether it changed


def test_a_weekly_bulletin_is_not_old_before_the_next_one(tmp_path: Path) -> None:
    lake = Lake(tmp_path / "w.duckdb", tmp_path / "wsnaps")
    recipe = {"kind": "http_json", "url": "https://x/", "key": ["day"]}
    view = {"id": "v", "title": TEXT, "summary": TEXT, "sources": ["grain"], "blocks": [
        {"type": "stats", "as_of": "day", "sql": "SELECT day, 222 AS n FROM t_grain", "fields": [{"key": "n", "label": TEXT}]}]}
    folder = tmp_path / "views"
    folder.mkdir()
    (folder / "a.json").write_text(json.dumps(hub_doc(views=[view])), encoding="utf-8")
    try:
        stale = {}
        for rhythm in ("weekly (Fridays)", "daily"):
            source = make_source("grain", recipe=recipe, upstream_refresh=rhythm, refresh_seconds=86400)
            lake.ingest(source, [{"day": "2026-12-18"}])
            service = ViewService(folder, lake, lambda s=source: Catalog([s]))
            service.clock = lambda: dt.datetime(2026, 12, 25, 10, 0)
            stale[rhythm] = service.view("v")["blocks"][0]["stale"]
        assert stale == {"weekly (Fridays)": False, "daily": True}
    finally:
        lake.close()


def test_validate_lists_what_has_no_date(tmp_path: Path) -> None:
    from openua.views import missing_as_of

    folder = tmp_path / "views"
    folder.mkdir()
    (folder / "a.json").write_text(json.dumps(dated_doc()), encoding="utf-8")
    (folder / "b.json").write_text(json.dumps(hub_doc("other", views=[{**hub_doc()["views"][0], "id": "plain"}])), encoding="utf-8")
    assert missing_as_of(load_hubs(folder)) == [
        "money / rates: block 3 (stats)",
        "other / plain: headline", "other / plain: block 1 (table)", "other / plain: block 2 (stats)",
    ]


def test_as_of_must_name_a_column_or_live(tmp_path: Path) -> None:
    doc = dated_doc()
    doc["views"][0]["blocks"][0]["as_of"] = "max(period)"
    folder = tmp_path / "views"
    folder.mkdir()
    (folder / "a.json").write_text(json.dumps(doc), encoding="utf-8")
    with pytest.raises(ViewError, match="as_of"):
        load_hubs(folder)


def test_validate_warns_and_strict_fails(tmp_path: Path, capsys) -> None:
    from openua.cli import _validate_views

    folder = tmp_path / "views"
    folder.mkdir()
    (folder / "a.json").write_text(json.dumps(dated_doc()), encoding="utf-8")
    assert _validate_views(folder, strict=False) == 0
    assert "money / rates: block 3 (stats)" in capsys.readouterr().err
    assert _validate_views(folder, strict=True) == 1


# ---------------------------------------------------------------------- families and cross-links
def family_doc(members: list | None = None) -> dict:
    return {
        "hub": "money",
        "parent": "rates",
        "members": members if members is not None else [
            {"id": "usd", "name_uk": "Долар", "name_en": "Dollar", "code": "USD", "extra": "yes"},
            {"id": "eur", "name_uk": "Євро", "name_en": "Euro", "code": "EUR", "extra": ""},
        ],
        "template": {
            "id": "rate-{{id}}",
            "title": {"uk": "Курс: {{name_uk}}", "en": "Rate: {{name_en}}"},
            "summary": TEXT,
            "sources": ["rates-src"],
            "blocks": [
                {"type": "stats", "sql": "SELECT rate FROM t_rates_src WHERE cc = '{{code}}'", "fields": [{"key": "rate", "label": TEXT}]},
                {"type": "stats", "needs": "extra", "sql": "SELECT count(*) AS n FROM t_rates_src", "fields": [{"key": "n", "label": TEXT}]},
            ],
        },
    }


def write_family(tmp_path: Path, family: dict, hub: dict | None = None) -> Path:
    folder = tmp_path / "views"
    (folder / "families").mkdir(parents=True)
    (folder / "a.json").write_text(json.dumps(hub or hub_doc()), encoding="utf-8")
    (folder / "families" / "rates.json").write_text(json.dumps(family), encoding="utf-8")
    return folder


def test_a_family_expands_to_one_page_per_member_behind_its_parent(tmp_path: Path, rates_lake) -> None:
    lake, source = rates_lake
    service = ViewService(write_family(tmp_path, family_doc()), lake, lambda: Catalog([source]))
    usd = service.view("rate-usd")
    assert usd["title"] == {"uk": "Курс: Долар", "en": "Rate: Dollar"}
    assert usd["blocks"][0]["rows"] == [{"rate": 41.5}] and len(usd["blocks"]) == 2
    assert usd["parent"] == {"id": "rates", "title": TEXT}
    assert len(service.view("rate-eur")["blocks"]) == 1  # a block that needs a value the member lacks is left out
    hub = service.hub("money")
    assert [t["id"] for t in hub["tiles"]] == ["rates"]  # the 2 pages do not flood the topic
    assert [p["id"] for p in hub["behind"]] == ["rate-usd", "rate-eur"]
    assert [p["id"] for p in service.outline()[0]["pages"]] == ["rates"]
    assert service.list_hubs()[0]["views"] == 1


@pytest.mark.parametrize("bad", ["Do'llar", "x{{y}}", "a\\b", 'q"'])
def test_a_family_value_cannot_break_out_of_its_sql(tmp_path: Path, bad: str) -> None:
    family = family_doc([{"id": "usd", "name_uk": "Долар", "name_en": "Dollar", "code": bad, "extra": ""}])
    with pytest.raises(ViewError, match="value"):
        load_hubs(write_family(tmp_path, family))


def test_a_family_template_naming_an_unknown_value_fails(tmp_path: Path) -> None:
    family = family_doc()
    family["template"]["summary"] = {"uk": "{{nope}}", "en": "x"}
    with pytest.raises(ViewError, match="nope"):
        load_hubs(write_family(tmp_path, family))


def test_a_family_needs_its_hub_and_parent(tmp_path: Path) -> None:
    with pytest.raises(ViewError, match="parent"):
        load_hubs(write_family(tmp_path, {**family_doc(), "parent": "missing"}))


def two_hubs(also: list[str]) -> list[dict]:
    money = hub_doc()
    other = hub_doc("prices", [{**hub_doc()["views"][0], "id": "basket", "title": {"uk": "Кошик", "en": "Basket"}}])
    return [{**money, "also": also}, other]


def write_hubs(tmp_path: Path, hubs: list[dict]) -> Path:
    folder = tmp_path / "views"
    folder.mkdir()
    for i, hub in enumerate(hubs):
        (folder / f"{i}.json").write_text(json.dumps(hub), encoding="utf-8")
    return folder


def test_a_topic_lists_pages_of_other_topics_people_look_for_there(tmp_path: Path, rates_lake) -> None:
    lake, source = rates_lake
    service = ViewService(write_hubs(tmp_path, two_hubs(["basket"])), lake, lambda: Catalog([source]))
    also = service.hub("money")["also"]
    assert also == [{"id": "basket", "title": {"uk": "Кошик", "en": "Basket"}, "summary": TEXT,
                     "topic": {"id": "prices", "title": TEXT}}]
    assert service.hub("prices")["also"] == []


@pytest.mark.parametrize("also, error", [(["nope"], "unknown page"), (["rates"], "own"), (["basket"] * 5, "at most")])
def test_also_must_name_up_to_four_pages_of_other_topics(tmp_path: Path, also: list[str], error: str) -> None:
    with pytest.raises(ViewError, match=error):
        load_hubs(write_hubs(tmp_path, two_hubs(also)))


def test_a_family_placeholder_in_sql_must_sit_inside_quotes(tmp_path: Path) -> None:
    family = family_doc()
    family["template"]["blocks"][0]["sql"] = "SELECT rate FROM t_rates_src WHERE cc = {{code}}"
    with pytest.raises(ViewError, match="quotes"):
        load_hubs(write_family(tmp_path, family))


def test_family_pages_go_with_a_parent_the_data_policy_hides(tmp_path: Path, rates_lake) -> None:
    from openua.policy import Policy, PolicyFile

    lake, source = rates_lake
    hidden = make_source("hidden-src", recipe={"kind": "http_json", "url": "https://x/", "key": ["cc"]})
    hub = hub_doc()
    hub["views"][0]["sources"] = ["hidden-src"]
    hub["views"][0]["headline"]["sql"] = "SELECT 1 AS usd FROM t_hidden_src"
    for block in hub["views"][0]["blocks"]:
        block["sql"] = "SELECT 1 AS n, 1 AS cc, 1 AS rate FROM t_hidden_src"
    catalog = Catalog([source, hidden], policy=Policy(PolicyFile.model_validate({"sources": {"hidden-src": {"off": "personal", "reason": TEXT}}})))
    service = ViewService(write_family(tmp_path, family_doc(), hub), lake, lambda: catalog)
    with pytest.raises(KeyError):
        service.view("rate-usd")
    assert service.hub("money")["behind"] == []


# ---------------------------------------------------------------- a real page on what its publishers send now
def test_the_state_registers_page_reads_what_its_publishers_send_now(tmp_path: Path) -> None:
    """The Property Fund's file lost its column with the legal form, so nothing here may count on it."""
    root = Path(__file__).parents[1]
    catalog, lake = Catalog.load(root / "catalog"), Lake(tmp_path / "lake.duckdb", tmp_path / "snapshots")
    rows = {
        "fdmu-state-property-register": {
            "№ з/п": "1", "Повне найменування": "ДЕРЖАВНЕ ПІДПРИЄМСТВО \"ЗРАЗОК\"", "Код суб'єкта управління": "1",
            "Назва суб'єкта управління": "ФОНД ДЕРЖАВНОГО МАЙНА УКРАЇНИ",
        },
        "diia-guide-admin-services-registry": {
            "identifier": "1", "applicant_type": "Юридична особа", "costs": "Безоплатне надання", "thematic_area": "Земля",
        },
        "nazk-transparency-register-lobbyists": {
            "guid": "1", "name": "Асоціація Зразок", "isActive": True, "subjectType": 2, "periodYear": 2026,
            "submissionDate": "2026-07-29T07:14:04+00:00",
        },
    }
    for source_id, row in rows.items():
        lake.ingest(catalog.require(source_id), [row])
    register = catalog.require("fdmu-state-property-register")
    assert set(register.sample_fields) <= set(rows[register.id])
    page = ViewService(root / "views", lake, lambda: catalog).view("government-registers")
    assert [block["title"]["en"] for block in page["blocks"] if not block["rows"]] == []
    first = page["blocks"][0]
    assert first["rows"] == [{"services": 1, "free_services": 1, "lobbyists": 1}]
    assert first["title"]["en"] == "Public services and lobbyists"  # named after what it still counts
    preview = render_preview(lake, register)
    assert preview["items"][0]["title"] == "ДП «ЗРАЗОК»"


# ---------------------------------------------------------------------- the winners page on a large lake
WINNERS_SOURCE = "prozorro-tenders-latest"


def _tender(n: int, amount: float | None, **changes: Any) -> dict[str, Any]:
    won = (dt.datetime.now(dt.UTC) - dt.timedelta(days=changes.pop("days", 1), minutes=n)).isoformat()
    award = {"status": "active", "date": won, "value": {"amount": amount, "currency": changes.pop("currency", "UAH")},
             "suppliers": changes.pop("suppliers", [{"name": f"ТОВ «Переможець {n}»", "scale": changes.pop("scale", "micro")}])}
    return {"id": f"id-{n}", "title": f"Папір {n}", "tenderID": f"UA-{n}", "status": "complete", "procurementMethodType": "belowThreshold",
            "procuringEntity": {"name": f"Школа {n}"}, "value": {"amount": 1000.0}, "awards": [award], **changes}


@pytest.fixture
def winners(tmp_path: Path):
    catalog = Catalog.load(ROOT / "catalog")
    lake = Lake(tmp_path / "lake.duckdb", tmp_path / "snapshots", policy=catalog.policy)
    lake.ingest(catalog.require(WINNERS_SOURCE), [
        _tender(1, 800.0), _tender(2, 500.0, scale="large"),
        _tender(3, 9000.0, procurementMethodType="reporting"),  # a direct deal: big, but nobody competed
        _tender(4, 7000.0, days=9), _tender(5, 7000.0, currency="USD"), _tender(6, 7000.0, status="cancelled"),
        _tender(7, 7000.0, suppliers=[]), _tender(8, None), _tender(9, 1.0, awards=None), _tender(10, 1.0, awards=[]),
        {k: v for k, v in _tender(11, 1.0).items() if k != "awards"},
    ])
    yield ViewService(ROOT / "views", lake, lambda: catalog, cache_seconds=0)
    lake.close()


def test_the_winners_page_counts_only_this_weeks_wins_in_hryvnias(winners: ViewService) -> None:
    page = winners.view("tenders-winners")
    assert page["headline"]["value"] == 800
    totals, latest, biggest = (b["rows"] for b in page["blocks"])
    assert (totals[0]["wins"], totals[0]["companies"], totals[0]["total"]) == (3, 3, 10300)
    assert totals[0]["small_share"] == pytest.approx(200 / 3) and totals[0]["savings"] == pytest.approx(35)
    assert [(r["amount"], r["buyer"], r["supplier"], r["saved"]) for r in latest] == [
        (800, "Школа 1", "ТОВ «Переможець 1»", pytest.approx(20)), (500, "Школа 2", "ТОВ «Переможець 2»", pytest.approx(50))]
    assert [(r["amount"], r["kind"]) for r in biggest] == [(9000, "direct"), (800, "tender"), (500, "tender")]


def test_the_winners_page_reads_each_tender_once(winners: ViewService) -> None:
    """A tender is up to 2 MB of JSON. Parsed again for every field it took over 5 GB, more than the engine may use."""
    view = winners._view_by_id["tenders-winners"][1]
    for sql in (view.headline.sql, *(b.sql for b in view.blocks)):
        assert sql.count("(data, ") == 1 and "r AS MATERIALIZED" in sql


def test_the_log_names_the_block_that_failed(winners: ViewService, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture) -> None:
    view = winners._view_by_id["tenders-winners"][1]
    rows = winners._rows

    def fail(sql: str, limit: int) -> Any:
        if sql == view.blocks[1].sql:
            raise QueryFailed("out of memory")
        return rows(sql, limit)

    monkeypatch.setattr(winners, "_rows", fail)
    assert winners.view("tenders-winners")["blocks"][1]["unavailable"] is True
    assert "block 2 of tenders-winners (Latest competitive wins) failed: out of memory" in caplog.text
