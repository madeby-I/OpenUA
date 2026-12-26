"""The command line on a scratch lake: no server, no network (OPENUA_API_URL points at a closed port)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from openua import cli, demo
from openua.catalog import Catalog
from openua.config import get_settings
from openua.lake import Lake

from .conftest import TEST_SOURCES
from .test_demo import write_demo


@pytest.fixture
def env(tmp_path: Path, catalog_dir: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Settings for a scratch install; the settings cache is cleared before and after."""
    data = tmp_path / "data"
    monkeypatch.setenv("OPENUA_DATA_DIR", str(data))
    monkeypatch.setenv("OPENUA_CATALOG_DIR", str(catalog_dir))
    monkeypatch.setenv("OPENUA_API_URL", "http://127.0.0.1:1")
    for name in ("OPENUA_DB", "OPENUA_PUSH_URL", "OPENUA_PUSH_KEY", "OPENUA_PUSH_KEY_FILE"):
        monkeypatch.delenv(name, raising=False)
    get_settings.cache_clear()
    yield data
    get_settings.cache_clear()


def seed(data: Path) -> None:
    source = Catalog.load(get_settings().catalog_dir).require("test-json")
    lake = Lake(data / "lake.duckdb", data / "snapshots")
    lake.ingest(source, [{"id": 1, "name": "Київ"}, {"id": 2, "name": "Львів"}])
    lake.update_state("test-json", last_status="ok", total_records=2)
    lake.close()


