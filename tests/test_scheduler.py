from __future__ import annotations

import asyncio
import dataclasses
import datetime as dt
import time
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from openua.catalog import Catalog
from openua.config import Settings
from openua.http import Http, HttpResponse
from openua.lake import NOTHING, Lake, utcnow
from openua.recipes.base import FetchResult
from openua.scheduler import Scheduler, primary_host

from .conftest import make_source


def test_primary_host_by_recipe_kind() -> None:
    assert primary_host(make_source()) == "example.test"
    ckan = make_source("c", recipe={"kind": "ckan", "ckan": {"package_id": "x"}})
    assert primary_host(ckan) == "data.gov.ua"
    mcp = make_source("m", recipe={"kind": "mcp", "mcp": {"command": "npx"}})
    assert primary_host(mcp) == "mcp:npx"


async def test_slow_host_queue_does_not_starve_other_hosts(tmp_path: Path, settings: Settings, monkeypatch: pytest.MonkeyPatch) -> None:
    slow = [make_source(f"slow-{i}", recipe={"kind": "http_json", "url": "https://slow.test/x", "key": ["id"]}) for i in range(8)]
    fast = make_source("fast-1", recipe={"kind": "http_json", "url": "https://fast.test/x", "key": ["id"]})
    catalog = Catalog([*slow, fast])
    lake = Lake(tmp_path / "l.duckdb", tmp_path / "snaps")
    finished: dict[str, float] = {}
    start = time.monotonic()

    async def fake_fetch(source, http, settings_):
        await asyncio.sleep(0.3 if source.id.startswith("slow") else 0.01)
        finished[source.id] = time.monotonic() - start
        return FetchResult(records=[{"id": source.id}])

    monkeypatch.setattr("openua.scheduler.fetch_source", fake_fetch)
    tight = Settings(**{**settings.__dict__, "fetch_concurrency": 2})
    scheduler = Scheduler(catalog, lake, Http(min_interval=0), tight)
    try:
        results = await scheduler.run_all()
    finally:
        lake.close()
    assert all(r["status"] == "ok" for r in results)
    # With 2 global slots and 8 slow sources, the fast host must not wait for the slow queue (4 x 0.3 s).
    assert finished["fast-1"] < 0.5


def test_retry_delay_starts_short_and_never_exceeds_refresh() -> None:
    from openua.scheduler import MIN_RETRY_SECONDS, retry_delay

    daily = 86_400
    assert retry_delay(daily, 1) == MIN_RETRY_SECONDS
    assert retry_delay(daily, 2) == MIN_RETRY_SECONDS * 2
    assert retry_delay(daily, 30) == daily
    assert retry_delay(120, 1) == MIN_RETRY_SECONDS  # fast feeds still wait at least the minimum
    assert retry_delay(604_800, 30) <= 3 * 86_400  # weekly dumps cap at MAX_BACKOFF


async def test_stop_cancels_in_flight_pulls(tmp_path: Path, settings: Settings, monkeypatch: pytest.MonkeyPatch) -> None:
    source = make_source("slow-one", recipe={"kind": "http_json", "url": "https://slow.test/x", "key": ["id"]})
    lake = Lake(tmp_path / "l.duckdb", tmp_path / "snaps")

    async def never_finishes(source_, http, settings_):
        await asyncio.sleep(3600)

    monkeypatch.setattr("openua.scheduler.fetch_source", never_finishes)
    scheduler = Scheduler(Catalog([source]), lake, Http(min_interval=0), settings)
    try:
        scheduler.start()
        await asyncio.sleep(0.2)
        started = time.monotonic()
        await asyncio.wait_for(scheduler.stop(), timeout=5)
        assert time.monotonic() - started < 2
    finally:
        lake.close()


