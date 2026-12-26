"""What the live-site check of 25 Dec 2026 found that the views themselves can fix (the portal's part is in
tests/js/web_findings.test.mjs). Each test renders the real page over the real catalog entry."""

from __future__ import annotations

import datetime as dt
from collections.abc import Iterator
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import pytest

from openua.catalog import Catalog
from openua.lake import Lake
from openua.views import ViewService

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture(scope="module")
def catalog() -> Catalog:
    return Catalog.load(ROOT / "catalog")


@pytest.fixture
def page(tmp_path: Path, catalog: Catalog) -> Iterator[Any]:
    """page(view_id, {source_id: rows}) -> the page as the API sends it."""
    lake = Lake(tmp_path / "lake.duckdb", tmp_path / "snaps", policy=catalog.policy)

    def render(view_id: str, data: dict[str, list[dict[str, Any]]]) -> dict[str, Any]:
        now = dt.datetime.now(dt.UTC).replace(tzinfo=None)
        for source_id, rows in data.items():
            source = catalog.get(source_id)
            assert source is not None, source_id
            lake.ingest(source, rows)
            lake.update_state(source_id, total_records=len(rows), last_success_at=now)
        return ViewService(ROOT / "views", lake, lambda: catalog, cache_seconds=0).view(view_id)

    yield render
    lake.close()


def block(view: dict[str, Any], title_en: str) -> dict[str, Any]:
    found = [b for b in view["blocks"] if (b["title"] or {}).get("en") == title_en]
    assert found, [(b["title"] or {}).get("en") for b in view["blocks"]]
    return found[0]


# ---------------------------------------------------------------------- 20: "by day" tables invent an hour
def kyiv_today() -> dt.date:
    return dt.datetime.now(ZoneInfo("Europe/Kyiv")).date()


def test_20_kyiv_alerts_by_day_are_dated_by_the_day_alone(page) -> None:
    start = dt.datetime.combine(kyiv_today(), dt.time(0, 5))
    alerts = [{"id": 1, "created_at": start.isoformat(), "state": 1},
              {"id": 2, "created_at": (start + dt.timedelta(minutes=30)).isoformat(), "state": 0}]
    by_day = block(page("security-kyiv-alerts", {"kyiv-digital-air-alert-history": alerts}), "By day")
    assert by_day["as_of"] == {"value": kyiv_today().isoformat(), "precision": "day"}  # was "…T12:00", "time"
    assert all(len(str(row["day"])) == 10 for row in by_day["rows"]), by_day["rows"][:2]


def test_20_front_line_days_are_dated_by_the_day_alone(page) -> None:
    day = kyiv_today()
    text = (f"Оперативна інформація станом на 08:00 {day:%d.%m.%Y} щодо російського вторгнення. "
            "Минулої доби відбулося 101 бойове зіткнення. Противник завдав 40 авіаційних ударів, "
            "скинув 90 керованих авіабомб, здійснив 665 обстрілів і застосував 4033 дрони-камікадзе.")
    post = {"post": "GeneralStaffZSU/1", "text": text, "published_at": f"{day.isoformat()}T06:10:00+00:00"}
    view = page("security-night-attacks", {"general-staff-telegram-posts": [post]})
    for title in ("Recent days", "Past day at the front"):
        found = block(view, title)
        assert found["as_of"] == {"value": day.isoformat(), "precision": "day"}, (title, found["as_of"])


# ---------------------------------------------------------------------- 15: one time for one source everywhere
def snapshot_rows(source_id: str) -> list[dict[str, Any]]:
    import gzip
    import json

    path = next((ROOT / "demo" / "snapshots" / source_id).glob("*.jsonl.gz"))
    with gzip.open(path, "rt", encoding="utf-8") as handle:
        return [json.loads(line) for line in handle]


def test_15_a_block_reading_two_sources_shows_the_named_sources_own_check(tmp_path: Path, catalog: Catalog) -> None:
    """business-newcomers: "Key figures" reads the Tax Service and Diia.City. It named the Tax Service but showed
    Diia.City's newer check, so the headline and the Data chip said "2 d ago" and the block "1 d ago"."""
    lake = Lake(tmp_path / "lake.duckdb", tmp_path / "snaps", policy=catalog.policy)
    now = dt.datetime.now(dt.UTC).replace(tzinfo=None, microsecond=0)
    checks = {"dps-single-tax-counts-monthly": now - dt.timedelta(days=2),
              "diia-city-decisions": now - dt.timedelta(days=1), "diia-city-residents": now - dt.timedelta(days=1)}
    try:
        for source_id, at in checks.items():
            rows = snapshot_rows(source_id)
            lake.ingest(catalog.get(source_id), rows)
            lake.update_state(source_id, total_records=len(rows), last_success_at=at)
        view = ViewService(ROOT / "views", lake, lambda: catalog, cache_seconds=0).view("business-newcomers")
    finally:
        lake.close()
    tax = checks["dps-single-tax-counts-monthly"].isoformat()
    chip = next(s for s in view["sources"] if s["id"] == "dps-single-tax-counts-monthly")
    figures = block(view, "Key figures")
    assert figures["source"]["id"] == view["headline"]["source"]["id"] == "dps-single-tax-counts-monthly"
    assert str(chip["updated"]).startswith(tax)
    assert str(view["headline"]["checked"]).startswith(tax)
    assert str(figures["checked"]).startswith(tax), figures["checked"]  # was Diia.City's, a day newer
