"""A lake DuckDB has given up on ends the program, once and clearly, and does not make it start in a tight loop.

On 31 December 2026 the engine ran on for 36 hours with such a lake: every page, pull and push failed, each caught its
own error, and /api/health said ok. The failure here is a real one: DuckDB's own switch that breaks a checkpoint.
"""

from __future__ import annotations

import functools
import json
import logging
import os
import signal
import subprocess
import sys
import threading
import time
from pathlib import Path

import duckdb
import pytest
from fastapi.testclient import TestClient

from openua import api, lake_watch
from openua.lake import Lake
from openua.lake_watch import PAUSES, LakeWatch

BREAKABLE = "SET GLOBAL debug_checkpoint_abort = 'before_truncate'"


@pytest.fixture
def breakable(monkeypatch: pytest.MonkeyPatch) -> None:
    """Every lake opened from now on breaks at its first checkpoint (its settings are locked once it is open)."""
    limits = Lake._apply_resource_limits

    def with_switch(self: Lake) -> None:
        limits(self)
        self._con.execute(BREAKABLE)

    monkeypatch.setattr(Lake, "_apply_resource_limits", with_switch)


def break_lake(lake: Lake) -> None:
    lake.update_state("src-a", last_status="ok")
    with pytest.raises(duckdb.FatalException):
        lake._con.execute("CHECKPOINT")


class Ends:
    def __init__(self) -> None:
        self.asked, self.forced = threading.Event(), threading.Event()

    def force(self, code: int) -> None:
        assert code
        self.forced.set()


def watching(lake: Lake, ends: Ends, on_failure=lambda: None) -> LakeWatch:
    watch = LakeWatch(lake, on_failure, look_every=0.01, end=ends.asked.set, force=ends.force)
    watch.start()
    return watch


