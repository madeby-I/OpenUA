from __future__ import annotations

import datetime as dt

import duckdb
import pytest

from openua.lake import Lake, QueryRejected, build_key_expr, validate_read_only

from .conftest import make_source


def test_ingest_upserts_and_tracks_first_seen(lake: Lake) -> None:
    source = make_source("rates", recipe={"kind": "http_json", "url": "https://x/", "key": ["cc"]})
    first = dt.datetime(2026, 1, 1, 12, 0, 0)
    result = lake.ingest(source, [{"cc": "USD", "rate": 40.0}, {"cc": "EUR", "rate": 43.0}], fetched_at=first)
    assert (result.total, result.new, result.updated) == (2, 2, 0)
    assert result.snapshot is not None and result.snapshot.exists()
    assert result.typed_error is None

    second = dt.datetime(2026, 1, 2, 12, 0, 0)
    result = lake.ingest(source, [{"cc": "USD", "rate": 41.0}, {"cc": "EUR", "rate": 43.0}, {"cc": "PLN", "rate": 10.0}], fetched_at=second)
    assert (result.total, result.new, result.updated) == (3, 1, 2)
    rows = {r["key"]: r for r in lake.records("rates", limit=10)}
    assert rows["USD"]["data"]["rate"] == 41.0
    assert rows["USD"]["first_seen"].startswith("2026-01-01")
    assert rows["USD"]["last_seen"].startswith("2026-01-02")
    assert lake.count("rates") == 3
    assert len(lake.snapshots("rates")) == 2


def test_typed_table_has_columns(lake: Lake) -> None:
    source = make_source("typed", recipe={"kind": "http_json", "url": "https://x/", "key": ["id"]})
    lake.ingest(source, [{"id": 1, "name": "a", "nested": {"x": 1}}, {"id": 2, "name": "b", "nested": {"x": 2}}])
    columns = {c["column"] for c in lake.schema("t_typed")}
    assert {"id", "name", "nested", "_fetched_at"} <= columns
    result = lake.query("SELECT id, nested.x AS x FROM t_typed ORDER BY id")
    assert result["rows"] == [[1, 1], [2, 2]]


def test_duplicate_keys_in_one_batch_do_not_fail(lake: Lake) -> None:
    source = make_source("dups", recipe={"kind": "http_json", "url": "https://x/", "key": ["id"]})
    result = lake.ingest(source, [{"id": 1, "v": "a"}, {"id": 1, "v": "b"}, {"id": 2, "v": "c"}])
    assert result.total == 2
    assert lake.count("dups") == 2


def test_ingest_survives_late_type_change(lake: Lake) -> None:
    """A date-looking column that turns into an empty string after 20k rows must not abort the ingest."""
    source = make_source("late-type", recipe={"kind": "http_json", "url": "https://x/", "key": ["id"]})
    rows = [{"id": i, "d": "2020-01-01"} for i in range(21_000)] + [{"id": 21_000, "d": ""}]
    result = lake.ingest(source, rows)
    assert result.total == 21_001 and lake.count("late-type") == 21_001
    assert result.typed_error is None
    assert lake.query("SELECT count(*) FROM t_late_type WHERE d = ''")["rows"] == [[1]]


def test_typed_table_failure_keeps_records(lake: Lake, monkeypatch: pytest.MonkeyPatch) -> None:
    source = make_source("typed-fail", recipe={"kind": "http_json", "url": "https://x/", "key": ["id"]})
    original = lake._typed_attempts

    def broken_first(table, path_literal, fetched_at):
        return ["SELECT * FROM definitely_missing_table", *original(table, path_literal, fetched_at)[1:]]

    monkeypatch.setattr(lake, "_typed_attempts", broken_first)
    result = lake.ingest(source, [{"id": 1, "v": "a"}, {"id": 2, "v": "b"}])
    assert result.total == 2 and lake.count("typed-fail") == 2
    assert result.typed_error is None  # second attempt produced real columns
    assert {c["column"] for c in lake.schema("t_typed_fail")} >= {"id", "v"}


