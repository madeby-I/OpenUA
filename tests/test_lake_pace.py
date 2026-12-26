"""The engine must stay as fast after a day as after a minute.

DuckDB folds its write-ahead log into the lake file only while no other connection has a read open. A result
that was not read to its end counts as open for as long as its thread sits idle, so one forgotten row is enough
to let the log, the memory and every query grow for hours.
"""

from __future__ import annotations

import logging
import threading
import time
from collections.abc import Callable, Iterator
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import duckdb
import pytest

from openua import public_records
from openua.lake import NOTHING, Lake, QueryRejected, QueryTimeout
from openua.policy import Policy, PolicyFile

from .conftest import make_source

ROWS = [{"id": n, "name": f"row {n}"} for n in range(1200)]  # more than one batch of a search
HIDE_PHONE = Policy(PolicyFile.model_validate({"sources": {"src-a": {"hide": ["phone"]}}}))


@pytest.fixture
def idle_thread() -> Iterator[Callable[..., Any]]:
    """Runs work on one thread that stays alive afterwards, like a worker of the engine's pools."""
    with ThreadPoolExecutor(max_workers=1) as pool:
        yield lambda work, *args, **kwargs: pool.submit(work, *args, **kwargs).result()


def can_fold(lake: Lake) -> bool:
    writer = lake._con.cursor()  # not through the lake: its next write would end what its last one left open
    try:
        writer.execute("INSERT INTO source_checks (source_id, memo) VALUES ('probe', '')")
        writer.execute("UPDATE source_checks SET memo = 'changed'")  # an open read only stands in the way of changed rows
        writer.execute("CHECKPOINT")
        return True
    except duckdb.TransactionException:
        return False
    finally:
        writer.close()


def refused(lake: Lake) -> None:
    with pytest.raises(QueryRejected):
        lake.query("SELECT * FROM lake.main.records")


def timed_out(lake: Lake) -> None:
    with pytest.raises(QueryTimeout):
        lake.query("SELECT count(*) FROM range(100000000) a, range(100000) b", timeout=0.2)


READS: dict[str, Callable[[Lake], Any]] = {
    "a headline: one row of one": lambda lake: lake.query("SELECT count(*) FROM t_src_a", limit=1),
    "a block that fills its limit": lambda lake: lake.query("SELECT * FROM t_src_a", limit=10),
    "a block below its limit": lambda lake: lake.query("SELECT * FROM t_src_a", limit=500),
    "a statement without our limit": lambda lake: lake.query("EXPLAIN SELECT * FROM t_src_a", limit=1),
    "a refused query": refused,
    "a query stopped by its time budget": timed_out,
    "records": lambda lake: lake.records("src-a", limit=5),
    "records, searched": lambda lake: lake.records("src-a", limit=5, q="row"),
    "search": lambda lake: lake.search("row", limit=5),
    "stats": lambda lake: lake.stats(),
    "count": lambda lake: lake.count("src-a"),
    "the same data pulled again": lambda lake: lake.ingest(make_source(), ROWS),
    "the size of the masked copy": lambda lake: public_records.summary(lake._con),
}


@pytest.mark.parametrize("policy", [Policy(), HIDE_PHONE], ids=["open", "masked"])
@pytest.mark.parametrize("name", READS)
def test_no_read_stays_open_on_an_idle_thread(lake: Lake, idle_thread: Callable[..., Any], policy: Policy, name: str) -> None:
    lake.set_policy(policy)
    lake.ingest(make_source(), ROWS)
    idle_thread(READS[name], lake)
    assert can_fold(lake), f"{name}: the read is still open, so DuckDB cannot fold its log"


