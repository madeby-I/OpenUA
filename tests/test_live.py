"""The live site as the MCP tools' backend: a stand-in site on this computer, the sample replaced by a stub."""

from __future__ import annotations

import datetime as dt
import json
import threading
import time
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, ClassVar

import pytest

from openua import demo, live, standalone
from openua.catalog import Catalog
from openua.config import PROJECT_ROOT
from openua.mcp_server import build_server

NOW = dt.datetime.now(dt.UTC).replace(tzinfo=None).isoformat(timespec="seconds")
SOURCE = {
    "id": "src-a", "name": "Exchange rates", "category": "finance", "status": "live", "fetchable": True,
    "typed_table": "t_src_a", "policy": {"shown": True}, "state": {"total_records": 45, "last_fetch_at": NOW, "last_success_at": NOW},
}
HUB = {"id": "economy", "title": {"uk": "Економіка", "en": "Economy"}}
PAGE = {"id": "economy-inflation", "updated": NOW, "blocks": [], "headline": {"value": 12.0, "as_of": {"value": "2026-11"}},
        "sources": [{"id": "src-a", "updated": NOW}]}
SITE = {
    "stats": {"sources": 1, "updated": NOW},
    "hubs": [HUB],
    "hubs/economy": {**HUB, "tiles": [{"id": "economy-inflation", "title": {"en": "Inflation"}, "summary": {"en": "Prices"}}]},
    "views/economy-inflation": PAGE,
    "sources": [SOURCE],
    "sources/src-a": {**SOURCE, "sample": [{"key": "1", "data": {"rate": 44.8}}]},
    "checks": {"src-a": NOW},
}
CALLS: list[tuple[str, tuple[Any, ...]]] = [
    ("lake_stats", ()), ("list_views", ()), ("view", ("economy-inflation",)), ("list_sources", ("", "")),
    ("describe_source", ("src-a",)), ("categories", ()), ("get_records", ("src-a", 25, "")),
]


class Site(BaseHTTPRequestHandler):
    mode = "up"
    asked: ClassVar[list[str]] = []

    def do_GET(self) -> None:
        self.asked.append(self.path)
        if self.mode == "slow":
            time.sleep(0.6)
        path = self.path.removeprefix("/api/")
        status, body = (200, json.dumps(SITE[path])) if path in SITE else (404, "{}")
        if self.mode in {"broken", "nonsense", "redirect"}:
            status, body = {"broken": (503, "{}"), "nonsense": (200, '{"hello": 1}'), "redirect": (302, "")}[self.mode]
        self.send_response(status)
        if status == 302:
            self.send_header("Location", "http://example.invalid/")
        self.end_headers()
        self.wfile.write(body.encode())

    def log_message(self, *args: object) -> None: ...


@pytest.fixture(scope="module")
def address() -> Iterator[str]:
    server = ThreadingHTTPServer(("127.0.0.1", 0), Site)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{server.server_address[1]}"
    server.shutdown()


@pytest.fixture(autouse=True)
def site_is_up() -> None:
    Site.mode, Site.asked = "up", []


class Stub:
    """Stands for the sample or the running server: says which tool it was asked."""

    def __init__(self, name: str) -> None:
        self.name = name

    async def backend(self) -> Stub:
        return self

    def __getattr__(self, tool: str) -> Any:
        async def call(*_: Any) -> dict[str, str]:
            return {"by": self.name, "tool": tool}

        return call


def chooser(site: str | None, timeout: float = 5.0) -> standalone.ServerOrSample:
    backend = live.LiveBackend(site, timeout) if site else None
    return standalone.ServerOrSample("http://127.0.0.1:1", Stub("sample"), backend)


def first(answer: Any) -> dict[str, Any]:
    return answer[0] if isinstance(answer, list) else answer


@pytest.mark.parametrize(("tool", "args"), CALLS)
async def test_the_live_site_answers_and_says_how_old_it_is(address: str, tool: str, args: tuple[Any, ...]) -> None:
    answer = first(await getattr(chooser(address), tool)(*args))
    verb = "checked" if tool in {"view", "describe_source", "get_records"} else "updated"
    assert answer["answered_from"].startswith(f"live site {address}, {verb} {NOW[:10]}")
    assert "min ago" in answer["answered_from"] and "by" not in answer
    assert all("?" not in path for path in Site.asked)


async def test_the_answers_keep_their_shape(address: str) -> None:
    tools = chooser(address)
    assert "headline number dated 2026-11" in (await tools.view("economy-inflation"))["answered_from"]
    assert (await tools.list_views())[0]["view_id"] == "economy-inflation"
    assert (await tools.list_sources("exchange", "finance"))["sources"][0]["records"] == 45
    assert (await tools.list_sources("", "health"))["total"] == 0
    records = await tools.get_records("src-a", 25, "")
    assert records["total"] == 45 and records["records"][0]["data"] == {"rate": 44.8}
    assert "1 of 45" in records["answered_from"]
    assert await tools.categories() == [{"answered_from": (await tools.categories())[0]["answered_from"],
                                         "category": "finance", "sources": 1, "with_data": 1}]