async def test_lake_lock_never_blocks_the_event_loop(tmp_path: Path, settings: Settings, monkeypatch: pytest.MonkeyPatch) -> None:
    """A long ingest holding the lake's write lock must not freeze other coroutines (it used to: every
    in-flight connect then timed out)."""
    sources = [make_source(f"s-{i}", recipe={"kind": "http_json", "url": f"https://h{i}.test/x", "key": ["id"]}) for i in range(3)]
    lake = Lake(tmp_path / "l.duckdb", tmp_path / "snaps")
    original_ingest = lake.ingest

    def slow_ingest(source, records, fetched_at=None):
        with lake._write_lock:
            time.sleep(0.8)
            return original_ingest(source, records, fetched_at)

    async def quick_fetch(source, http, settings_):
        await asyncio.sleep(0.01)
        return FetchResult(records=[{"id": source.id}])

    monkeypatch.setattr(lake, "ingest", slow_ingest)
    monkeypatch.setattr("openua.scheduler.fetch_source", quick_fetch)
    scheduler = Scheduler(Catalog(sources), lake, Http(min_interval=0), settings)
    gaps: list[float] = []

    async def heartbeat() -> None:
        last = time.monotonic()
        for _ in range(40):
            await asyncio.sleep(0.05)
            now = time.monotonic()
            gaps.append(now - last)
            last = now

    try:
        await asyncio.gather(scheduler.run_all(), heartbeat())
    finally:
        lake.close()
    assert max(gaps) < 0.4, f"event loop stalled for {max(gaps):.2f}s"


async def test_a_repaired_recipe_is_pulled_at_once_and_only_once(tmp_path: Path, settings: Settings, monkeypatch: pytest.MonkeyPatch) -> None:
    recipe = {"kind": "http_json", "url": "https://x.test/old", "key": ["id"]}
    old = make_source("weekly", refresh_seconds=7 * 86_400, recipe=recipe)
    new = make_source("weekly", refresh_seconds=7 * 86_400, recipe={**recipe, "url": "https://x.test/new"})
    lake = Lake(tmp_path / "l.duckdb", tmp_path / "snaps")

    async def works(source, http, settings_):
        return FetchResult(records=[{"id": 1}])

    async def breaks(source, http, settings_):
        raise RuntimeError("the new address is down")

    try:
        monkeypatch.setattr("openua.scheduler.fetch_source", works)
        before = Scheduler(Catalog([old]), lake, Http(min_interval=0), settings)
        await before.run_all()
        assert before.due_sources() == []
        after = Scheduler(Catalog([new]), lake, Http(min_interval=0), settings)
        assert [s.id for s in after.due_sources()] == ["weekly"]
        monkeypatch.setattr("openua.scheduler.fetch_source", breaks)
        assert (await after.fetch_by_id("weekly"))["status"] == "error"
        assert after.due_sources() == []  # it retries on the usual schedule, not every tick
        lake.update_state("weekly", recipe_hash=None)  # rows stored before recipes were tracked
        assert after.due_sources() == []
    finally:
        lake.close()


# ---------------------------------------------------------------- a slow lake is our problem, not the publisher's
ENDLESS = "SELECT count(*) FROM range(100000000) a, range(100000) b"


class _SlowCursor:
    """A cursor whose every statement first takes forever (until the lake's limit stops it)."""

    def __init__(self, cursor: Any) -> None:
        self._cursor = cursor

    def __getattr__(self, name: str) -> Any:
        return getattr(self._cursor, name)

    def execute(self, sql: str, *args: Any) -> Any:
        if sql != NOTHING:
            self._cursor.execute(ENDLESS)
        return self._cursor.execute(sql, *args)


def _slow_reads(lake: Lake, monkeypatch: pytest.MonkeyPatch, how_many: int) -> None:
    """The next ``how_many`` internal reads of the lake run out of time."""
    real, left = lake._con, [how_many]

    def cursor() -> Any:
        c = real.cursor()
        if left[0]:
            left[0] -= 1
            return _SlowCursor(c)
        return c

    monkeypatch.setattr(lake, "_con", SimpleNamespace(cursor=cursor, execute=real.execute))
    monkeypatch.setattr(lake, "longest_read", 0.3)
    monkeypatch.setattr("openua.scheduler.LAKE_PAUSE_SECONDS", 0.0)


