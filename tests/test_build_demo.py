"""scripts/build_demo.py: newest rows first, a byte cap per source, the real pull time on the snapshot."""

from __future__ import annotations

import datetime as dt
import gzip
import importlib.util
import json
from pathlib import Path

import duckdb
import orjson
import pytest

from openua.catalog import Catalog
from openua.config import PROJECT_ROOT
from openua.lake import Lake
from openua.policy import Policy, PolicyFile

from .conftest import make_source

spec = importlib.util.spec_from_file_location("build_demo", PROJECT_ROOT / "scripts" / "build_demo.py")
build_demo = importlib.util.module_from_spec(spec)
spec.loader.exec_module(build_demo)

PULLED = dt.datetime(2026, 12, 24, 21, 30, 5)
SERIES = make_source("rates-series", license="CC BY 4.0",
                     recipe={"kind": "http_json", "url": "https://x/", "key": ["date", "cc"]})
REGISTER = make_source("plain-register", license="CC BY 4.0",
                       recipe={"kind": "http_json", "url": "https://x/", "key": ["code"]})


def make_lake(tmp_path: Path) -> Path:
    lake = Lake(tmp_path / "lake.duckdb", tmp_path / "snapshots")
    days = [dt.date(2026, 12, 1) + dt.timedelta(days=i) for i in range(20)]
    lake.ingest(SERIES, [{"date": d.isoformat(), "cc": "USD", "rate": 41 + i / 10} for i, d in enumerate(days)], PULLED)
    lake.update_state(SERIES.id, last_success_at=PULLED)
    lake.ingest(REGISTER, [{"code": f"{i:03}", "name": "x" * 50} for i in range(30)], PULLED)
    lake.update_state(REGISTER.id, last_success_at=PULLED)
    lake.close()
    return tmp_path / "lake.duckdb"


def read(path: Path) -> list[dict]:
    with gzip.open(path, "rb") as handle:
        return [orjson.loads(line) for line in handle]


def test_a_date_column_orders_newest_first_and_the_cap_keeps_the_latest_periods(tmp_path: Path) -> None:
    con = build_demo.connect(make_lake(tmp_path))
    try:
        assert build_demo.order_expr(con, SERIES.typed_table) != "place"
        row = build_demo.write_source(con, Catalog([SERIES]), SERIES.id, tmp_path / "out", cap=300)
    finally:
        con.close()
    snapshot = tmp_path / "out" / "snapshots" / SERIES.id / "20261224T213005.jsonl.gz"
    dates = [r["date"] for r in read(snapshot)]
    assert dates == sorted(dates, reverse=True) and dates[0] == "2026-12-20"
    assert 1 < len(dates) < 20
    assert row["rows"] == len(dates) and row["rows_upstream"] == 20 and row["pulled_at"] == "2026-12-24T21:30:05Z"


def test_a_source_without_dates_keeps_the_publishers_order_and_is_whole_under_the_cap(tmp_path: Path) -> None:
    con = build_demo.connect(make_lake(tmp_path))
    try:
        assert build_demo.order_expr(con, REGISTER.typed_table) == "place"
        row = build_demo.write_source(con, Catalog([REGISTER]), REGISTER.id, tmp_path / "out", cap=1_000_000)
        assert build_demo.write_source(con, Catalog([make_source("never")]), "never", tmp_path / "out", cap=10) is None
    finally:
        con.close()
    assert row["rows"] == row["rows_upstream"] == 30
    kept = read(next((tmp_path / "out" / "snapshots" / REGISTER.id).glob("*.jsonl.gz")))
    assert [r["code"] for r in kept] == [f"{i:03}" for i in range(30)]


def test_the_sample_holds_only_what_the_last_pull_had(tmp_path: Path) -> None:
    """Pages read the last pull; closed tenders and last month's column names stay in the history only."""
    lake = Lake(tmp_path / "lake.duckdb", tmp_path / "snapshots")
    lake.ingest(REGISTER, [{"code": "001", "jan-aug": 5}, {"code": "002", "jan-aug": 6}], PULLED - dt.timedelta(days=30))
    lake.ingest(REGISTER, [{"code": "003", "jan-oct": 7}], PULLED)
    lake.update_state(REGISTER.id, last_success_at=PULLED)
    lake.close()
    con = build_demo.connect(tmp_path / "lake.duckdb")
    try:
        row = build_demo.write_source(con, Catalog([REGISTER]), REGISTER.id, tmp_path / "out", cap=1_000_000)
    finally:
        con.close()
    assert row["rows"] == row["rows_upstream"] == 1
    assert read(next((tmp_path / "out" / "snapshots" / REGISTER.id).glob("*.jsonl.gz"))) == [{"code": "003", "jan-oct": 7}]


