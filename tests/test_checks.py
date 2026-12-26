"""Checking often without downloading often (openua/checks.py, openua/datasets.py)."""

from __future__ import annotations

import datetime as dt
import json
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import httpx
import pytest

from openua.catalog import Catalog, Source
from openua.checks import DAY, Memo, check_interval, next_check
from openua.config import Settings
from openua.http import Http
from openua.lake import Lake
from openua.scheduler import Scheduler

from .conftest import make_source

ROWS = [{"id": i, "v": "a"} for i in range(20)]
MB = 1_000_000


class Site:
    """A pretend publisher: answers through ``reply`` and remembers what it was asked."""

    def __init__(self, reply: Callable[[httpx.Request], httpx.Response]) -> None:
        self.reply = reply
        self.asked: list[httpx.Request] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.asked.append(request)
        return self.reply(request)

    def paths(self) -> list[str]:
        return [r.url.path.rsplit("/", 1)[-1] for r in self.asked]


@pytest.fixture
def lake(tmp_path: Path) -> Iterator[Lake]:
    lake = Lake(tmp_path / "l.duckdb", tmp_path / "snaps")
    yield lake
    lake.close()


def engine(lake: Lake, settings: Settings, site: Site, *sources: Source, every: int = 900) -> Scheduler:
    http = Http(min_interval=0, host_intervals={}, retries=0)
    http._client = httpx.AsyncClient(transport=httpx.MockTransport(site), follow_redirects=True)
    return Scheduler(Catalog(list(sources)), lake, http, Settings(**{**settings.__dict__, "check_seconds": every}))


def with_etag(rows: list[dict[str, Any]], tag: str = '"v1"') -> Callable[[httpx.Request], httpx.Response]:
    def reply(request: httpx.Request) -> httpx.Response:
        if request.headers.get("if-none-match") == tag:
            return httpx.Response(304)
        return httpx.Response(200, json=rows, headers={"etag": tag})
    return reply


# ---------------------------------------------------------------------------- one source
async def test_a_304_keeps_the_data_and_moves_the_check_time(lake: Lake, settings: Settings) -> None:
    source, site = make_source(), Site(with_etag(ROWS))
    scheduler = engine(lake, settings, site, source)
    first = await scheduler.fetch_source(source, check=True)
    before = lake.source_state(source.id)
    again = await scheduler.fetch_source(source, check=True)
    after = lake.source_state(source.id)
    assert (first["status"], first["new"]) == ("ok", 20)
    assert (again["status"], again["records"], again["unchanged"]) == ("ok", 20, True)
    assert after["last_success_at"] > before["last_success_at"]
    assert (after["last_count"], after["total_records"]) == (20, 20)
    assert len(lake.recent_fetches(10, source.id)) == 1  # the log keeps pulls that brought news


async def test_changed_data_is_read_in_full(lake: Lake, settings: Settings) -> None:
    source, site = make_source(), Site(with_etag(ROWS))
    scheduler = engine(lake, settings, site, source)
    await scheduler.fetch_source(source, check=True)
    site.reply = with_etag([*ROWS, {"id": 99, "v": "new"}], '"v2"')
    result = await scheduler.fetch_source(source, check=True)
    assert (result["records"], result["new"]) == (21, 1)
    assert (await scheduler.fetch_source(source, check=True))["unchanged"]  # and the new version is the one remembered


async def test_the_same_bytes_are_not_processed_again(lake: Lake, settings: Settings, monkeypatch: pytest.MonkeyPatch) -> None:
    source, site = make_source(), Site(lambda _: httpx.Response(200, json=ROWS))
    scheduler = engine(lake, settings, site, source)
    await scheduler.fetch_source(source, check=True)
    monkeypatch.setattr(lake, "ingest", lambda *a, **k: pytest.fail("stored the same data again"))
    assert (await scheduler.fetch_source(source, check=True))["unchanged"]


async def test_a_manual_pull_always_reads_the_data(lake: Lake, settings: Settings) -> None:
    source, site = make_source(), Site(with_etag(ROWS))
    scheduler = engine(lake, settings, site, source)
    await scheduler.fetch_source(source, check=True)
    await scheduler.fetch_by_id(source.id)
    assert "if-none-match" not in site.asked[-1].headers