async def _pull_with_a_slow_lake(tmp_path: Path, settings: Settings, monkeypatch: pytest.MonkeyPatch, slow: int) -> tuple[dict[str, Any], Lake]:
    source = make_source("src-a")
    lake = Lake(tmp_path / "l.duckdb", tmp_path / "snaps")
    lake.ingest(source, [{"id": 1}])
    lake.update_state("src-a", last_status="ok", consecutive_failures=0)

    async def publisher_answers(source_, http, settings_):
        return FetchResult(records=[{"id": 1}, {"id": 2}])

    monkeypatch.setattr("openua.scheduler.fetch_source", publisher_answers)
    scheduler = Scheduler(Catalog([source]), lake, Http(min_interval=0), settings)
    _slow_reads(lake, monkeypatch, slow)
    result = await scheduler.fetch_source(source)
    monkeypatch.undo()
    return result, lake


async def test_one_slow_read_of_the_lake_does_not_lose_the_pull(tmp_path: Path, settings: Settings, monkeypatch: pytest.MonkeyPatch) -> None:
    result, lake = await _pull_with_a_slow_lake(tmp_path, settings, monkeypatch, slow=1)
    try:
        assert result["status"] == "ok", result
        assert lake.count("src-a") == 2  # what the publisher sent is stored
        assert lake.source_state("src-a")["consecutive_failures"] == 0
    finally:
        lake.close()


async def test_a_lake_that_stays_slow_is_never_the_publishers_failure(tmp_path: Path, settings: Settings, monkeypatch: pytest.MonkeyPatch) -> None:
    result, lake = await _pull_with_a_slow_lake(tmp_path, settings, monkeypatch, slow=1000)
    try:
        assert result["status"] == "lake-busy", result
        state = lake.source_state("src-a")
        assert (state["last_status"], state["consecutive_failures"], state["last_error"]) == ("ok", 0, None)
        assert not [f for f in lake.recent_fetches(10, "src-a") if f["status"] == "error"]
        assert state["next_due_at"] is not None  # asked again later, not on the next tick
    finally:
        lake.close()



# The release rehearsal of 26 Dec 2026: a source pulled with a repaired recipe that then meets a slow lake, or that
# the publisher answers "no change" for after a release, undo and release again, was due on every 20-second tick.
async def _busy_pull(tmp_path: Path, settings: Settings, monkeypatch: pytest.MonkeyPatch, source: Any,
                     state: dict[str, Any]) -> tuple[Scheduler, Lake, dict[str, Any]]:
    lake = Lake(tmp_path / "l.duckdb", tmp_path / "snaps")
    lake.ingest(source, [{"id": 1}])
    lake.update_state(source.id, **state)

    async def publisher_answers(source_, http, settings_):
        return FetchResult(records=[{"id": 1}, {"id": 2}])

    monkeypatch.setattr("openua.scheduler.fetch_source", publisher_answers)
    scheduler = Scheduler(Catalog([source]), lake, Http(min_interval=0), settings)
    _slow_reads(lake, monkeypatch, 1000)
    result = await scheduler.fetch_source(source)
    monkeypatch.undo()
    return scheduler, lake, result


async def test_a_repaired_source_that_meets_a_busy_lake_waits_for_its_retry(tmp_path: Path, settings: Settings,
                                                                            monkeypatch: pytest.MonkeyPatch) -> None:
    source = make_source("src-a", refresh_seconds=604_800)
    scheduler, lake, result = await _busy_pull(tmp_path, settings, monkeypatch, source, {
        "last_status": "ok", "consecutive_failures": 0, "recipe_hash": "the-old-recipe", "last_fetch_at": utcnow()})
    try:
        assert result["status"] == "lake-busy", result
        assert scheduler.due_sources(utcnow() + dt.timedelta(seconds=20)) == []  # not again on the next tick
        assert [s.id for s in scheduler.due_sources(utcnow() + dt.timedelta(seconds=result["retry_in_seconds"] + 1))] == ["src-a"]
    finally:
        lake.close()


