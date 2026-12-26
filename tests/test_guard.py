"""The shrink guard: a pull that loses most rows, or a column a page uses, keeps the previous data."""

from __future__ import annotations

import datetime as dt
import json
from pathlib import Path

import pytest

from openua.catalog import Catalog
from openua.config import Settings
from openua.guard import PreviousPull, hold_reason, page_columns, sql_columns
from openua.http import Http
from openua.lake import Lake
from openua.recipes.base import FetchResult
from openua.scheduler import Scheduler

from .conftest import make_source


def rows(n: int, **extra: object) -> list[dict[str, object]]:
    return [{"id": i, "price": 10 + i, **extra} for i in range(n)]


# ------------------------------------------------------------------ pure rules
def test_far_fewer_rows_than_before_is_held() -> None:
    reason = hold_reason(rows(10), PreviousPull(count=100))
    assert reason and "10" in reason and "100" in reason


def test_ordinary_change_in_row_count_passes() -> None:
    assert hold_reason(rows(60), PreviousPull(count=100)) is None
    assert hold_reason(rows(3), PreviousPull(count=6)) is None  # too small to judge


def test_empty_pull_after_data_is_held_but_first_empty_pull_is_not() -> None:
    assert hold_reason([], PreviousPull(count=4))
    assert hold_reason([], PreviousPull(count=0)) is None


def test_volatile_source_may_shrink_and_go_empty() -> None:
    assert hold_reason(rows(2), PreviousPull(count=100), volatile=True) is None
    assert hold_reason([], PreviousPull(count=100), volatile=True) is None


def test_volatile_rows_that_lost_the_page_columns_are_an_error_answer_and_are_held() -> None:
    previous = PreviousPull(count=40, page_columns={"route_name"})
    reason = hold_reason([{"error": "Server error"}], previous, volatile=True)
    assert reason and "route_name" in reason
    assert hold_reason([{"route_name": "3"}], previous, volatile=True) is None
    assert hold_reason([], previous, volatile=True) is None


def test_losing_a_column_a_page_uses_is_held() -> None:
    previous = PreviousPull(count=5, page_columns={"price", "id"})
    new = [{"id": i, "cost": 3} for i in range(5)]
    reason = hold_reason(new, previous)
    assert reason and "price" in reason


def test_column_that_turns_all_empty_counts_as_lost() -> None:
    previous = PreviousPull(count=5, page_columns={"price"})
    assert hold_reason([{"id": i, "price": None} for i in range(5)], previous)


def test_column_names_compare_case_insensitively() -> None:
    previous = PreviousPull(count=5, page_columns={"price"})
    assert hold_reason([{"id": i, "Price": 1} for i in range(5)], previous) is None


# ------------------------------------------------------------------ which columns pages use
def test_sql_columns_ignores_string_literals_and_reads_quoted_names() -> None:
    names = sql_columns("SELECT \"Ціна\", max(rate) FROM t_x WHERE cc = 'USD' AND kind = 'rate_x'")
    assert {"ціна", "rate", "cc", "kind"} <= names
    assert "usd" not in names and "rate_x" not in names


def test_page_columns_maps_each_table_to_the_words_its_queries_use(tmp_path: Path) -> None:
    write_view(tmp_path, "SELECT price, title FROM t_src_a ORDER BY price DESC")
    used = page_columns(tmp_path)
    assert {"price", "title"} <= used["t_src_a"]
    assert "t_other" not in used


def write_view(folder: Path, sql: str) -> None:
    hub = {
        "id": "hub", "title": {"uk": "Т", "en": "T"}, "summary": {"uk": "Т", "en": "T"}, "icon": "coins",
        "views": [{
            "id": "v1", "title": {"uk": "В", "en": "V"}, "summary": {"uk": "В", "en": "V"}, "sources": ["src-a"],
            "blocks": [{"type": "table", "sql": sql, "fields": [{"key": "price"}]}],
        }],
    }
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "10-hub.json").write_text(json.dumps(hub), encoding="utf-8")


# ------------------------------------------------------------------ in the scheduler
@pytest.fixture
def scheduled(tmp_path: Path, settings: Settings, monkeypatch: pytest.MonkeyPatch):
    write_view(settings.views_dir, "SELECT id, price FROM t_src_a ORDER BY price")
    source = make_source("src-a")
    lake = Lake(tmp_path / "g.duckdb", tmp_path / "gsnaps")
    batches: list[list[dict[str, object]]] = []

    async def fake_fetch(source_, http, settings_):
        return FetchResult(records=batches.pop(0))

    monkeypatch.setattr("openua.scheduler.fetch_source", fake_fetch)
    scheduler = Scheduler(Catalog([source]), lake, Http(min_interval=0), settings)
    yield scheduler, lake, batches
    lake.close()


def typed_count(lake: Lake) -> int:
    return lake.query("SELECT count(*) AS n FROM t_src_a")["rows"][0][0]


async def test_shrunken_pull_keeps_previous_table_and_is_flagged(scheduled) -> None:
    scheduler, lake, batches = scheduled
    batches.extend([rows(100), rows(5)])
    assert (await scheduler.fetch_by_id("src-a"))["status"] == "ok"
    good = lake.source_state("src-a")
    result = await scheduler.fetch_by_id("src-a")
    assert result["status"] == "held"
    assert typed_count(lake) == 100
    state = lake.source_state("src-a")
    assert state["last_status"] == "held"
    assert state["last_success_at"] == good["last_success_at"]
    assert state["last_count"] == 100
    assert "5" in state["last_error"]
    assert lake.recent_fetches(1, "src-a")[0]["status"] == "held"