def test_help_lists_every_command(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as exit_info:
        cli.main(["--help"])
    assert exit_info.value.code == 0
    out = capsys.readouterr().out
    for command in ("validate", "list", "fetch", "probe", "query", "serve", "restore", "translate", "push", "mcp", "demo"):
        assert command in out


def test_validate_reports_the_catalog(env: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert cli.main(["validate"]) == 0
    assert f"catalog ok: {len(TEST_SOURCES)} sources" in capsys.readouterr().out


def test_validate_one_file_and_its_duplicate_ids(env: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    good = tmp_path / "good.json"
    good.write_text(json.dumps([TEST_SOURCES[0]]), encoding="utf-8")
    assert cli.main(["validate", "--file", str(good)]) == 0
    twice = tmp_path / "twice.json"
    twice.write_text(json.dumps([TEST_SOURCES[0], TEST_SOURCES[0]]), encoding="utf-8")
    assert cli.main(["validate", "--file", str(twice)]) == 1
    assert "duplicate ids ['test-json']" in capsys.readouterr().err


def test_list_and_query_work_on_the_lake_directly(env: Path, capsys: pytest.CaptureFixture[str]) -> None:
    seed(env)
    assert cli.main(["list", "-q", "json"]) == 0
    assert "test-json" in capsys.readouterr().out
    assert cli.main(["query", "SELECT id, name FROM t_test_json ORDER BY id"]) == 0
    out = capsys.readouterr().out
    assert "id | name" in out and "1 | Київ" in out and "2 rows" in out
    assert cli.main(["query", "--json", "SELECT count(*) AS n FROM t_test_json"]) == 0
    assert json.loads(capsys.readouterr().out)["rows"] == [[2]]


def test_a_refused_query_exits_with_1_and_says_why(env: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert cli.main(["query", "DROP TABLE records"]) == 1
    assert "only read queries are allowed" in capsys.readouterr().err


def test_fetch_needs_something_to_fetch(env: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert cli.main(["fetch"]) == 1
    assert "give source ids" in capsys.readouterr().err


def test_selected_ids_by_all_category_or_name() -> None:
    rows = [{"id": "a", "category": "x"}, {"id": "b", "category": "y"}]
    parse = cli.main.__globals__["argparse"].Namespace
    assert cli._selected_ids(rows, parse(all=True, category=None, ids=[])) == ["a", "b"]
    assert cli._selected_ids(rows, parse(all=False, category="y", ids=[])) == ["b"]
    assert cli._selected_ids(rows, parse(all=False, category=None, ids=["a"])) == ["a"]


def test_print_results_counts_successes(capsys: pytest.CaptureFixture[str]) -> None:
    results = [{"source_id": "a", "status": "ok", "records": 3, "new": 1, "seconds": 0.2},
               {"source_id": "b", "status": "skipped", "reason": "needs a key"},
               {"source_id": "c", "status": "error", "error": "HTTP 500"}]
    assert cli._print_results(results) == 2
    out = capsys.readouterr().out
    assert "OK    a" in out and "SKIP  b" in out and "FAIL  c" in out and "1/3 succeeded" in out


def test_restore_rebuilds_the_lake_from_snapshots(env: Path, capsys: pytest.CaptureFixture[str]) -> None:
    seed(env)
    (env / "lake.duckdb").unlink()
    assert cli.main(["restore"]) == 0
    assert "restored 1 sources, 0 failed" in capsys.readouterr().out


def test_translate_imports_reports_and_exports(env: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    rows = tmp_path / "rows.json"
    rows.write_text(json.dumps([{"source": "Київ", "english": "Kyiv"}, {"source": "Рік 2026", "english": "Year"}]),
                    encoding="utf-8")
    out_file = tmp_path / "out.json"
    assert cli.main(["translate", "--import", str(rows), "--export", str(out_file), "--status"]) == 0
    out = capsys.readouterr().out
    assert "imported 1, rejected 1" in out and "numbers" in out and "done 1" in out
    assert [r["english"] for r in json.loads(out_file.read_text(encoding="utf-8"))] == ["Kyiv"]


def test_push_needs_a_running_server(env: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert cli.main(["push"]) == 1
    assert "start the server first" in capsys.readouterr().err


def test_an_unknown_source_is_a_clean_error(env: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert cli.main(["fetch", "no-such-source"]) == 1
    assert "unknown source" in capsys.readouterr().err


def test_demo_installs_into_its_own_folder_without_serving(
    env: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    folder = write_demo(tmp_path / "demo", {"test-json": [{"id": 1, "name": "Київ"}]})
    monkeypatch.setattr(demo, "DEMO_DIR", folder)
    monkeypatch.setenv("OPENUA_SCHEDULER", "1")
    target = tmp_path / "demo-data"
    assert cli.main(["demo", "--no-serve", "--data-dir", str(target), "--port", "8899"]) == 0
    out = capsys.readouterr().out
    assert "1 sources, 1 records" in out and "2026-12-25" in out
    settings = get_settings()
    assert settings.data_dir == target and not settings.scheduler_enabled and settings.port == 8899
    assert cli.main(["demo", "--no-serve", "--data-dir", str(target)]) == 0
    assert "already in" in capsys.readouterr().out


def test_demo_refuses_a_folder_with_someone_elses_lake(env: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
                                                       capsys: pytest.CaptureFixture[str]) -> None:
    monkeypatch.setattr(demo, "DEMO_DIR", write_demo(tmp_path / "demo", {"test-json": [{"id": 1}]}))
    seed(env)
    assert cli.main(["demo", "--no-serve", "--data-dir", str(env)]) == 1
    assert "not the demo's" in capsys.readouterr().err


def test_probe_skips_kinds_it_cannot_check_without_touching_the_network(
    env: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    folder = tmp_path / "custom-catalog"
    folder.mkdir()
    custom = {**TEST_SOURCES[0], "id": "walk", "recipe": {"kind": "custom", "custom": "openua.connectors.silpo:fetch"}}
    (folder / "00.json").write_text(json.dumps([custom]), encoding="utf-8")
    monkeypatch.setenv("OPENUA_CATALOG_DIR", str(folder))
    get_settings.cache_clear()
    assert cli.main(["probe"]) == 0
    assert "walk" in (out := capsys.readouterr().out) and "n/a (custom)" in out