def test_the_log_stays_small_while_pages_are_read(lake: Lake) -> None:
    """Rounds of pulls with idle readers around: DuckDB folds the log by itself once it passes 16 MB."""
    ready, done = threading.Barrier(5), threading.Event()

    def reader() -> None:
        lake.query("SELECT count(*) FROM t_src_a", limit=1)
        ready.wait(30)
        done.wait(60)

    source = make_source()
    lake.ingest(source, ROWS)
    threads = [threading.Thread(target=reader) for _ in range(4)]
    for thread in threads:
        thread.start()
    ready.wait(30)
    log = lake.db_path.with_name(lake.db_path.name + ".wal")
    sizes = []
    try:
        for turn in range(12):
            lake.ingest(source, [{"id": n, "text": f"{turn}-{n}-" + "x" * 3000} for n in range(1000)])
            sizes.append(log.stat().st_size if log.exists() else 0)
    finally:
        done.set()
        for thread in threads:
            thread.join()
    assert max(sizes) < 40_000_000 and min(sizes[4:]) < 16_000_000, [s // 1_000_000 for s in sizes]


# ---------------------------------------------------------------- a lake that is never quiet (openua.folding)
def log_size(lake: Lake) -> int:
    return lake._folding.log_bytes()


def rewrite(lake: Lake, turn: int) -> None:
    """About 3 MB of log."""
    lake.ingest(make_source(), [{"id": n, "text": f"{turn}-{n}-" + "x" * 3000} for n in range(1000)])


@pytest.fixture
def slow_read(lake: Lake) -> Iterator[Callable[[], threading.Event]]:
    """Starts a read on its own thread that stays open until its event is set, or the test ends."""
    events: list[threading.Event] = []
    threads: list[threading.Thread] = []

    def start() -> threading.Event:
        begun, end = threading.Event(), threading.Event()

        def work() -> None:
            with lake._reading() as cur:
                cur.execute("SELECT * FROM records").fetchmany(1)
                begun.set()
                end.wait(30)

        thread = threading.Thread(target=work)
        thread.start()
        events.append(end)
        threads.append(thread)
        assert begun.wait(10)
        return end

    yield start
    for event in events:
        event.set()
    for thread in threads:
        thread.join()


def test_reads_that_always_overlap_cannot_keep_the_log_from_being_folded(lake: Lake) -> None:
    rewrite(lake, 0)
    lake._folding.fold_at = 10_000_000
    done, waits = threading.Event(), []

    def reader(start_after: float) -> None:
        time.sleep(start_after)
        while not done.is_set():
            asked = time.monotonic()
            with lake._reading() as cur:
                waits.append(time.monotonic() - asked)
                cur.execute("SELECT * FROM records").fetchmany(1)
                time.sleep(0.2)

    threads = [threading.Thread(target=reader, args=(n * 0.07,)) for n in range(3)]
    for thread in threads:
        thread.start()
    time.sleep(0.3)
    sizes = []
    try:
        for turn in range(1, 25):
            rewrite(lake, turn)
            sizes.append(log_size(lake))
    finally:
        done.set()
        for thread in threads:
            thread.join()
    assert max(sizes) < 20_000_000, [size // 10**6 for size in sizes]
    assert max(waits) < 10  # the running reads and the fold, however slow the machine


def test_a_read_that_does_not_end_is_left_alone(lake: Lake, slow_read: Callable[[], threading.Event], caplog: pytest.LogCaptureFixture) -> None:
    rewrite(lake, 0)
    lake._folding.fold_at, lake._folding.hold = 1_000_000, 0.2
    end = slow_read()
    with caplog.at_level(logging.WARNING, "openua.folding"):
        rewrite(lake, 1)
        rewrite(lake, 2)
    [warning] = [record.getMessage() for record in caplog.records]  # one try, then a rest
    assert "MB and was not folded" in warning and "next try in 2s" in warning
    assert lake.count("src-a") == 1000  # and nobody waits at the gate meanwhile
    end.set()
    lake._folding._rest_until[False] = 0.0
    rewrite(lake, 3)
    assert log_size(lake) < 1_000_000


def test_a_very_large_log_waits_for_the_longest_read(lake: Lake, slow_read: Callable[[], threading.Event]) -> None:
    rewrite(lake, 0)
    lake._folding.fold_at, lake._folding.fold_must, lake._folding.hold = 1_000_000, 2_000_000, 0.0
    end = slow_read()
    threading.Timer(0.5, end.set).start()
    rewrite(lake, 1)
    assert log_size(lake) < 1_000_000


def test_a_thread_never_waits_for_itself(lake: Lake) -> None:
    rewrite(lake, 0)
    lake._folding.fold_at = lake._folding.fold_must = 1
    began = time.monotonic()
    with lake._reading():
        assert lake.count("src-a") == 1000
        lake.update_state("src-a", last_status="ok")  # a write inside a read: the fold waits for another time
    assert time.monotonic() - began < 5
    lake._folding._rest_until[True] = 0.0
    lake.update_state("src-a", last_status="held")
    assert log_size(lake) == 0


# ---------------------------------------------------------------- and every read ends
ENDLESS = "SELECT count(*) FROM range(100000000) a, range(100000) b"
SLOW_READS: dict[str, Callable[[Lake], Any]] = {
    "records": lambda lake: lake.records("src-a", limit=5),
    "records, searched": lambda lake: lake.records("src-a", limit=5, q="row"),
    "search": lambda lake: lake.search("row", limit=5),
    "stats": lambda lake: lake.stats(),
    "a query": lambda lake: lake.query("SELECT count(*) FROM t_src_a", timeout=0.2),
}


class Slow:
    """A connection on which every statement first takes forever."""

    def __init__(self, cursor: duckdb.DuckDBPyConnection) -> None:
        self._cursor = cursor

    def __getattr__(self, name: str) -> Any:
        return getattr(self._cursor, name)

    def execute(self, sql: str, *args: Any) -> Any:
        if sql != NOTHING:
            self._cursor.execute(ENDLESS)
        return self._cursor.execute(sql, *args)


@pytest.mark.parametrize("policy", [Policy(), HIDE_PHONE], ids=["open", "masked"])
@pytest.mark.parametrize("name", SLOW_READS)
def test_no_read_outlasts_its_limit(lake: Lake, monkeypatch: pytest.MonkeyPatch, policy: Policy, name: str) -> None:
    lake.set_policy(policy)
    lake.ingest(make_source(), ROWS)
    connection, reader = lake._con, Slow(lake._reader())
    monkeypatch.setattr(lake, "_reader", lambda: reader)
    monkeypatch.setattr(lake, "_con", SimpleNamespace(cursor=lambda: Slow(connection.cursor())))
    monkeypatch.setattr(lake, "longest_read", 0.2)
    began = time.monotonic()
    with pytest.raises(QueryTimeout):
        SLOW_READS[name](lake)
    assert time.monotonic() - began < 10
    monkeypatch.undo()
    assert can_fold(lake)


def test_counting_the_snapshots_does_not_hold_up_the_fold(lake: Lake, monkeypatch: pytest.MonkeyPatch) -> None:
    lake.ingest(make_source(), ROWS)
    reads: list[int] = []
    folder = SimpleNamespace(rglob=lambda pattern: reads.append(lake._folding._reads) or [])
    monkeypatch.setattr(lake, "snapshots_dir", folder)
    lake.stats()
    assert reads == [0]


def test_a_fold_that_is_interrupted_opens_the_gate_again(lake: Lake, monkeypatch: pytest.MonkeyPatch) -> None:
    def interrupted(*_: Any) -> None:
        raise KeyboardInterrupt

    rewrite(lake, 0)
    lake._folding.fold_at = 1
    monkeypatch.setattr(lake._folding._gate, "wait_for", interrupted)
    with pytest.raises(KeyboardInterrupt):
        lake.update_state("src-a", last_status="ok")
    monkeypatch.undo()
    began = time.monotonic()
    assert lake.count("src-a") == 1000
    assert time.monotonic() - began < 5


# ---------------------------------------------------------------- and the lake can always be counted and closed
def test_a_snapshot_pruned_while_it_is_counted_is_not_an_error(lake: Lake, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A pull prunes old snapshots while the pusher asks for the stats: that answer failed a push."""
    lake.ingest(make_source(), ROWS)
    kept = list(lake.snapshots_dir.rglob("*.jsonl.gz"))
    monkeypatch.setattr(lake, "snapshots_dir", SimpleNamespace(rglob=lambda pattern: [*kept, tmp_path / "pruned.jsonl.gz"]))
    assert lake.stats()["snapshot_bytes"] == sum(path.stat().st_size for path in kept) > 0


@pytest.mark.parametrize("kind", ["page", "internal"])
def test_the_lake_closes_while_a_read_runs(lake: Lake, kind: str) -> None:
    lake.ingest(make_source(), ROWS)
    ended: list[BaseException] = []

    def endless() -> None:
        try:
            with lake._reading() if kind == "page" else lake._cursor() as cursor:
                cursor.execute(ENDLESS).fetchall()
        except Exception as exc:
            ended.append(exc)

    reader = threading.Thread(target=endless)
    reader.start()
    time.sleep(0.5)
    gone = lake._con.cursor()
    gone.close()
    lake._running.add(gone)  # a read that ended, and closed its cursor, while close() was stopping it
    began = time.monotonic()
    lake.close()
    reader.join(10)
    assert time.monotonic() - began < 5
    assert not reader.is_alive() and isinstance(ended[0], duckdb.ConnectionException), ended
    with pytest.raises(duckdb.ConnectionException):
        lake.count("src-a")  # after the end, a read says so at once instead of waiting at the gate


def test_a_pull_stored_again_after_a_slow_read_is_stored_in_full(lake: Lake, monkeypatch: pytest.MonkeyPatch) -> None:
    """The scheduler tries a slow ingest again; the first try must not leave a snapshot that says "unchanged"."""
    lake.ingest(make_source(), ROWS[:10])
    connection = lake._con
    monkeypatch.setattr(lake, "_con", SimpleNamespace(cursor=lambda: Slow(connection.cursor()), execute=connection.execute))
    monkeypatch.setattr(lake, "longest_read", 0.2)
    with pytest.raises(QueryTimeout):
        lake.ingest(make_source(), ROWS[:20])
    monkeypatch.undo()
    lake.ingest(make_source(), ROWS[:20])
    assert lake.count("src-a") == 20