async def test_a_busy_lake_retry_keeps_the_hosts_pace(tmp_path: Path, settings: Settings, monkeypatch: pytest.MonkeyPatch) -> None:
    source = make_source("src-p", refresh_seconds=86_400,
                         recipe={"kind": "http_json", "url": "https://prozorro.gov.ua/api/search", "key": ["id"]})
    _, lake, result = await _busy_pull(tmp_path, settings, monkeypatch, source, {
        "last_status": "ok", "consecutive_failures": 0, "recipe_hash": source.recipe_hash, "last_fetch_at": utcnow()})
    try:
        assert result["retry_in_seconds"] >= 3_600  # prozorro.gov.ua allows a check an hour; it was 300 s
        wait = (dt.datetime.fromisoformat(str(lake.source_state("src-p")["next_due_at"])) - utcnow()).total_seconds()
        assert wait >= 3_600 - 5
    finally:
        lake.close()


async def test_no_change_after_a_release_undo_and_release_asks_the_publisher_once(
        tmp_path: Path, settings: Settings, monkeypatch: pytest.MonkeyPatch) -> None:
    from openua.checks import Memo, NotModified

    source = make_source("src-a", refresh_seconds=604_800)
    lake = Lake(tmp_path / "l.duckdb", tmp_path / "snaps")
    lake.ingest(source, [{"id": 1}])
    # the undo's old code held the new rows and wrote its own recipe's hash
    lake.update_state("src-a", last_status="held", consecutive_failures=0, recipe_hash="the-old-recipe",
                      last_fetch_at=utcnow(), last_count=1)
    asked: list[str] = []

    async def nothing_new(source_, http, settings_):
        asked.append(source_.id)
        raise NotModified()

    monkeypatch.setattr("openua.scheduler.fetch_source", nothing_new)
    scheduler = Scheduler(Catalog([source]), lake, Http(min_interval=0), settings)
    scheduler.memos["src-a"] = Memo(recipe_hash=source.recipe_hash, stored_at=utcnow().isoformat(timespec="seconds"), mark="m1")
    try:
        for tick in range(1, 4):
            if scheduler.due_sources(utcnow() + dt.timedelta(seconds=20 * tick)):
                await scheduler.fetch_source(source, check=True)
        assert len(asked) == 1  # was 3 in a minute: "no change" left the old recipe's hash behind
        assert lake.source_state("src-a")["recipe_hash"] == source.recipe_hash
    finally:
        lake.close()


# The mini runs with OPENUA_CHECK_SECONDS=900: a source last asked 40 minutes or 2 hours ago is due on the next round
# unless the busy-lake retry also says when the publisher was last asked.
async def test_a_busy_lake_retry_keeps_the_hosts_pace_on_a_15_minute_round(tmp_path: Path, settings: Settings,
                                                                            monkeypatch: pytest.MonkeyPatch) -> None:
    settings = dataclasses.replace(settings, check_seconds=900)
    source = make_source("src-p", refresh_seconds=86_400,
                         recipe={"kind": "http_json", "url": "https://prozorro.gov.ua/api/search", "key": ["id"]})
    scheduler, lake, result = await _busy_pull(tmp_path, settings, monkeypatch, source, {
        "last_status": "ok", "consecutive_failures": 0, "recipe_hash": source.recipe_hash,
        "last_fetch_at": utcnow() - dt.timedelta(hours=2)})
    try:
        assert result["status"] == "lake-busy" and result["retry_in_seconds"] >= 3_600
        assert scheduler.due_sources(utcnow() + dt.timedelta(seconds=20)) == []  # was due on the next tick
    finally:
        lake.close()


async def test_a_busy_lake_retry_waits_on_a_15_minute_round(tmp_path: Path, settings: Settings,
                                                            monkeypatch: pytest.MonkeyPatch) -> None:
    settings = dataclasses.replace(settings, check_seconds=900)
    source = make_source("src-a", refresh_seconds=86_400)
    scheduler, lake, result = await _busy_pull(tmp_path, settings, monkeypatch, source, {
        "last_status": "ok", "consecutive_failures": 0, "recipe_hash": source.recipe_hash,
        "last_fetch_at": utcnow() - dt.timedelta(minutes=40)})
    try:
        assert result["status"] == "lake-busy" and result["retry_in_seconds"] >= 300
        assert scheduler.due_sources(utcnow() + dt.timedelta(seconds=20)) == []
    finally:
        lake.close()