def test_identical_pull_skips_snapshot_and_rebuild(lake: Lake) -> None:
    source = make_source("same", recipe={"kind": "http_json", "url": "https://x/", "key": ["id"]})
    rows = [{"id": 1, "v": "a"}, {"id": 2, "v": "b"}]
    first = lake.ingest(source, rows, fetched_at=dt.datetime(2026, 1, 1))
    second = lake.ingest(source, [dict(r) for r in rows], fetched_at=dt.datetime(2026, 1, 2))
    assert first.unchanged is False and second.unchanged is True
    assert second.snapshot == first.snapshot and len(lake.snapshots("same")) == 1
    assert (second.total, second.new) == (2, 0)
    assert all(r["last_seen"].startswith("2026-01-02") for r in lake.records("same"))
    third = lake.ingest(source, [*rows, {"id": 3, "v": "c"}], fetched_at=dt.datetime(2026, 1, 3))
    assert third.unchanged is False and third.new == 1 and len(lake.snapshots("same")) == 2


def test_a_pull_that_failed_to_store_is_stored_next_time(lake: Lake, monkeypatch: pytest.MonkeyPatch) -> None:
    source = make_source("crash", recipe={"kind": "http_json", "url": "https://x/", "key": ["id"]})
    lake.ingest(source, [{"id": 1, "v": "old"}], fetched_at=dt.datetime(2026, 1, 1))
    with monkeypatch.context() as patch:
        patch.setattr("openua.lake.build_key_expr", lambda key: "no_such_column")
        with pytest.raises(duckdb.Error):
            lake.ingest(source, [{"id": 1, "v": "new"}], fetched_at=dt.datetime(2026, 1, 2))
    assert lake.ingest(source, [{"id": 1, "v": "new"}], fetched_at=dt.datetime(2026, 1, 3)).unchanged is False
    assert lake.records("crash")[0]["data"]["v"] == "new"


def test_the_same_rows_come_back_after_an_empty_pull(lake: Lake) -> None:
    source = make_source("alerts", recipe={"kind": "http_json", "url": "https://x/", "key": ["id"]})
    lake.ingest(source, [{"id": 1}], fetched_at=dt.datetime(2026, 1, 1))
    lake.empty_typed_table("t_alerts")
    lake.ingest(source, [{"id": 1}], fetched_at=dt.datetime(2026, 1, 2))
    assert lake.query("SELECT id FROM t_alerts")["rows"] == [[1]]


def test_an_identical_pull_does_not_revive_rows_the_publisher_dropped(lake: Lake) -> None:
    source = make_source("closing", recipe={"kind": "http_json", "url": "https://x/", "key": ["id"]})
    lake.ingest(source, [{"id": 1, "v": "closed"}, {"id": 2, "v": "open"}], fetched_at=dt.datetime(2026, 1, 1))
    lake.ingest(source, [{"id": 2, "v": "open"}], fetched_at=dt.datetime(2026, 1, 2))
    assert lake.ingest(source, [{"id": 2, "v": "open"}], fetched_at=dt.datetime(2026, 1, 3)).unchanged
    assert {r["data"]["v"]: r["last_seen"][:10] for r in lake.records("closing")} == {"closed": "2026-01-01", "open": "2026-01-03"}


def test_snapshot_retention_prunes_oldest(tmp_path) -> None:
    small = Lake(tmp_path / "l.duckdb", tmp_path / "snaps", snapshot_keep=3)
    try:
        source = make_source("churn", recipe={"kind": "http_json", "url": "https://x/", "key": ["id"]})
        for day in range(1, 7):
            small.ingest(source, [{"id": 1, "v": day}], fetched_at=dt.datetime(2026, 1, day))
        names = [p.name for p in small.snapshots("churn")]
        assert names == ["20260104T000000.jsonl.gz", "20260105T000000.jsonl.gz", "20260106T000000.jsonl.gz"]
        assert small.records("churn")[0]["data"]["v"] == 6
    finally:
        small.close()


@pytest.mark.parametrize(
    "sql",
    [
        "SELECT content FROM read_text('/etc/hosts')",
        "SELECT * FROM read_csv('/etc/passwd')",
        "SELECT * FROM glob('/Users/*')",
        "SELECT * FROM read_csv('https://example.com/x.csv')",
    ],
)
def test_sql_cannot_touch_files_outside_the_lake(lake: Lake, sql: str) -> None:
    # The policy guard refuses file reads before DuckDB's directory fence would.
    with pytest.raises(QueryRejected, match="not allowed"):
        lake.query(sql)


