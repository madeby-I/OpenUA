"""robots.txt rules (RFC 9309) and the html recipe honouring them."""

from __future__ import annotations

import logging

import httpx
import pytest
import respx

from openua.config import Settings
from openua.http import Http
from openua.recipes import RecipeError, fetch_source
from openua.robots import Robots, from_response, product_token

from .conftest import make_source

UA = "OpenUA/0.1 (+https://github.com/example/openua)"
TEXT = """
User-agent: *
Disallow: /private/
Allow: /private/open
Disallow: /*.pdf$

User-agent: OpenUA
User-agent: other-bot
Disallow: /prices
Allow: /prices/public
"""


def test_product_token() -> None:
    assert product_token(UA) == "openua"


def test_own_group_wins_over_star() -> None:
    robots = Robots.parse(TEXT)
    assert robots.allowed("openua", "https://x.test/private/secret")  # the star group does not apply to us
    assert not robots.allowed("openua", "https://x.test/prices?city=1")
    assert robots.allowed("openua", "https://x.test/prices/public/today")  # longest match wins


def test_star_group_wildcards_and_ties() -> None:
    robots = Robots.parse(TEXT)
    assert not robots.allowed("somebot", "https://x.test/private/a")
    assert robots.allowed("somebot", "https://x.test/private/open")
    assert not robots.allowed("somebot", "https://x.test/files/report.pdf")
    assert robots.allowed("somebot", "https://x.test/files/report.pdf?x=1")  # $ anchors the end
    assert Robots.parse("User-agent: *\nDisallow:\n").allowed("openua", "https://x.test/anything")


def test_status_rules() -> None:
    assert from_response(404, "").allowed("openua", "https://x.test/a")
    assert not from_response(503, "").allowed("openua", "https://x.test/a")


@pytest.mark.asyncio
@respx.mock
async def test_html_recipe_honours_robots(settings: Settings, caplog: pytest.LogCaptureFixture) -> None:
    from dataclasses import replace

    settings = replace(settings, user_agent=UA)
    robots = respx.get("https://shop.test/robots.txt").mock(return_value=httpx.Response(200, text="User-agent: *\nDisallow: /catalog\n"))
    page = respx.get("https://shop.test/catalog").mock(return_value=httpx.Response(200, text="<table><tr><th>a</th></tr></table>"))
    respx.get("https://shop.test/news").mock(return_value=httpx.Response(200, text="<table><tr><th>a</th></tr><tr><td>1</td></tr></table>"))
    http = Http(min_interval=0)
    try:
        blocked = make_source("shop-catalog", recipe={"kind": "html", "url": "https://shop.test/catalog", "selectors": {"rows": "table tr"}})
        with caplog.at_level(logging.WARNING, logger="openua.robots"), pytest.raises(RecipeError, match=r"robots\.txt"):
            await fetch_source(blocked, http, settings)
        assert not page.called
        assert "not fetched" in caplog.text
        allowed = make_source("shop-news", recipe={"kind": "html", "url": "https://shop.test/news", "selectors": {"rows": "table tr"}})
        result = await fetch_source(allowed, http, settings)
        assert result.records == [{"a": "1"}]
        assert robots.call_count == 1  # cached per host
    finally:
        await http.aclose()


@pytest.mark.asyncio
@respx.mock
async def test_unreachable_robots_means_no_crawl(settings: Settings) -> None:
    respx.get("https://down.test/robots.txt").mock(side_effect=httpx.ConnectError("boom"))
    page = respx.get("https://down.test/page").mock(return_value=httpx.Response(200, text="<table></table>"))
    http = Http(min_interval=0, retries=0)
    try:
        source = make_source("down", recipe={"kind": "html", "url": "https://down.test/page", "selectors": {"rows": "tr"}})
        with pytest.raises(RecipeError, match=r"robots\.txt"):
            await fetch_source(source, http, settings)
        assert not page.called
    finally:
        await http.aclose()