async def test_pull_that_drops_a_page_column_is_held(scheduled) -> None:
    scheduler, lake, batches = scheduled
    batches.extend([rows(20), [{"id": i, "cost": 1} for i in range(20)]])
    await scheduler.fetch_by_id("src-a")
    result = await scheduler.fetch_by_id("src-a")
    assert result["status"] == "held" and "price" in result["reason"]
    assert "price" in {c["column"] for c in lake.schema("t_src_a")}


async def test_accept_stores_a_held_pull(scheduled) -> None:
    scheduler, lake, batches = scheduled
    batches.extend([rows(100), rows(5)])
    await scheduler.fetch_by_id("src-a")
    result = await scheduler.fetch_by_id("src-a", accept=True)
    assert result["status"] == "ok"
    assert typed_count(lake) == 5


async def test_a_smaller_table_is_believed_after_three_checks_that_agree(scheduled) -> None:
    scheduler, lake, batches = scheduled
    batches.extend([rows(100), rows(20), rows(21), rows(20)])
    statuses = [(await scheduler.fetch_by_id("src-a"))["status"] for _ in range(4)]
    assert statuses == ["ok", "held", "held", "ok"]
    assert typed_count(lake) == 20


async def test_checks_that_disagree_stay_held(scheduled) -> None:
    scheduler, lake, batches = scheduled
    batches.extend([rows(100), rows(3), rows(40), rows(12)])
    assert [(await scheduler.fetch_by_id("src-a"))["status"] for _ in range(4)] == ["ok", "held", "held", "held"]
    assert typed_count(lake) == 100


async def test_empty_pulls_and_lost_page_columns_are_never_believed(scheduled) -> None:
    scheduler, lake, batches = scheduled
    batches.extend([rows(100)] + [[]] * 4 + [[{"id": i, "cost": 1} for i in range(20)]] * 4)
    statuses = [(await scheduler.fetch_by_id("src-a"))["status"] for _ in range(9)]
    assert statuses == ["ok"] + ["held"] * 8
    assert typed_count(lake) == 100


async def test_a_held_source_is_checked_again_within_six_hours(scheduled) -> None:
    scheduler, lake, batches = scheduled
    batches.extend([rows(100), rows(5)])
    await scheduler.fetch_by_id("src-a")
    await scheduler.fetch_by_id("src-a")
    state = lake.source_state("src-a")
    wait = dt.datetime.fromisoformat(str(state["next_due_at"])) - dt.datetime.fromisoformat(str(state["last_fetch_at"]))
    assert wait <= dt.timedelta(hours=6)


async def test_good_pull_after_a_held_one_clears_the_flag(scheduled) -> None:
    scheduler, lake, batches = scheduled
    batches.extend([rows(100), rows(5), rows(90)])
    await scheduler.fetch_by_id("src-a")
    await scheduler.fetch_by_id("src-a")
    assert (await scheduler.fetch_by_id("src-a"))["status"] == "ok"
    assert lake.source_state("src-a")["last_status"] == "ok"
    assert typed_count(lake) == 90


async def test_volatile_source_that_empties_shows_no_rows(tmp_path: Path, settings: Settings, monkeypatch: pytest.MonkeyPatch) -> None:
    source = make_source("live-alerts", volatile=True)
    lake = Lake(tmp_path / "v.duckdb", tmp_path / "vsnaps")
    batches = [rows(12), []]

    async def fake_fetch(source_, http, settings_):
        return FetchResult(records=batches.pop(0))

    monkeypatch.setattr("openua.scheduler.fetch_source", fake_fetch)
    scheduler = Scheduler(Catalog([source]), lake, Http(min_interval=0), settings)
    try:
        await scheduler.fetch_by_id("live-alerts")
        assert (await scheduler.fetch_by_id("live-alerts"))["status"] == "empty"
        assert lake.query("SELECT count(*) FROM t_live_alerts")["rows"][0][0] == 0
    finally:
        lake.close()


async def test_volatile_error_answer_read_as_one_keyless_row_keeps_the_table(
    tmp_path: Path, settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    source = make_source("live-buses", volatile=True)
    lake = Lake(tmp_path / "e.duckdb", tmp_path / "esnaps")
    batches = [rows(12), [{"error": "Server error"}], rows(3)]

    async def fake_fetch(source_, http, settings_):
        return FetchResult(records=batches.pop(0))

    monkeypatch.setattr("openua.scheduler.fetch_source", fake_fetch)
    scheduler = Scheduler(Catalog([source]), lake, Http(min_interval=0), settings)
    try:
        await scheduler.fetch_by_id("live-buses")
        held = await scheduler.fetch_by_id("live-buses")
        assert held["status"] == "held" and "id" in held["reason"]
        assert lake.query("SELECT count(*) FROM t_live_buses")["rows"][0][0] == 12
        assert (await scheduler.fetch_by_id("live-buses"))["status"] == "ok"  # few real rows still pass
    finally:
        lake.close()


async def test_stats_list_held_sources(scheduled, settings: Settings) -> None:
    from openua.service import Service

    scheduler, lake, batches = scheduled
    batches.extend([rows(100), rows(5)])
    await scheduler.fetch_by_id("src-a")
    await scheduler.fetch_by_id("src-a")
    held = Service(settings, scheduler.catalog, lake, scheduler).stats()["held"]
    assert [h["source_id"] for h in held] == ["src-a"]
    assert "100" in held[0]["reason"] and held[0]["last_good"] and held[0]["checked"]