async def test_a_changed_recipe_or_an_old_copy_is_read_in_full(lake: Lake, settings: Settings) -> None:
    source, site = make_source(), Site(with_etag(ROWS))
    scheduler = engine(lake, settings, site, source)
    await scheduler.fetch_source(source, check=True)
    changed = make_source(recipe={"kind": "http_json", "url": "https://example.test/a.json", "key": ["id", "v"]})
    assert scheduler._usable_memo(source) and not scheduler._usable_memo(changed)
    old = (dt.datetime.fromisoformat(scheduler.memos[source.id].stored_at) - dt.timedelta(days=1, minutes=1)).isoformat()
    scheduler.memos[source.id] = Memo(**{**scheduler.memos[source.id].__dict__, "stored_at": old})
    assert scheduler._usable_memo(source) is None


async def test_many_pages_are_always_read_in_full(lake: Lake, settings: Settings) -> None:
    def reply(request: httpx.Request) -> httpx.Response:
        page = int(request.url.params["page"])
        return httpx.Response(200, json=ROWS[:10] if page == 1 else ROWS[10:] if page == 2 else [], headers={"etag": f'"{page}"'})
    source = make_source(recipe={"kind": "http_json", "url": "https://example.test/a", "key": ["id"], "pagination": {"type": "page", "max_pages": 2}})
    site = Site(reply)
    scheduler = engine(lake, settings, site, source)
    await scheduler.fetch_source(source, check=True)
    result = await scheduler.fetch_source(source, check=True)
    assert result["records"] == 20
    assert not any("if-none-match" in r.headers for r in site.asked)


async def test_a_held_pull_is_not_remembered_as_good(lake: Lake, settings: Settings) -> None:
    source, site = make_source(), Site(lambda _: httpx.Response(200, json=ROWS))
    scheduler = engine(lake, settings, site, source)
    await scheduler.fetch_source(source, check=True)
    site.reply = lambda _: httpx.Response(200, json=ROWS[:2])
    assert (await scheduler.fetch_source(source, check=True))["status"] == "held"
    assert (await scheduler.fetch_source(source, check=True))["status"] == "held"
    site.reply = lambda _: httpx.Response(200, json=ROWS)  # the publisher repaired the file
    assert (await scheduler.fetch_source(source, check=True))["unchanged"]
    assert lake.source_state(source.id)["last_status"] == "ok"
    assert [f["status"] for f in lake.recent_fetches(10, source.id)] == ["ok", "held", "held", "ok"]


async def test_an_error_page_is_an_error_and_recovery_clears_it(lake: Lake, settings: Settings) -> None:
    source, site = make_source(), Site(with_etag(ROWS))
    scheduler = engine(lake, settings, site, source)
    await scheduler.fetch_source(source, check=True)
    site.reply = lambda _: httpx.Response(500, text="down")
    assert (await scheduler.fetch_source(source, check=True))["status"] == "error"
    site.reply = with_etag(ROWS)
    assert (await scheduler.fetch_source(source, check=True))["unchanged"]
    state = lake.source_state(source.id)
    assert (state["last_status"], state["last_error"], state["consecutive_failures"]) == ("ok", None, 0)


async def test_memos_survive_a_restart_and_hold_no_address(lake: Lake, settings: Settings) -> None:
    source = make_source(recipe={"kind": "http_json", "url": "https://example.test/a.json?token=secret", "key": ["id"]})
    site = Site(with_etag(ROWS))
    await engine(lake, settings, site, source).fetch_source(source, check=True)
    assert "secret" not in json.dumps(lake.all_checks())
    assert (await engine(lake, settings, site, source).fetch_source(source, check=True))["unchanged"]


# ---------------------------------------------------------------------------- how often
def test_interval_is_the_setting_unless_that_is_unfair() -> None:
    def wait(memo: Memo | None = None, refresh: int = 7 * DAY, every: int = 900, host: str = "x.test") -> int:
        return check_interval(refresh, every, memo, host, 200 * MB)
    assert wait() == 900
    assert wait(every=0) == 7 * DAY  # off: the catalog's own interval
    assert wait(refresh=300) == 300  # never slower than the catalog
    assert wait(Memo(requests=1, average_bytes=2 * MB)) == 900
    assert wait(Memo(requests=1, average_bytes=20 * MB)) == 8_640
    assert wait(Memo(requests=1, average_bytes=20 * MB), refresh=3_600) == 3_600
    assert wait(Memo(requests=100)) == 900
    assert wait(Memo(requests=400)) == 3_429
    assert wait(Memo(pause=7_200)) == 7_200
    assert wait(host="comtradeapi.un.org") == 1_800
    assert wait(host="prozorro.gov.ua") == 3_600
    assert wait(Memo(average_bytes=2 * MB), host="overpass-api.de") == 2_160  # their own limit, shared by a dozen sources