async def test_a_failed_first_pull_of_a_new_recipe_leaves_no_memo_the_old_recipe_could_use(
        tmp_path: Path, settings: Settings, monkeypatch: pytest.MonkeyPatch) -> None:
    """After an undo the older code would find its own memo, say "no change" without writing its recipe's hash,
    and so count the source as repaired on every tick (asked 3 times in a minute)."""
    from openua.checks import Memo

    source = make_source("src-a", refresh_seconds=604_800)
    lake = Lake(tmp_path / "l.duckdb", tmp_path / "snaps")
    lake.ingest(source, [{"id": 1}])
    lake.update_state("src-a", last_status="ok", consecutive_failures=0, recipe_hash="the-old-recipe", last_count=1)

    async def fails(source_, http, settings_):
        raise RuntimeError("publisher down")

    monkeypatch.setattr("openua.scheduler.fetch_source", fails)
    scheduler = Scheduler(Catalog([source]), lake, Http(min_interval=0), settings)
    scheduler.memos["src-a"] = Memo(recipe_hash="the-old-recipe", stored_at=utcnow().isoformat(timespec="seconds"),
                                    mark="m1", pause=1_800)
    try:
        assert (await scheduler.fetch_source(source, check=True))["status"] == "error"
        saved = Memo.load(lake.all_checks()["src-a"])
        assert saved.recipe_hash == source.recipe_hash and saved.stored_at == ""  # the old code reads in full once
        assert saved.pause == 1_800  # what the publisher asked for is kept
    finally:
        lake.close()

# ---------------------------------------------------------------- retries keep the publisher's pace
async def _fail_in_a_row(tmp_path: Path, settings: Settings, monkeypatch: pytest.MonkeyPatch, url: str, status: int,
                         refresh: int, times: int) -> list[int]:
    """Seconds until the retry after each of ``times`` failures in a row, the publisher answering ``status``."""
    source = make_source("src-a", refresh_seconds=refresh, recipe={"kind": "http_json", "url": url, "key": ["id"]})
    lake = Lake(tmp_path / "l.duckdb", tmp_path / "snaps")
    http = Http(min_interval=0)

    async def refuse(method: str, url_: str, **kwargs: Any) -> HttpResponse:
        return HttpResponse(status=status, headers={}, content=b'{"error": "bad request"}', url=url_)

    monkeypatch.setattr(http, "request", refuse)
    scheduler = Scheduler(Catalog([source]), lake, http, settings)
    try:
        return [(await scheduler.fetch_source(source, check=True))["retry_in_seconds"] for _ in range(times)]
    finally:
        lake.close()


async def test_a_retry_waits_as_long_as_the_host_asks(tmp_path: Path, settings: Settings, monkeypatch: pytest.MonkeyPatch) -> None:
    waits = await _fail_in_a_row(tmp_path, settings, monkeypatch, "https://prozorro.gov.ua/api/search", 503, 1_800, 3)
    assert min(waits) >= 3_600  # was 300, 600, 1200: retries came faster than the checks it allows


async def test_a_host_that_answers_400_again_and_again_is_asked_less_often(tmp_path: Path, settings: Settings,
                                                                            monkeypatch: pytest.MonkeyPatch) -> None:
    waits = await _fail_in_a_row(tmp_path, settings, monkeypatch, "https://prozorro.gov.ua/api/search", 400, 1_800, 10)
    assert waits[:3] == [3_600, 3_600, 3_600]
    assert waits == sorted(waits) and waits[-1] == 86_400  # at most once a day once it keeps refusing
    others = await _fail_in_a_row(tmp_path / "b", settings, monkeypatch, "https://x.test/a.json", 500, 1_800, 10)
    assert max(others) == 1_800  # any other failure still retries within the source's own interval


