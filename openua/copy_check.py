"""Reads one copy of the lake from end to end and says whether it could be used. Run by ``lake_copy`` as a process
of its own, so that neither its memory nor a crash of DuckDB reaches the engine:

    python -I openua/copy_check.py <folder of the copy>

It never opens the copy itself. It opens a clone of it in ``<folder>/check``, writes to that one too, and removes it.
The last line printed is JSON: ``{"ok": ..., "problems": [...], "tables": ..., "rows": ...}``. Exit code 0: the copy
was judged, good or damaged. Anything else: the check itself did not get through, which says nothing about the copy.
Uses the standard library and DuckDB only, and no import from this package (``-I``).
"""

from __future__ import annotations

import contextlib
import ctypes
import json
import os
import sys
from pathlib import Path

import duckdb

LAKE = "lake.duckdb"
LOG = LAKE + ".wal"
NOTE = "copy.json"  # written by lake_copy: when it was taken, and the rows every table had at that moment
CHECK = "check"
LIMITS = {"memory_limit": "1GB", "threads": 2, "max_temp_directory_size": "5GB", "enable_external_access": False}
MAX_PROBLEMS = 20
# Not the copy's fault: these end the check without a verdict.
NO_VERDICT = (duckdb.OutOfMemoryException, duckdb.InterruptException, MemoryError)
FICLONE = 0x40049409  # Linux: share the blocks of another file (btrfs, xfs)


def clone(source: Path, target: Path) -> None:
    """A copy that shares its disk space with ``source`` until one of them changes: the same instant for 1 MB and
    100 GB. OSError where the disk cannot do that; never a slow copy instead, because the lake's writers wait."""
    if sys.platform == "darwin":
        libc = ctypes.CDLL(None, use_errno=True)
        if libc.clonefile(os.fsencode(source), os.fsencode(target), ctypes.c_uint32(0)):
            number = ctypes.get_errno()
            raise OSError(number, os.strerror(number), str(target))
        return
    try:
        import fcntl
    except ImportError as exc:
        raise OSError("this system cannot clone files") from exc
    with source.open("rb") as src, target.open("xb") as dst:
        fcntl.ioctl(dst, FICLONE, src.fileno())


def _name(text: str) -> str:
    return '"' + text.replace('"', '""') + '"'


def _first_line(exc: BaseException) -> str:
    return f"{type(exc).__name__}: {str(exc).strip()}".split("\n")[0][:200]


def read_table(con: duckdb.DuckDBPyConnection, table: str) -> tuple[int, int, int]:
    """(rows, rows with zero characters, rows with broken JSON), having read every value of the table."""
    columns = con.execute(
        "SELECT column_name, data_type FROM duckdb_columns() WHERE schema_name = 'main' AND table_name = ?", [table]
    ).fetchall()
    # Lists and structs too: as text, where a zero character stays one.
    texts = [_name(name) for name, kind in columns if "VARCHAR" in kind or "JSON" in kind]
    zeros = " OR ".join(f"contains({name}::VARCHAR, chr(0))" for name in texts) or "false"
    broken = " OR ".join(f"NOT json_valid({_name(name)})" for name, kind in columns if kind == "JSON") or "false"
    everything = ", ".join(_name(name) for name, _ in columns)
    [(rows, zeroed, unreadable, _)] = con.execute(
        f"SELECT count(*), count(*) FILTER ({zeros}), count(*) FILTER ({broken}), bit_xor(hash({everything})) FROM {_name(table)}"
    ).fetchall()
    return rows, zeroed, unreadable


def use_it(con: duckdb.DuckDBPyConnection) -> None:
    """What the engine does all day: store a known record again (which needs the index), then fold the log."""
    con.execute(
        "INSERT INTO records SELECT r.* FROM records r JOIN (SELECT source_id, min(record_key) AS record_key FROM records "
        "GROUP BY 1) USING (source_id, record_key) ON CONFLICT (source_id, record_key) DO UPDATE SET last_seen = excluded.last_seen"
    )
    con.execute("CHECKPOINT")


def judge(lake: Path, expected: dict[str, int]) -> dict[str, object]:
    problems: list[str] = []
    rows: dict[str, int] = {}
    try:
        con = duckdb.connect(str(lake), config=LIMITS)
    except NO_VERDICT:
        raise
    except duckdb.Error as exc:
        return {"ok": False, "problems": [f"it cannot be opened: {_first_line(exc)}"], "tables": 0, "rows": 0}
    try:
        tables = [name for (name,) in con.execute(
            "SELECT table_name FROM duckdb_tables() WHERE schema_name = 'main' ORDER BY 1").fetchall()]
        for table in tables:
            try:
                rows[table], zeroed, unreadable = read_table(con, table)
            except NO_VERDICT:
                raise
            except duckdb.Error as exc:
                problems.append(f"{table} cannot be read: {_first_line(exc)}")
                continue
            if zeroed:
                problems.append(f"{table}: {zeroed} rows with zero characters")
            if unreadable:
                problems.append(f"{table}: {unreadable} rows with broken JSON")
        for table in sorted(expected.keys() | set(tables)):
            if table in rows and rows[table] != expected.get(table):
                problems.append(f"{table}: {rows[table]} rows, the engine had {expected.get(table)}")
            elif table not in tables:
                problems.append(f"{table} is missing")
        if not problems:
            use_it(con)
            [(after,)] = con.execute("SELECT count(*) FROM records").fetchall()
            if after != rows["records"]:
                problems.append("records: storing a known record again added a row")
    except NO_VERDICT:
        raise
    except duckdb.Error as exc:
        problems.append(f"it cannot be used: {_first_line(exc)}")
    finally:
        with contextlib.suppress(duckdb.Error):
            con.close()
    return {"ok": not problems, "problems": problems[:MAX_PROBLEMS], "tables": len(tables), "rows": sum(rows.values())}


def step_back() -> None:
    """Last in every queue: the processor's and, on a Mac, the disk's."""
    os.nice(19)
    if sys.platform == "darwin":
        os.setpriority(os.PRIO_DARWIN_PROCESS, 0, os.PRIO_DARWIN_BG)


def main(folder: Path) -> int:
    step_back()
    expected = json.loads((folder / NOTE).read_text(encoding="utf-8"))["rows"]
    place = folder / CHECK
    place.mkdir(mode=0o700)
    for name in (LAKE, LOG):
        if (folder / name).exists():
            clone(folder / name, place / name)
    print(json.dumps(judge(place / LAKE, expected)))
    return 0


if __name__ == "__main__":
    sys.exit(main(Path(sys.argv[1])))