def test_a_host_that_set_its_own_pace_is_never_asked_faster() -> None:
    """Not even by a source whose catalog interval is shorter, nor on an install without the common round."""
    def wait(host: str, refresh: int, every: int = 900) -> int:
        return check_interval(refresh, every, None, host, 200 * MB)
    assert wait("prozorro.gov.ua", refresh=1_800) == 3_600  # it answered hourly, refused every 30 and 15 minutes
    assert wait("prozorro.gov.ua", refresh=1_800, every=0) == 3_600
    assert wait("prozorro.gov.ua", refresh=10_800) == 3_600  # the round still checks a 3-hour source hourly
    # both refused us at 15 minutes and answered again after 8 hours of rest
    assert wait("www.apk-inform.com", refresh=DAY) == wait("www.delivery-auto.com", refresh=DAY) == 21_600


def test_every_source_keeps_its_place_in_the_round() -> None:
    quarter = dt.datetime(2026, 12, 25, 14, 0)

    def after(minutes: float, name: str = "x", interval: int = 900, on_page: bool = False) -> float:
        """Minutes past the quarter hour of the next check, for one started that many minutes past it."""
        started = quarter + dt.timedelta(minutes=minutes)
        return (next_check(started, interval, 900, name, on_page) - quarter).total_seconds() / 60
    assert after(9, on_page=True) == 24  # figures on pages are checked at :09, :24, :39 and :54
    assert after(12, on_page=True) == 24  # started late: the next one is on time, so nothing drifts
    assert after(9, on_page=True, interval=1_800) == 39
    places = [after(0, f"source-{i}") % 15 for i in range(300)]
    assert 0 <= min(places) < 0.5 and 7 < max(places) <= 7.5  # the others spread over the first half
    assert after(3, interval=300) == 8  # livelier than the round: its own interval
    assert next_check(quarter, 3_600, 0, "x", False) == quarter + dt.timedelta(hours=1)  # no round set


async def test_too_many_requests_slows_that_source_down_then_eases(lake: Lake, settings: Settings) -> None:
    source, site = make_source(), Site(with_etag(ROWS))
    scheduler = engine(lake, settings, site, source)
    await scheduler.fetch_source(source, check=True)
    assert scheduler.interval(source) == 900
    site.reply = lambda _: httpx.Response(429, headers={"retry-after": "5000"})
    result = await scheduler.fetch_source(source, check=True)
    assert (result["status"], result["retry_in_seconds"], scheduler.interval(source)) == ("error", 5_000, 5_000)
    site.reply = with_etag(ROWS)
    await scheduler.fetch_source(source, check=True)
    assert scheduler.interval(source) == 4_500


def statistics(changed: Callable[[], bool]) -> Site:
    """The statistics office: ``updatedAfter`` lists only what changed since, an empty answer means nothing did."""
    def reply(request: httpx.Request) -> httpx.Response:
        if "updatedAfter" in request.url.params and not changed():
            return httpx.Response(200, content=b"")
        return httpx.Response(200, json=ROWS)
    return Site(reply)


def table(url: str = "https://stat.gov.ua/api/sdmx/3.0/data/dataflow/SSSU/DF_CPI") -> Source:
    return make_source(recipe={"kind": "http_json", "url": url, "key": ["id"]}, refresh_seconds=7 * DAY)


async def test_a_table_is_read_only_when_the_publisher_lists_changes(lake: Lake, settings: Settings) -> None:
    news = False
    source, site = table(), statistics(lambda: news)
    scheduler = engine(lake, settings, site, source)
    await scheduler.fetch_source(source, check=True)
    site.asked.clear()
    assert (await scheduler.fetch_source(source, check=True))["unchanged"]
    assert ["updatedAfter" in r.url.params for r in site.asked] == [True]
    asked_since = dt.datetime.fromisoformat(site.asked[0].url.params["updatedAfter"].rstrip("Z"))
    assert dt.datetime.fromisoformat(scheduler.memos[source.id].stored_at) - asked_since == dt.timedelta(hours=6)
    news = True
    site.asked.clear()
    await scheduler.fetch_source(source, check=True)
    assert ["updatedAfter" in r.url.params for r in site.asked] == [True, False]  # something changed: read the table


