"""The period a file is for, read from its name, its title or a caption (recipe option ``period``)."""

from __future__ import annotations

import httpx
import pytest
import respx

from openua.asof import parse_period
from openua.config import Settings
from openua.http import Http
from openua.recipes import fetch_source
from openua.recipes.period import read_period

from .conftest import make_source


@pytest.fixture
def http() -> Http:
    return Http(timeout=5.0, user_agent="test", retries=0, min_interval=0)


@pytest.mark.parametrize(("text", "period"), [
    ("Дані щодо кількості безробітних за січень-вересень 2026 року", "2026-09"),
    ("Дані за січень – березень 2026 року ", "2026-03"),
    ("Форма 1 (серпень 2026).json", "2026-08"),
    ("Середня місячна зарплата по регіонах України у\xa0жовтні\xa02026 (грн.)", "2026-10"),
    ("станом на 1 листопада 2026 року", "2026-11"),
    ("2-sichen-veresen-2026.xlsx", "2026-09"),
    ("1-sichen-kviten-2026.xlsx", "2026-04"),
    ("January-October 2026", "2026-10"),
    ("Дані за 2025 рік", "2025"),
    ("Енергобаланс за I квартал 2026", "2026-Q1"),
    ("станом на 01.10.2026", "2026-10-01"),
])
def test_reads_the_last_month_named_before_a_year(text: str, period: str) -> None:
    assert read_period(text) == period
    assert parse_period(period) is not None  # the views read it as a date


@pytest.mark.parametrize("text", ["", "Перелік вакансій", "data.xlsx", "Червоноград"])
def test_no_period_when_the_text_names_none(text: str) -> None:
    assert read_period(text) is None


def _ckan(name: str, url: str, modified: str = "2026-10-14T11:16:18") -> None:
    resource = {"name": name, "format": "CSV", "url": url, "last_modified": modified}
    respx.get("https://data.test/api/3/action/package_show").mock(
        return_value=httpx.Response(200, json={"success": True, "result": {"title": "T", "resources": [resource]}}))
    respx.get(url).mock(return_value=httpx.Response(200, content="region,n\nКиїв,5\nЛьвів,3\n".encode()))


def _ckan_source(period: dict) -> object:
    return make_source("dcz", recipe={"kind": "ckan", "ckan": {"base_url": "https://data.test", "package_id": "p"}, "period": period})


@respx.mock
async def test_ckan_stamps_the_period_from_the_resource_title(http: Http, settings: Settings) -> None:
    _ckan("Дані за січень-вересень 2026 року", "https://data.test/f/2-sichen-veresen-2026.csv")
    result = await fetch_source(_ckan_source({"from": "resource_name"}), http, settings)
    assert [r["period"] for r in result.records] == ["2026-09", "2026-09"]
    assert result.records[0]["region"] == "Київ"


@respx.mock
async def test_ckan_reads_the_file_name_or_the_publication_day(http: Http, settings: Settings) -> None:
    _ckan("Дані", "https://data.test/f/2-sichen-cherven-2026.csv")
    by_file = await fetch_source(_ckan_source({"from": "file_name", "field": "month"}), http, settings)
    assert by_file.records[0]["month"] == "2026-06"
    published = await fetch_source(_ckan_source({"from": "published"}), http, settings)
    assert published.records[0]["period"] == "2026-10-14"


@respx.mock
async def test_html_reads_the_period_from_a_caption(http: Http, settings: Settings) -> None:
    page = "<table><caption>Зарплата у жовтні 2026 (грн.)</caption><tr><td>Київ</td><td>40000</td></tr></table>"
    respx.get("https://example.test/wages").mock(return_value=httpx.Response(200, text=page))
    respx.get("https://example.test/robots.txt").mock(return_value=httpx.Response(404))
    source = make_source("wages", recipe={"kind": "html", "url": "https://example.test/wages",
                                          "selectors": {"rows": "tr", "fields": {"region": "td:nth-child(1)"}},
                                          "period": {"from": "css", "css": "table caption"}})
    result = await fetch_source(source, http, settings)
    assert result.records == [{"region": "Київ", "period": "2026-10"}]


@respx.mock
async def test_an_unreadable_period_leaves_the_field_empty(http: Http, settings: Settings) -> None:
    _ckan("Дані без місяця", "https://data.test/f/data.csv")
    result = await fetch_source(_ckan_source({"from": "resource_name"}), http, settings)
    assert len(result.records) == 2 and all(r["period"] is None for r in result.records)


def test_css_needs_a_selector() -> None:
    with pytest.raises(ValueError):
        make_source("x", recipe={"kind": "html", "url": "https://example.test/", "period": {"from": "css"}})