def test_the_cap_keeps_the_rows_the_sources_own_page_shows(tmp_path: Path) -> None:
    source = make_source("prices", license="CC BY 4.0", recipe={"kind": "http_json", "url": "https://x/", "key": ["date", "item"]},
                         display={"kind": "table", "title": {"key": "item", "label": {"uk": "Товар", "en": "Item"}}, "where": "item = 'total'"})
    lake = Lake(tmp_path / "lake.duckdb", tmp_path / "snapshots")
    lake.ingest(source, [{"date": "2026-12-01", "item": "total"}, *({"date": "2026-12-24", "item": f"no {i}"} for i in range(50))], PULLED)
    lake.update_state(source.id, last_success_at=PULLED)
    lake.close()
    con = build_demo.connect(tmp_path / "lake.duckdb")
    try:
        build_demo.write_source(con, Catalog([source]), source.id, tmp_path / "out", cap=200)
    finally:
        con.close()
    kept = [r["item"] for r in read(next((tmp_path / "out" / "snapshots" / source.id).glob("*.jsonl.gz")))]
    assert kept[0] == "total" and 1 < len(kept) < 51


@pytest.mark.parametrize(("column", "values", "newest"), [
    ("dt", ["202611", "202608", "202512"], "202611"),
    ("rate_date", ["26.02.2026", "24.12.2026", "25.11.2026"], "24.12.2026"),  # text order would pick 26.02
    ("time_period", ["2026-M02", "2026-M11", "2025-M12"], "2026-M11"),
    ("updated", ["2026-12-01T10:00:00", "2026-12-24T09:00:00", "2026-11-30T10:00:00"], "2026-12-24T09:00:00"),
])
def test_the_sample_keeps_the_newest_rows_however_dates_are_written(column, values, newest) -> None:
    con = duckdb.connect()
    con.execute(f'CREATE TABLE t_s("{column}" VARCHAR)')
    con.executemany("INSERT INTO t_s VALUES (?)", [[value] for value in values])
    latest, order = build_demo.latest_rows(con, "t_s"), build_demo.order_expr(con, "t_s")
    assert json.loads(con.execute(f"SELECT data FROM {latest} ORDER BY {order} LIMIT 1").fetchone()[0])[column] == newest


def test_table_schema_reads_columns_and_is_empty_for_a_missing_table(tmp_path: Path) -> None:
    con = build_demo.connect(make_lake(tmp_path))
    try:
        assert ["rate", "DOUBLE"] in build_demo.table_schema(con, SERIES.typed_table)
        assert build_demo.table_schema(con, "t_nothing") == []
    finally:
        con.close()


def test_the_lake_is_opened_read_only(tmp_path: Path) -> None:
    con = build_demo.connect(make_lake(tmp_path))
    try:
        try:
            con.execute("CREATE TABLE x (a INT)")
        except duckdb.Error as exc:
            assert "read-only" in str(exc).lower()
        else:
            raise AssertionError("the build must not be able to write the lake")
    finally:
        con.close()


def test_only_bare_numbers_may_come_from_a_source_with_personal_fields() -> None:
    assert build_demo.bare_numbers([{"n": 51, "day": "2026-12-24", "at": dt.datetime(2026, 12, 24), "none": None}])
    assert not build_demo.bare_numbers([{"n": 51, "name": "ТОВ Приклад"}])


def test_what_the_demo_may_say_depends_on_the_sources_a_query_reads() -> None:
    masked, shop = make_source("masked-src", license="CC BY 4.0"), make_source("shop-src", license="site terms")
    known = Catalog([REGISTER, masked, shop], Policy(PolicyFile.model_validate({"sources": {"masked-src": {"hide": ["phone"]}}})))
    assert build_demo.reach(known, "SELECT 1 FROM t_plain_register") == "rows"
    assert build_demo.reach(known, "SELECT 1 FROM t_plain_register, t_masked_src") == "numbers"
    assert build_demo.reach(known, "SELECT 1 FROM t_plain_register, t_shop_src") == "part"
    assert build_demo.reach(known, "SELECT 1 FROM t_shop_src") == "none"