@pytest.mark.parametrize("mode", ["down", "slow", "broken", "nonsense", "redirect"])
@pytest.mark.parametrize(("tool", "args"), CALLS)
async def test_the_sample_answers_whole_when_the_site_does_not(address: str, mode: str, tool: str, args: tuple[Any, ...]) -> None:
    Site.mode = mode
    tools = chooser("http://127.0.0.1:1" if mode == "down" else address, 0.2 if mode == "slow" else 5.0)
    answer = await getattr(tools, tool)(*args)
    assert answer["by"] == "sample" and answer["tool"] == tool
    assert answer["answered_from"].startswith(f"bundled sample taken {standalone.sample_date()}, not live data.")
    assert "did not answer" in answer["answered_from"] and "openua serve" in answer["answered_from"]


async def test_no_page_list_is_half_live(address: str, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delitem(SITE, "hubs/economy")
    answer = await chooser(address).list_views()
    assert answer["by"] == "sample" and "cannot answer this" in answer["answered_from"]


@pytest.mark.parametrize(("tool", "args"), [
    ("search_records", ("secret words", 25)), ("query_sql", ("SELECT 1", 10)), ("fetch_now", ("src-a",)),
    ("get_records", ("src-a", 25, "secret words")), ("describe_source", ("secret words",)), ("view", ("a?b",)),
])
async def test_nothing_typed_is_sent_to_the_site(address: str, tool: str, args: tuple[Any, ...]) -> None:
    answer = await getattr(chooser(address), tool)(*args)
    assert answer["by"] == "sample" and "cannot answer this" in answer["answered_from"]
    assert Site.asked == []


async def test_a_pulled_source_is_named_on_later_sample_answers(address: str) -> None:
    tools = chooser(address)
    await tools.fetch_now("src-a")
    assert "fetch_now pulled just now (src-a)" in (await tools.query_sql("SELECT 1", 1))["answered_from"]


async def test_answers_are_kept_for_a_minute_and_one_failure_is_retried_once(address: str) -> None:
    tools = chooser(address)
    await tools.lake_stats()
    await tools.lake_stats()
    assert Site.asked == ["/api/stats"]
    Site.mode, Site.asked = "slow", []
    await chooser(address, 0.2).lake_stats()
    assert Site.asked == ["/api/stats"] * 2


async def test_an_answer_over_the_size_limit_is_refused(address: str, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(live, "MAX_BYTES", 5)
    assert (await chooser(address).lake_stats())["by"] == "sample"


def ago(**past: float) -> str:
    return (dt.datetime.now(dt.UTC) - dt.timedelta(**past)).replace(tzinfo=None).isoformat(timespec="seconds")


def old_page(monkeypatch: pytest.MonkeyPatch, sources: dict[str, str]) -> None:
    """A page and a source the site has not sent again for ten hours."""
    floor = ago(hours=10)
    state = {**SOURCE["state"], "last_fetch_at": floor, "last_success_at": floor, "last_change_at": ago(days=1)}
    monkeypatch.setitem(SITE, "views/economy-inflation", {**PAGE, "updated": floor, "sources": [{"id": i, "updated": floor} for i in sources]})
    monkeypatch.setitem(SITE, "sources", [{**SOURCE, "state": state}])
    monkeypatch.setitem(SITE, "sources/src-a", {**SITE["sources/src-a"], "state": state})
    monkeypatch.setitem(SITE, "checks", sources)


async def test_the_check_time_comes_from_the_checks_list(address: str, monkeypatch: pytest.MonkeyPatch) -> None:
    fresh = ago(minutes=15)
    old_page(monkeypatch, {"src-a": fresh})
    tools = chooser(address)
    for line in ((await tools.describe_source("src-a"))["answered_from"], (await tools.get_records("src-a", 5, ""))["answered_from"]):
        assert "checked " in line and "15 min ago; data last changed " in line and "10 h" not in line
    page = (await tools.view("economy-inflation"))["answered_from"]
    assert "checked " in page and "15 min ago; headline number dated" in page and "older" not in page
    assert (await tools.list_sources("", ""))["sources"][0]["last_fetch_at"] == fresh


async def test_a_stale_source_on_a_page_is_named(address: str, monkeypatch: pytest.MonkeyPatch) -> None:
    old_page(monkeypatch, {"src-a": ago(minutes=15), "src-b": ago(minutes=20), "src-old": ago(days=2, minutes=5)})
    line = (await chooser(address).view("economy-inflation"))["answered_from"]
    assert "15 min ago" in line or "20 min ago" in line
    assert "; older: src-old 10 h ago" in line  # its own 10 h is later than the list's 2 days


async def test_without_the_checks_list_nothing_is_called_checked(address: str, monkeypatch: pytest.MonkeyPatch) -> None:
    old_page(monkeypatch, {"src-a": NOW})
    monkeypatch.delitem(SITE, "checks")
    tools = chooser(address)
    for answer in (await tools.describe_source("src-a"), await tools.view("economy-inflation")):
        assert "last changed " in answer["answered_from"] and "checked" not in answer["answered_from"]
        assert "10 h ago" in answer["answered_from"] and "by" not in answer


async def test_statistics_stay_small_with_a_thousand_sources() -> None:
    class Many:
        async def lake_stats(self) -> dict[str, Any]:
            rows = [{"source_id": f"source-number-{n}", "records": n} for n in range(1000)]
            return {"sources": 1000, "lake": {"records": 5, "per_source": rows}, "scheduler": {"running": True, "upcoming": rows}}

    result = await build_server(Many()).call_tool("lake_stats", {})
    text = result.content[0].text
    assert len(text) < 10_000 and "per_source" not in text and "upcoming" not in text
    assert json.loads(text)["lake"] == {"records": 5}


async def test_the_sample_is_unpacked_only_when_it_is_needed(tmp_path: Path) -> None:
    sample = standalone.Sample(tmp_path)
    await sample.close()
    assert not list(tmp_path.iterdir())


def test_an_install_stopped_half_way_is_done_again(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    catalog = Catalog.load(PROJECT_ROOT / "catalog")

    def stopped(*_: object) -> None:
        (tmp_path / "lake.duckdb").write_bytes(b"")
        raise KeyboardInterrupt

    with monkeypatch.context() as patch:
        patch.setattr(demo, "_copy_snapshots", stopped)
        with pytest.raises(KeyboardInterrupt):
            demo.install(demo.DEMO_DIR, tmp_path, catalog)
    (tmp_path / "lake.duckdb").unlink()
    assert demo.install(demo.DEMO_DIR, tmp_path, catalog)["records"]


async def test_switched_off(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("OPENUA_LIVE", "0")
    assert live.site_url() == "" and standalone.live_backend() is None
    assert "live site" not in standalone.sample_note()
    answer = await chooser(None).lake_stats()
    assert answer["by"] == "sample" and "OPENUA_LIVE=0" in answer["answered_from"]
    assert Site.asked == []


def test_the_site_address(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("OPENUA_LIVE", raising=False)
    monkeypatch.delenv("OPENUA_LIVE_URL", raising=False)
    assert live.site_url() == "https://openua.pages.dev"
    monkeypatch.setenv("OPENUA_LIVE_URL", "http://127.0.0.1:9/")
    assert live.site_url() == "http://127.0.0.1:9"


@pytest.mark.parametrize(("tool", "args"), CALLS)
async def test_an_own_server_wins(address: str, monkeypatch: pytest.MonkeyPatch, tool: str, args: tuple[Any, ...]) -> None:
    async def up(_: standalone.ServerOrSample) -> bool:
        return True

    monkeypatch.setattr(standalone.ServerOrSample, "_server_answers", up)
    tools = chooser(address)
    tools._remote = Stub("server")
    assert await getattr(tools, tool)(*args) == {"by": "server", "tool": tool}
    assert Site.asked == []


async def test_the_body_carries_the_times_of_the_checks_list(address: str, monkeypatch: pytest.MonkeyPatch) -> None:
    fresh = ago(minutes=15)
    old_page(monkeypatch, {"src-a": fresh})
    floor = SITE["views/economy-inflation"]["updated"]
    monkeypatch.setitem(SITE, "views/economy-inflation", {
        **SITE["views/economy-inflation"], "headline": {**PAGE["headline"], "checked": floor, "source": {"id": "src-a"}},
        "blocks": [{"checked": floor, "checked_source": "src-a", "rows": [{"updated": floor}]}]})
    tools = chooser(address)
    for _ in range(2):  # the second answer comes from the kept copy
        page = await tools.view("economy-inflation")
        assert page["headline"]["checked"] == page["blocks"][0]["checked"] == fresh
        assert page["sources"][0]["updated"] == page["updated"] == fresh
        assert page["blocks"][0]["rows"] == [{"updated": floor}]
        state = (await tools.describe_source("src-a"))["state"]
        assert state["last_success_at"] == state["last_fetch_at"] == fresh
    kept = tools._live._kept
    assert kept["views/economy-inflation"][1]["headline"]["checked"] == floor
    assert kept["sources/src-a"][1]["state"]["last_success_at"] == floor