async def test_only_that_publisher_gets_the_changes_question(lake: Lake, settings: Settings) -> None:
    source, site = table("https://other.test/api/sdmx/3.0/data/x"), statistics(lambda: False)
    scheduler = engine(lake, settings, site, source)
    await scheduler.fetch_source(source, check=True)
    await scheduler.fetch_source(source, check=True)
    assert not any("updatedAfter" in r.url.params for r in site.asked)


async def test_a_shorter_interval_applies_to_checks_already_planned(lake: Lake, settings: Settings) -> None:
    source, site = make_source(refresh_seconds=7 * DAY), Site(with_etag(ROWS))
    await engine(lake, settings, site, source, every=0).fetch_source(source, check=True)
    later = dt.datetime.now(dt.UTC).replace(tzinfo=None) + dt.timedelta(minutes=26)  # a round and its first half
    assert engine(lake, settings, site, source, every=0).due_sources(later) == []
    assert engine(lake, settings, site, source).due_sources(later) == [source]


# ---------------------------------------------------------------------------- open-data portals
def portal(changed: dict[str, str], file_host: str = "data.gov.ua") -> Site:
    def reply(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("package_search"):
            rows = [{"id": k, "name": k, "metadata_modified": f"{v}.597Z"} for k, v in changed.items()]
            return httpx.Response(200, json={"success": True, "result": {"results": rows}})
        if request.url.path.endswith("package_show"):
            card = {"metadata_modified": f"{changed[request.url.params['id']]}.597123",
                    "resources": [{"id": "r", "format": "JSON", "url": f"https://{file_host}/file.json"}]}
            return httpx.Response(200, json={"success": True, "result": card})
        return httpx.Response(200, json=ROWS)
    return Site(reply)


def dataset(name: str) -> Source:
    return make_source(name, recipe={"kind": "ckan", "ckan": {"package_id": name}, "key": ["id"]})


async def test_one_question_covers_every_dataset_of_a_portal(lake: Lake, settings: Settings) -> None:
    a, b = dataset("a"), dataset("b")
    changed = {"a": "2026-12-01T10:00:00", "b": "2026-12-01T10:00:00"}
    site = portal(changed)
    scheduler = engine(lake, settings, site, a, b)
    for source in (a, b):
        await scheduler.fetch_source(source, check=True)
    site.asked.clear()
    scheduler.http.datasets._answers.clear()  # 15 minutes later
    changed["b"] = "2026-12-02T08:00:00"
    results = [await scheduler.fetch_source(s, check=True) for s in (a, b)]
    assert [bool(r.get("unchanged") and "seconds" not in r) for r in results] == [True, False]
    assert site.paths() == ["package_search", "package_show", "file.json"]


async def test_a_file_kept_elsewhere_is_asked_itself(lake: Lake, settings: Settings) -> None:
    a, b = dataset("a"), dataset("b")
    site = portal({"a": "2026-12-01T10:00:00", "b": "2026-12-01T10:00:00"}, file_host="files.test")
    scheduler = engine(lake, settings, site, a, b)
    await scheduler.fetch_source(a, check=True)
    site.asked.clear()
    assert (await scheduler.fetch_source(a, check=True))["unchanged"]
    assert "file.json" in site.paths()


async def test_a_portal_without_a_list_still_works(lake: Lake, settings: Settings) -> None:
    a, b = dataset("a"), dataset("b")
    site = portal({"a": "2026-12-01T10:00:00", "b": "2026-12-01T10:00:00"})
    usual = site.reply
    site.reply = lambda r: httpx.Response(500) if r.url.path.endswith("package_search") else usual(r)
    scheduler = engine(lake, settings, site, a, b)
    await scheduler.fetch_source(a, check=True)
    site.asked.clear()
    assert (await scheduler.fetch_source(a, check=True))["unchanged"]
    assert site.paths() == ["package_show"]  # the dataset's own card is enough


# ---------------------------------------------------------------------------- the archive
def test_snapshots_thin_out_to_one_a_day(tmp_path: Path) -> None:
    lake = Lake(tmp_path / "l.duckdb", tmp_path / "snaps", snapshot_keep=13)
    try:
        start = dt.datetime(2026, 1, 1)
        for i in range(24 * 6):  # six days, a new version every hour
            lake.write_snapshot("s", [{"id": i}], start + dt.timedelta(hours=i))
        names = [p.name[:11] for p in lake.snapshots("s")]
    finally:
        lake.close()
    assert names[:5] == [f"2026010{d}T23" for d in range(1, 6)]
    assert names[5:] == [f"20260106T{h}" for h in range(16, 24)]
