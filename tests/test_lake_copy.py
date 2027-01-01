"""The daily copy of the lake: taken between two writes, checked by a process of its own, three good ones kept.

Real lakes, a real check process and really damaged files. Only the clone is replaced where the disk has none (CI).
"""

from __future__ import annotations

import asyncio
import datetime as dt
import fcntl
import json
import logging
import shutil
import threading
from pathlib import Path

import duckdb
import pytest
from fastapi.testclient import TestClient

from openua import api, cli, config, copy_check, lake, lake_copy
from openua.catalog import Source
from openua.copy_check import LAKE, LOG, NOTE
from openua.lake import LATEST_MARKER, Lake
from openua.lake_copy import DailyCopy, NoCopy, copies, remove, restore_copy

from .conftest import make_source

NIGHT = dt.datetime(2027, 1, 2, 4, 0)


@pytest.fixture(autouse=True)
def plenty_of_room(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setattr(lake_copy, "MIN_FREE_BYTES", 0)
    probe = tmp_path / "probe"
    probe.write_text("x")
    try:
        copy_check.clone(probe, tmp_path / "probe2")
    except OSError:  # a disk without clones: whole copies do for these small lakes
        monkeypatch.setattr(lake, "clone", shutil.copyfile)
        monkeypatch.setattr(lake_copy, "clone", shutil.copyfile)
        checker = tmp_path / "checker.py"
        checker.write_text(Path(copy_check.__file__).read_text().replace(
            "def main(folder: Path)", "import shutil\n\nclone = shutil.copyfile\n\n\ndef main(folder: Path)"))
        monkeypatch.setattr(lake_copy.copy_check, "__file__", str(checker))


class Clock:
    def __init__(self) -> None:
        self.now = NIGHT

    def __call__(self) -> dt.datetime:
        return self.now


@pytest.fixture
def stored(tmp_path: Path, source: Source):
    lake_ = Lake(tmp_path / "data" / LAKE, tmp_path / "data" / "snapshots")
    lake_.ingest(source, [{"id": n, "name": f"Київ {n}", "tags": ["a", "b"]} for n in range(50)])
    yield lake_
    lake_.close()


@pytest.fixture
def source() -> Source:
    return make_source("src-a")


@pytest.fixture
def daily(stored: Lake, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> DailyCopy:
    moment = iter(range(1000))  # every copy gets a second of its own
    monkeypatch.setattr(lake_copy, "utcnow", lambda: NIGHT + dt.timedelta(seconds=next(moment)))
    return DailyCopy(stored, tmp_path / "copies", dt.time(4, 0), tmp_path / "release.lock", clock=Clock())


def make(daily: DailyCopy) -> str:
    return asyncio.run(daily.make())


def zero_a_record(lake_: Lake) -> None:
    lake_._con.execute("ALTER TABLE records ALTER data TYPE VARCHAR")  # a JSON column refuses such a text from SQL
    lake_._con.execute("UPDATE records SET data = '{\"id\": \"' || repeat(chr(0), 16384) || '\"}' WHERE record_key = '7'")


def test_a_copy_is_made_checked_and_private(daily: DailyCopy, caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.INFO)
    assert make(daily) == "good"
    [copy] = copies(daily.root)
    assert sorted(p.name for p in copy.iterdir()) == [NOTE, LAKE, LOG]  # the clone the check used is gone
    assert daily.root.stat().st_mode & 0o777 == 0o700 and (copy / LAKE).stat().st_mode & 0o777 == 0o600
    assert json.loads((copy / NOTE).read_text())["rows"]["records"] == 50
    assert "writes waited" in caplog.text and "good" in caplog.text


def test_a_copy_taken_while_data_is_written_is_whole(daily: DailyCopy, source: Source) -> None:
    stop = threading.Event()

    def write() -> None:
        n = 0
        while not stop.is_set():
            n += 1
            daily.lake.ingest(source, [{"id": i, "round": n} for i in range(200 + n)])

    writer = threading.Thread(target=write)
    writer.start()
    try:
        assert [make(daily) for _ in range(3)] == ["good"] * 3
    finally:
        stop.set()
        writer.join()


def test_the_fourth_good_copy_removes_only_the_oldest(daily: DailyCopy) -> None:
    daily.root.mkdir()
    others = [daily.root / name for name in ("lake-20270101-193032", "way-back-20270101", "replaced-20270101-000000", "daily-notes")]
    for other in others:
        other.mkdir()
        (other / LAKE).write_text("not ours")
    names = []
    for _ in range(4):
        assert make(daily) == "good"
        names.append(copies(daily.root)[-1].name)
    assert [c.name for c in copies(daily.root)] == names[1:]
    assert all((other / LAKE).read_text() == "not ours" for other in others)


def test_a_damaged_copy_is_set_apart_and_removes_nothing(daily: DailyCopy, caplog: pytest.LogCaptureFixture) -> None:
    for _ in range(3):
        make(daily)
    good = copies(daily.root)
    zero_a_record(daily.lake)
    assert make(daily) == "damaged" and make(daily) == "damaged"
    assert copies(daily.root) == good
    assert len(copies(daily.root, "damaged")) == 1  # the second is not kept too: 10 GB a day would fill the disk
    assert "records: 1 rows with zero characters" in caplog.text
    assert daily.status()["damaged"] == 1 and daily.status()["last_try"] == "damaged"


def test_bytes_lost_on_the_disk_are_found(daily: DailyCopy, monkeypatch: pytest.MonkeyPatch) -> None:
    daily.lake._con.execute("CREATE TABLE big AS SELECT i, md5(i::VARCHAR) AS t FROM range(200000) r(i)")
    daily.lake._con.execute("CHECKPOINT")
    take = daily._take

    def take_and_break(copy: Path) -> None:
        take(copy)
        with (copy / LAKE).open("r+b") as handle:
            handle.seek((copy / LAKE).stat().st_size // 2)
            handle.write(b"\0" * 16384)

    monkeypatch.setattr(daily, "_take", take_and_break)
    assert make(daily) == "damaged" and not copies(daily.root)


def judged(tmp_path: Path, rows: dict[str, int], *statements: str) -> dict:
    path = tmp_path / "small.duckdb"
    con = duckdb.connect(str(path))
    for statement in ("CREATE TABLE records (source_id VARCHAR, record_key VARCHAR, last_seen TIMESTAMP, data JSON, PRIMARY KEY (source_id, record_key))",
                      "INSERT INTO records VALUES ('a', 'k', now()::TIMESTAMP, '{}')", *statements):
        con.execute(statement)
    con.close()
    return copy_check.judge(path, {"records": 1, **rows})


def test_what_the_check_finds(tmp_path: Path) -> None:
    for folder in "abcde":
        (tmp_path / folder).mkdir()
    assert judged(tmp_path / "a", {})["ok"]
    assert judged(tmp_path / "b", {"records": 2})["problems"] == ["records: 1 rows, the engine had 2"]
    assert judged(tmp_path / "c", {"gone": 3})["problems"] == ["gone is missing"]
    nested = judged(tmp_path / "d", {"n": 1}, "CREATE TABLE n AS SELECT {'x': ['a' || chr(0)]} AS s, NULL::INTEGER AS i")
    assert nested["problems"] == ["n: 1 rows with zero characters"]
    (tmp_path / "e" / "small.duckdb").write_bytes(b"\0" * 20000)
    assert "cannot be opened" in copy_check.judge(tmp_path / "e" / "small.duckdb", {})["problems"][0]


def test_a_check_out_of_memory_is_no_verdict(daily: DailyCopy, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture) -> None:
    checker = daily.root.parent / "broken.py"
    checker.write_text("raise MemoryError('too little')")
    monkeypatch.setattr(lake_copy.copy_check, "__file__", str(checker))
    assert make(daily) == "failed"
    assert not copies(daily.root) and not copies(daily.root, "damaged") and not copies(daily.root, "unchecked")
    assert "too little" in caplog.text
    checker.write_text("import os, signal\nos.kill(os.getpid(), signal.SIGSEGV)")
    assert make(daily) == "damaged"  # DuckDB brought down by the file itself


def test_an_interrupted_copy_never_counts_and_is_cleared_away(daily: DailyCopy, monkeypatch: pytest.MonkeyPatch) -> None:
    async def cut_off() -> None:
        sleeper = daily.root.parent / "sleeper.py"
        sleeper.write_text("import time\ntime.sleep(60)")
        with monkeypatch.context() as patch:
            patch.setattr(lake_copy.copy_check, "__file__", str(sleeper))
            task = asyncio.create_task(daily.make())
            while not copies(daily.root, "unchecked") or not (copies(daily.root, "unchecked")[0] / NOTE).exists():
                await asyncio.sleep(0.01)
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)

    asyncio.run(cut_off())
    assert len(copies(daily.root, "unchecked")) == 1 and not copies(daily.root)
    assert daily.notes()["result"] == "running"
    assert make(daily) == "good" and not copies(daily.root, "unchecked")


@pytest.mark.parametrize("why", ["room", "release", "lake", "inside", "another"])
def test_no_copy_is_made_at_a_bad_moment(daily: DailyCopy, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture, why: str) -> None:
    daily.root.mkdir()
    daily.busy_lock.touch()
    with daily.busy_lock.open() as release, (daily.root / ".lock").open("w") as other:
        if why == "room":
            monkeypatch.setattr(lake_copy, "MIN_FREE_BYTES", 10**18)
        elif why == "release":
            fcntl.flock(release, fcntl.LOCK_EX)
        elif why == "lake":
            monkeypatch.setattr(daily.lake, "fatal_error", lambda: "invalidated")
        elif why == "inside":
            daily.root = daily.lake.db_path.parent / "copies"
        else:
            fcntl.flock(other, fcntl.LOCK_EX)
        assert make(daily) == "skipped"
    words = {"room": "GB free", "release": "a release is running", "lake": "does not work", "inside": "inside the data folder",
             "another": "another copy"}
    assert words[why] in caplog.text and not copies(daily.root) and not copies(daily.root, "unchecked")


def test_when_a_copy_is_due(daily: DailyCopy) -> None:
    daily.root.mkdir()
    clock = daily._clock
    clock.now = NIGHT - dt.timedelta(minutes=1)
    assert not daily.due()
    clock.now = NIGHT
    assert daily.due()
    daily._note(day="2027-01-02", tries=1, at=clock.now.isoformat(), result="skipped")
    assert not daily.due()
    clock.now = NIGHT + dt.timedelta(hours=1)
    assert daily.due()  # tried again
    daily._note(tries=3)
    assert not daily.due()  # not all night
    daily._note(tries=1, result="good")
    assert not daily.due()
    clock.now = NIGHT + dt.timedelta(days=1, hours=7)
    assert not daily.due()  # missed: not in the middle of the day
    clock.now = NIGHT + dt.timedelta(days=1)
    assert daily.due()
    daily._notes.write_text("{half")
    assert daily.due() and daily.notes() == {}


def test_a_missed_copy_shows(daily: DailyCopy, monkeypatch: pytest.MonkeyPatch) -> None:
    assert daily.status() == {"last_good": None, "last_try": None, "good": 0, "damaged": 0, "late": False}
    with monkeypatch.context() as patch:
        patch.setattr(lake_copy, "utcnow", lambda: NIGHT + dt.timedelta(hours=31))
        assert daily.status()["late"]  # the very first one never came
    make(daily)
    assert daily.status()["good"] == 1 and not daily.status()["late"]
    monkeypatch.setattr(lake_copy, "utcnow", lambda: NIGHT + dt.timedelta(hours=31))
    assert daily.status()["late"]


def test_the_engine_takes_the_copy_by_itself_and_goes_on_after_a_failure(
    daily: DailyCopy, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    monkeypatch.setattr(lake_copy, "SETTLE_SECONDS", 0)
    monkeypatch.setattr(lake_copy, "LOOK_EVERY_SECONDS", 0.01)
    prepare, calls = daily._prepare, []

    def fail_once() -> None:
        calls.append(1)
        if len(calls) == 1:
            raise OSError("no such disk")
        prepare()

    monkeypatch.setattr(daily, "_prepare", fail_once)

    async def until_done() -> None:
        task = asyncio.create_task(daily.run_forever())
        while daily.notes().get("result") != "good":
            await asyncio.sleep(0.05)
        await asyncio.sleep(0.1)
        task.cancel()

    asyncio.run(asyncio.wait_for(until_done(), 30))
    assert "no such disk" in caplog.text and len(copies(daily.root)) == 1  # and only one that day


def test_only_its_own_copies_can_be_removed(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    for name in ("lake-20270101-193032", "daily-20270101-193032-x", "way-back-20270101"):
        (tmp_path / name).mkdir()
        with pytest.raises(ValueError):
            remove(tmp_path, tmp_path / name)
    elsewhere = tmp_path / "other" / "daily-20270101-193032"
    elsewhere.mkdir(parents=True)
    with pytest.raises(ValueError):
        remove(tmp_path, elsewhere)
    (tmp_path / "daily-20270102-000000").symlink_to(elsewhere)
    with pytest.raises(ValueError):
        remove(tmp_path, tmp_path / "daily-20270102-000000")
    ours = tmp_path / "daily-20270103-000000"
    ours.mkdir()
    (ours / LAKE).touch()
    (ours / "letter.txt").touch()
    assert not remove(tmp_path, ours) and (ours / LAKE).exists()  # somebody put something there: hands off
    (ours / "letter.txt").unlink()
    assert remove(tmp_path, ours) and not ours.exists()


def price(lake_: Lake) -> int:
    return lake_._con.execute("SELECT (data->>'price')::INTEGER FROM records WHERE record_key = '5'").fetchall()[0][0]


def test_the_way_back(daily: DailyCopy, source: Source, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    old = [{"id": n, "price": 1} for n in range(20)]
    new = [{"id": n, "price": 2} for n in range(20)]
    lake_ = daily.lake
    monkeypatch.setattr(lake_copy, "utcnow", lake.utcnow)  # the marks on the snapshots carry the real time
    lake_.ingest(source, old, dt.datetime(2027, 1, 1))
    make(daily)
    [copy] = copies(daily.root)
    lake_.ingest(source, new, dt.datetime(2027, 1, 2))
    monkeypatch.setenv("OPENUA_DATA_DIR", str(lake_.db_path.parent))
    monkeypatch.setenv("OPENUA_COPY_DIR", str(daily.root))
    config.get_settings.cache_clear()
    try:
        assert cli.main(["copies"]) == 0 and f"{copy.name}  good" in capsys.readouterr().out
        assert cli.main(["copies", "--restore", "daily-20200101-000000"]) == 1
        lake_.close()
        assert cli.main(["copies", "--restore", copy.name]) == 0
    finally:
        config.get_settings.cache_clear()
    assert copy.is_dir()  # the copy stays
    assert len(list(daily.root.glob("replaced-*/" + LAKE))) == 1
    again = Lake(lake_.db_path, lake_.snapshots_dir)
    try:
        assert price(again) == 1
        # The publisher's answer is the one of the newest snapshot, which the restored lake never stored.
        assert not again.ingest(source, new, dt.datetime(2027, 1, 3)).unchanged
        assert price(again) == 2
    finally:
        again.close()
    assert not (lake_.snapshots_dir / "src-a" / LATEST_MARKER).read_text().endswith("20270102T000000.jsonl.gz\n")


def test_a_lake_in_use_is_not_replaced(daily: DailyCopy, tmp_path: Path) -> None:
    import subprocess
    import sys

    make(daily)
    [copy] = copies(daily.root)
    busy = tmp_path / "busy.duckdb"
    holder = subprocess.Popen([sys.executable, "-c", f"import duckdb; c = duckdb.connect({str(busy)!r}); c.execute('CREATE TABLE a(i INT)'); print('up', flush=True); input()"],
                              stdin=subprocess.PIPE, stdout=subprocess.PIPE)
    try:
        holder.stdout.readline()
        with pytest.raises(NoCopy, match="stop the server"):
            restore_copy(copy.name, daily.root, busy, tmp_path / "data" / "snapshots")
    finally:
        holder.communicate(b"\n")
    assert busy.exists()


def test_health_says_how_the_copies_are(settings, tmp_path: Path) -> None:
    import dataclasses

    with TestClient(api.create_app(settings)) as client:
        assert "copy" not in client.get("/api/health").json()  # off by default
        assert "copy_late" not in client.get("/api/stats").json()
    with TestClient(api.create_app(dataclasses.replace(settings, copy_dir=tmp_path / "copies"))) as client:
        answer = client.get("/api/health")
        assert answer.json()["copy"] == {"last_good": None, "last_try": None, "good": 0, "damaged": 0, "late": False}
        assert str(tmp_path) not in answer.text


@pytest.mark.parametrize("state", ["fine", "late", "unreadable"])
def test_one_yes_or_no_goes_to_the_online_copy(settings, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, state: str) -> None:
    import dataclasses

    from openua.online import LocalReader, stats_row

    with TestClient(api.create_app(dataclasses.replace(settings, copy_dir=tmp_path / "copies"))) as client:
        service = client.app.state.service
        if state == "late":
            service.copies._started -= dt.timedelta(hours=31)
        elif state == "unreadable":
            def refuse(*_: object) -> None:
                raise PermissionError("no")

            monkeypatch.setattr(lake_copy, "copies", refuse)
        late = state != "fine"
        assert client.get("/api/stats").json()["copy_late"] is late
        pushed = json.loads(stats_row(LocalReader(service, client.app.state.views)).body)
        assert pushed["copy_late"] is late
        assert [key for key in pushed if "cop" in key] == ["copy_late"]  # no times, no counts


def test_the_settings(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("OPENUA_COPY_DIR", str(tmp_path))
    monkeypatch.setenv("OPENUA_COPY_AT", "03:20")
    config.get_settings.cache_clear()
    assert config.get_settings().copy_at == dt.time(3, 20) and config.get_settings().copy_dir == tmp_path.resolve()
    monkeypatch.setenv("OPENUA_COPY_AT", "at night")
    config.get_settings.cache_clear()
    with pytest.raises(ValueError, match="OPENUA_COPY_AT"):
        config.get_settings()
    config.get_settings.cache_clear()