def test_a_failed_lake_is_told_from_a_busy_one(breakable: None, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    lake = Lake(tmp_path / "lake.duckdb", tmp_path / "snapshots")
    assert lake.fatal_error() is None
    with monkeypatch.context() as patch:
        class Full:
            def cursor(self) -> None:
                raise duckdb.OutOfMemoryException("failed to allocate data")

        patch.setattr(lake, "_con", Full())
        assert lake.fatal_error() is None
    break_lake(lake)
    assert "database has been invalidated" in lake.fatal_error()
    lake.close()
    again = Lake(tmp_path / "lake.duckdb", tmp_path / "snapshots")  # opening it again is the cure, and nothing is lost
    assert again.fatal_error() is None and again.source_state("src-a")["last_status"] == "ok"
    again.close()


def test_a_failed_lake_ends_the_program_and_says_so_once(
    breakable: None, lake: Lake, caplog: pytest.LogCaptureFixture, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(lake_watch, "CLEAN_END_SECONDS", 0.05)
    ends, told = Ends(), threading.Event()
    watch = watching(lake, ends, told.set)
    time.sleep(0.1)
    assert not ends.asked.is_set() and watch.failure is None
    break_lake(lake)
    assert ends.asked.wait(5) and told.is_set() and "invalidated" in watch.failure
    assert ends.forced.wait(5)  # nothing ended within CLEAN_END_SECONDS
    said = [r.getMessage() for r in caplog.records if r.levelno == logging.CRITICAL and "must start again" in r.getMessage()]
    assert len(said) == 1 and "ending now" in said[0]


def test_ends_soon_after_each_other_are_spaced_out(breakable: None, lake: Lake, caplog: pytest.LogCaptureFixture) -> None:
    now = time.time()
    notes = lake.db_path.with_name("lake.duckdb.failures")
    notes.write_text(json.dumps([now - lake_watch.COUNT_WITHIN - 60, now - 120, now - 60]))  # the first one is long ago
    ends, told = Ends(), threading.Event()
    watch = watching(lake, ends, told.set)
    break_lake(lake)
    assert told.wait(5)  # work stops at once, the end waits
    assert not ends.asked.wait(0.2)
    assert any(f"ending in {PAUSES[2]} s" in r.getMessage() for r in caplog.records)
    assert len(json.loads(notes.read_text())) == 3
    watch.stop()  # Ctrl-C or SIGTERM while it waits
    watch._thread.join(5)
    assert not watch._thread.is_alive() and not ends.asked.is_set()


@pytest.mark.parametrize("text", ["", "{", '{"a": 1}', "[null]"])
def test_damaged_notes_count_as_none(breakable: None, lake: Lake, text: str) -> None:
    lake.db_path.with_name("lake.duckdb.failures").write_text(text)
    ends = Ends()
    watch = watching(lake, ends)
    break_lake(lake)
    assert ends.asked.wait(5)
    assert watch.failure


def test_health_is_no_longer_ok_and_no_source_is_asked(breakable: None, settings, monkeypatch: pytest.MonkeyPatch) -> None:
    ends = Ends()
    monkeypatch.setattr(api, "LakeWatch", functools.partial(LakeWatch, look_every=0.01, end=ends.asked.set, force=ends.force))
    with TestClient(api.create_app(settings)) as client:
        assert client.get("/api/health").json()["ok"] is True
        break_lake(client.app.state.service.lake)
        assert ends.asked.wait(5)
        answer = client.get("/api/health")
        assert answer.status_code == 503 and answer.json()["ok"] is False
        assert client.app.state.service.scheduler._stop.is_set()


SERVER = f"""
import functools, sys, threading, time
from pathlib import Path
import uvicorn
from openua import api, lake
from openua.config import get_settings

if sys.argv[1] == "break":
    limits = lake.Lake._apply_resource_limits
    def with_switch(self):
        limits(self)
        self._con.execute({BREAKABLE!r})
    lake.Lake._apply_resource_limits = with_switch
api.LakeWatch = functools.partial(api.LakeWatch, look_every=0.05)
app = api.create_app()

def act():
    while not hasattr(app.state, "lake_watch"):
        time.sleep(0.05)
    the_lake = app.state.service.lake
    print("status", (the_lake.source_state("src-a") or {{}}).get("last_status"), flush=True)
    if sys.argv[1] == "break":
        the_lake.update_state("src-a", last_status="ok")
        try:
            the_lake._con.execute("CHECKPOINT")
        except Exception as exc:
            print(type(exc).__name__, flush=True)
    else:
        time.sleep(0.5)
        print("failure", app.state.lake_watch.failure, flush=True)
        import os, signal
        os.kill(os.getpid(), signal.SIGTERM)

threading.Thread(target=act, daemon=True).start()
uvicorn.run(app, host="127.0.0.1", port=0)
"""


@pytest.mark.skipif(sys.platform == "win32", reason="signals")
def test_the_real_server_ends_by_itself_and_the_next_start_has_the_data(tmp_path: Path, catalog_dir: Path) -> None:
    env = {**os.environ, "OPENUA_DATA_DIR": str(tmp_path / "data"), "OPENUA_CATALOG_DIR": str(catalog_dir), "OPENUA_SCHEDULER": "off"}
    env.pop("OPENUA_PUSH_URL", None)

    def serve(how: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run([sys.executable, "-c", SERVER, how], env=env, capture_output=True, text=True, timeout=40,
                              cwd=Path(api.__file__).parents[1])

    broken = serve("break")
    assert "FatalException" in broken.stdout, broken.stderr
    assert broken.returncode in (-signal.SIGTERM, 128 + signal.SIGTERM), broken.stderr  # not 0: it did not end well
    assert broken.stderr.count("must start again") + broken.stdout.count("must start again") == 1, broken.stderr
    assert "Application shutdown complete" in broken.stderr
    again = serve("plain")
    assert "status ok" in again.stdout and "failure None" in again.stdout, again.stderr