async def test_a_lake_too_slow_to_record_a_failure_is_not_the_publishers_failure_either(
        tmp_path: Path, settings: Settings, monkeypatch: pytest.MonkeyPatch) -> None:
    source = make_source("src-a")
    lake = Lake(tmp_path / "l.duckdb", tmp_path / "snaps")
    lake.update_state("src-a", last_status="ok", consecutive_failures=0)

    async def publisher_fails(source_, http, settings_):
        raise RuntimeError("HTTP 503")

    monkeypatch.setattr("openua.scheduler.fetch_source", publisher_fails)
    scheduler = Scheduler(Catalog([source]), lake, Http(min_interval=0), settings)
    _slow_reads(lake, monkeypatch, 1000)
    result = await scheduler.fetch_source(source)
    monkeypatch.undo()
    try:
        assert result["status"] == "lake-busy", result
        state = lake.source_state("src-a")
        assert state["consecutive_failures"] == 0 and state["next_due_at"] is not None
    finally:
        lake.close()


# ---------------------------------------------------------------- a source's own shortest wait (min_check_seconds)
async def test_a_source_with_a_shortest_wait_is_checked_and_retried_no_sooner(tmp_path: Path, settings: Settings,
                                                                             monkeypatch: pytest.MonkeyPatch) -> None:
    settings = dataclasses.replace(settings, check_seconds=900)
    hourly = make_source("src-h", refresh_seconds=3_600, min_check_seconds=3_600)
    other = make_source("src-o", refresh_seconds=3_600)
    lake = Lake(tmp_path / "l.duckdb", tmp_path / "snaps")

    async def fails(source_, http, settings_):
        raise RuntimeError("publisher down")

    monkeypatch.setattr("openua.scheduler.fetch_source", fails)
    scheduler = Scheduler(Catalog([hourly, other]), lake, Http(min_interval=0), settings)
    try:
        assert scheduler.interval(hourly) == 3_600 and scheduler.interval(other) == 900
        start = dt.datetime(2026, 12, 26, 15, 0)
        checks = [start]
        while checks[-1] < start + dt.timedelta(days=1):
            checks.append(scheduler.next_check(hourly, checks[-1]))
        assert len(checks) - 1 == 24  # once an hour, all day
        assert (await scheduler.fetch_source(hourly, check=True))["retry_in_seconds"] >= 3_600
        assert (await scheduler.fetch_source(other, check=True))["retry_in_seconds"] == 300
    finally:
        lake.close()


async def test_a_shortest_wait_holds_when_a_check_starts_late_in_its_slot(tmp_path: Path, settings: Settings,
                                                                          monkeypatch: pytest.MonkeyPatch) -> None:
    """A check that waited for a host slot keeps its place in the round, but never comes back sooner."""
    settings = dataclasses.replace(settings, check_seconds=900)
    hourly = make_source("src-h", refresh_seconds=3_600, min_check_seconds=3_600)
    lake = Lake(tmp_path / "l.duckdb", tmp_path / "snaps")
    scheduler = Scheduler(Catalog([hourly]), lake, Http(min_interval=0), settings)
    try:
        start = dt.datetime(2026, 12, 26, 15, 0)
        checks = [scheduler.next_check(hourly, start)]
        for late in [200, 0, 299, 30, 0, 120] * 4:
            started = checks[-1] + dt.timedelta(seconds=late)
            checks.append(scheduler.next_check(hourly, started))
            assert checks[-1] - started >= dt.timedelta(seconds=3_600), late  # was 3,301 s after a start 299 s late
        assert len({round((c - start).total_seconds() % 900, 3) for c in checks}) == 1  # always its own place in the round
    finally:
        lake.close()


async def test_a_busy_lake_retry_keeps_a_sources_shortest_wait(tmp_path: Path, settings: Settings,
                                                               monkeypatch: pytest.MonkeyPatch) -> None:
    settings = dataclasses.replace(settings, check_seconds=900)
    source = make_source("src-h", refresh_seconds=3_600, min_check_seconds=3_600)
    scheduler, lake, result = await _busy_pull(tmp_path, settings, monkeypatch, source, {
        "last_status": "ok", "consecutive_failures": 0, "recipe_hash": source.recipe_hash,
        "last_fetch_at": utcnow() - dt.timedelta(hours=2)})
    try:
        assert result["retry_in_seconds"] >= 3_600
        assert scheduler.due_sources(utcnow() + dt.timedelta(seconds=3_590)) == []
    finally:
        lake.close()