def test_duckdb_fence_still_holds_behind_the_guard(lake: Lake) -> None:
    cur = lake._con.cursor()
    with pytest.raises(duckdb.PermissionException):
        cur.execute(f"SELECT content FROM read_text('{lake.snapshots_dir}/../../../../../../../etc/hosts')")
    cur.close()


def test_sql_cannot_escape_the_lake_dir_by_traversal(lake: Lake) -> None:
    with pytest.raises(QueryRejected):
        lake.query(f"SELECT content FROM read_text('{lake.snapshots_dir}/../../../../../../../etc/hosts')")


def test_key_expr_falls_back_to_hash() -> None:
    assert build_key_expr([]) == "md5(data::VARCHAR)"
    assert "json_extract_string" in build_key_expr(["a", "b.c"])


@pytest.mark.parametrize(
    "sql",
    [
        "INSERT INTO records VALUES (1)",
        "DROP TABLE records",
        "SELECT 1; DROP TABLE records",
        "",
        "PRAGMA database_size",
        "SELECT * FROM read_csv('x') UNION ALL COPY records TO 'x'",
    ],
)
def test_read_only_guard_rejects(sql: str) -> None:
    with pytest.raises(QueryRejected):
        validate_read_only(sql)


def test_read_only_guard_accepts_keywords_inside_strings() -> None:
    assert validate_read_only("select * from records where data::VARCHAR ilike '%drop%';") .startswith("select")
    assert validate_read_only("WITH x AS (SELECT 1) SELECT * FROM x").startswith("WITH")


def test_query_caps_rows_and_reports_truncation(lake: Lake) -> None:
    result = lake.query("SELECT range AS n FROM range(1000)", limit=10)
    assert result["row_count"] == 10 and result["truncated"] is True
    assert result["columns"] == ["n"]


def test_search_and_state(lake: Lake) -> None:
    source = make_source("news", recipe={"kind": "rss", "url": "https://x/", "key": ["id"]})
    lake.ingest(source, [{"id": "1", "title": "Гривня зміцнилась"}, {"id": "2", "title": "Dollar up"}])
    found = lake.search("гривня")
    assert found["per_source"] == [{"source_id": "news", "matches": 1}]
    assert found["hits"][0]["data"]["title"].startswith("Гривня")
    assert lake.records("news", q="dollar")[0]["key"] == "2"

    lake.update_state("news", last_status="ok", last_count=2, consecutive_failures=0)
    assert lake.source_state("news")["last_status"] == "ok"
    with pytest.raises(ValueError):
        lake.update_state("news", bogus=1)
    now = dt.datetime(2026, 1, 1)
    lake.log_fetch("news", now, now, "ok", 2, 2, 100)
    assert lake.recent_fetches(5)[0]["source_id"] == "news"
    stats = lake.stats()
    assert stats["records"] == 2 and stats["fetches_ok"] == 1


def test_search_takes_percent_and_underscore_as_typed(lake: Lake) -> None:
    source = make_source("signs", recipe={"kind": "rss", "url": "https://x/", "key": ["id"]})
    lake.ingest(source, [{"id": "1", "title": "Rate 5% in t_news"}, {"id": "2", "title": "Rate 50 in txnews"}])
    for typed in ("5%", "t_news"):
        assert [hit["key"] for hit in lake.search(typed)["hits"]] == ["1"]
        assert [row["key"] for row in lake.records("signs", q=typed)] == ["1"]


def test_duckdb_resource_limits_from_env(tmp_path, monkeypatch) -> None:
    from openua.lake import Lake

    monkeypatch.setenv("OPENUA_DUCKDB_MEMORY", "512MB")
    monkeypatch.setenv("OPENUA_DUCKDB_THREADS", "2")
    lake = Lake(tmp_path / "l.duckdb", tmp_path / "s")
    try:
        threads = lake._con.execute("SELECT current_setting('threads')").fetchone()[0]
        memory = lake._con.execute("SELECT current_setting('memory_limit')").fetchone()[0]
        assert int(threads) == 2 and memory.replace(" ", "").upper().startswith(("488", "512"))
    finally:
        lake.close()
    monkeypatch.setenv("OPENUA_DUCKDB_MEMORY", "2GB; DROP TABLE records")
    import pytest

    with pytest.raises(ValueError):
        Lake(tmp_path / "m.duckdb", tmp_path / "s2")
