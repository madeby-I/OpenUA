from pathlib import Path

from openua.catalog import Catalog
from openua.lake import Lake
from openua.restore import restore, snapshot_time

from .conftest import make_source


def test_restore_rebuilds_a_fresh_lake_from_snapshots(tmp_path: Path) -> None:
    snaps = tmp_path / "snaps"
    source = make_source("rates-src", recipe={"kind": "http_json", "url": "https://x/", "key": ["cc"]})
    original = Lake(tmp_path / "old.duckdb", snaps)
    original.ingest(source, [{"cc": "USD", "rate": 41.5}, {"cc": "EUR", "rate": 45.1}])
    original.close()
    other = make_source("never-pulled")

    fresh = Lake(tmp_path / "new.duckdb", snaps)
    try:
        results = restore(fresh, Catalog([source, other]))
        assert [r["source_id"] for r in results] == ["rates-src"]  # no snapshot, no row
        assert results[0]["records"] == 2 and not results[0].get("error")
        rows = fresh.query("SELECT cc, rate FROM t_rates_src ORDER BY cc")["rows"]
        assert rows == [["EUR", 45.1], ["USD", 41.5]]
        state = fresh.source_state("rates-src")
        assert state["last_status"] == "ok" and state["total_records"] == 2
        assert len(list((snaps / "rates-src").glob("*.jsonl.gz"))) == 1  # identical content: no new archive
    finally:
        fresh.close()


def test_restore_reports_a_broken_snapshot_and_continues(tmp_path: Path) -> None:
    snaps = tmp_path / "snaps"
    good = make_source("good-src", recipe={"kind": "http_json", "url": "https://x/", "key": ["id"]})
    bad_dir = snaps / "bad-src"
    bad_dir.mkdir(parents=True)
    (bad_dir / "20260926T000000.jsonl.gz").write_bytes(b"not gzip")
    seed = Lake(tmp_path / "seed.duckdb", snaps)
    seed.ingest(good, [{"id": 1, "name": "x"}])
    seed.close()
    lake = Lake(tmp_path / "lake.duckdb", snaps)
    try:
        results = {r["source_id"]: r for r in restore(lake, Catalog([make_source("bad-src"), good]))}
        assert "error" in results["bad-src"] and results["good-src"]["records"] == 1
    finally:
        lake.close()


def test_snapshot_time_parses_archive_names() -> None:
    assert snapshot_time(Path("20260926T092717.jsonl.gz")).isoformat() == "2026-09-26T09:27:17"
