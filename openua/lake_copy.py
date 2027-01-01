"""One copy of the lake a day, checked before it counts, the last three good ones kept. Off unless OPENUA_COPY_DIR is set.

The engine holds the lake open, and DuckDB lets no other program open it, so the engine takes the copy itself: under
its own write lock, when no write is half done, the lake file and its log are cloned together. That needs no
CHECKPOINT, which would hold up writes and reads for many seconds and is the step at which a failing lake breaks.

The copy is then read from end to end by a process of its own (``copy_check``). In OPENUA_COPY_DIR:

    daily-<UTC time>      checked and good; the newest ``KEEP`` stay
    unchecked-<UTC time>  being checked, or left by an engine that ended meanwhile: removed before the next copy
    damaged-<UTC time>    did not pass. Kept for a look, one at most; never counts and never pushes out a good one
    replaced-<UTC time>   the lake a restore took out of use; never removed by this module

Copies hold what the data policy hides from every page, so the folder is readable for its owner only, and it must lie
outside the data folder, the one place the lake's own SQL can reach.
"""

from __future__ import annotations

import asyncio
import contextlib
import datetime as dt
import json
import logging
import os
import re
import shutil
import sys
import time
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

from . import copy_check
from .background import in_background
from .copy_check import CHECK, LAKE, LOG, NOTE, clone
from .lake import LATEST_MARKER, Lake, utcnow

try:
    import fcntl
except ImportError:  # Windows, which cannot clone files either: every copy is then refused
    fcntl = None  # type: ignore[assignment]

log = logging.getLogger("openua.copy")

KEEP = 3
MIN_FREE_BYTES = 20 * 1024**3
WINDOW = dt.timedelta(hours=6)  # after the set time; a copy missed for longer waits for the next day
TRIES_A_DAY = 3
TRY_AGAIN = dt.timedelta(hours=1)
LATE_AFTER = dt.timedelta(hours=30)  # no good copy for this long: one was missed
CHECK_LIMIT_SECONDS = 2 * 3600
LOOK_EVERY_SECONDS = 60.0
SETTLE_SECONDS = 600.0  # a start has enough to do
STAMP = "%Y%m%d-%H%M%S"
OURS = re.compile(r"(daily|unchecked|damaged)-(\d{8}-\d{6})")
FILES = re.compile(r"lake\.duckdb(\.wal(\.checkpoint|\.recovery)?)?|copy\.json")
FOLDERS = {CHECK, LAKE + ".tmp"}  # DuckDB spills into the second
MARKER_MARGIN = dt.timedelta(hours=1)


class NoCopy(Exception):
    """Why no copy is made now."""


def copies(root: Path, kind: str = "daily") -> list[Path]:
    """The copies of one kind, oldest first."""
    if not root.is_dir():
        return []
    found = [p for p in root.iterdir() if (m := OURS.fullmatch(p.name)) and m[1] == kind and p.is_dir() and not p.is_symlink()]
    return sorted(found, key=lambda p: p.name)


def taken_at(copy: Path) -> dt.datetime:
    return dt.datetime.strptime(copy.name.partition("-")[2], STAMP)


def remove(root: Path, copy: Path) -> bool:
    """Deletes one copy made by this module, file by file. Anything unexpected in it: nothing is touched."""
    if copy.parent != root or not OURS.fullmatch(copy.name) or copy.is_symlink() or not copy.is_dir():
        raise ValueError(f"not a copy made here: {copy}")
    files: list[Path] = []
    folders = [copy]
    for folder in folders:  # grows while it is walked
        for entry in folder.iterdir():
            spilled = folder.name == LAKE + ".tmp"
            if entry.is_dir() and not entry.is_symlink() and entry.name in FOLDERS:
                folders.append(entry)
            elif entry.is_file() and not entry.is_symlink() and (FILES.fullmatch(entry.name) or spilled):
                files.append(entry)
            else:
                log.warning("copy of the lake: %s holds something unknown (%s) and is left alone", copy.name, entry.name)
                return False
    for file in files:
        file.unlink()
    for folder in reversed(folders):
        folder.rmdir()
    return True


@contextlib.contextmanager
def _lock(path: Path) -> Iterator[None]:
    """``path`` for this program alone, or NoCopy while another one has it."""
    if fcntl is None:
        raise NoCopy("this system cannot clone files")
    with path.open("ab") as handle:
        try:
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            raise NoCopy("another copy or a restore is running") from exc
        yield


def _in_use(lock_file: Path | None) -> bool:
    """Does another program hold a lock (``flock``) on this file, as a release script does while it works?"""
    if lock_file is None or fcntl is None:
        return False
    try:
        with lock_file.open("rb") as handle:
            fcntl.flock(handle, fcntl.LOCK_SH | fcntl.LOCK_NB)
    except BlockingIOError:
        return True
    except OSError:  # not there: nobody is at work
        return False
    return False


class DailyCopy:
    def __init__(self, lake: Lake, root: Path, at: dt.time, busy_lock: Path | None = None,
                 clock: Callable[[], dt.datetime] = dt.datetime.now) -> None:
        self.lake, self.root, self.at, self.busy_lock = lake, root, at, busy_lock
        self._clock = clock  # local time: "at night" is meant where the computer stands
        self._notes = root / "last.json"
        self._started = utcnow()

    # ------------------------------------------------------------------ when
    def notes(self) -> dict[str, Any]:
        """The last try: day, tries on that day, when, result. Kept on disk, so a restart does not start over."""
        try:
            found = json.loads(self._notes.read_text(encoding="utf-8"))
            return found if isinstance(found, dict) else {}
        except (OSError, ValueError):
            return {}

    def _note(self, **facts: Any) -> None:
        waiting = self._notes.with_suffix(".tmp")
        waiting.write_text(json.dumps({**self.notes(), **facts}), encoding="utf-8")
        waiting.replace(self._notes)

    def _prepare(self) -> None:
        """The folder, and since when copies are made: a first one that never comes must show too (``status``)."""
        self.root.mkdir(parents=True, exist_ok=True)
        self.root.chmod(0o700)
        if "since" not in self.notes():
            self._note(since=utcnow().isoformat())

    def due(self) -> bool:
        now = self._clock()
        start = dt.datetime.combine(now.date(), self.at)
        if not start <= now < start + WINDOW:
            return False
        last = self.notes()
        if last.get("day") != now.date().isoformat():
            return True
        if last.get("result") in {"good", "damaged"} or last.get("tries", 0) >= TRIES_A_DAY:
            return False
        return now - dt.datetime.fromisoformat(last["at"]) >= TRY_AGAIN

    async def run_forever(self) -> None:
        log.info("one copy of the lake a day, from %s, in %s", self.at.strftime("%H:%M"), self.root)
        await asyncio.sleep(SETTLE_SECONDS)
        while True:
            try:
                self._prepare()
                if self.due():
                    await self.make()
            except Exception:  # the engine goes on without a copy, and /api/health says that one is missing
                log.exception("copy of the lake: failed")
            await asyncio.sleep(LOOK_EVERY_SECONDS)

    # ------------------------------------------------------------------ one copy
    async def make(self) -> str:
        """One try. Returns its result: good, damaged, skipped or failed."""
        self._prepare()
        now = self._clock()
        today = now.date().isoformat()
        last = self.notes()
        tries = last.get("tries", 0) + 1 if last.get("day") == today else 1
        self._note(day=today, tries=tries, at=now.isoformat(), result="running")
        try:
            with _lock(self.root / ".lock"):
                result = await self._copy_and_check()
        except NoCopy as exc:
            log.warning("copy of the lake: skipped, %s", exc)
            result = "skipped"
        except Exception as exc:  # noqa: BLE001 - also a full disk or a lake that fails just now
            log.error("copy of the lake: failed: %s: %s", type(exc).__name__, exc)
            result = "failed"
        self._note(result=result)
        return result

    def _refuse(self) -> None:
        data = self.lake.db_path.parent
        if self.root.resolve().is_relative_to(data):
            raise NoCopy("OPENUA_COPY_DIR lies inside the data folder, where SQL can reach")
        if self.lake.fatal_error():
            raise NoCopy("the lake itself does not work")
        if _in_use(self.busy_lock):
            raise NoCopy("a release is running")
        free = shutil.disk_usage(self.root).free
        if free < MIN_FREE_BYTES:
            raise NoCopy(f"only {free / 1024**3:.0f} GB free, {MIN_FREE_BYTES / 1024**3:.0f} GB needed")

    async def _copy_and_check(self) -> str:
        for left in copies(self.root, "unchecked"):  # its check never ended
            log.info("copy of the lake: %s was never checked to the end and is removed", left.name)
            await in_background(remove, self.root, left)
        await in_background(self._refuse)
        copy = self.root / f"unchecked-{utcnow():{STAMP}}"
        try:
            await in_background(self._take, copy)
            started = time.monotonic()
            verdict = await self._check(copy)
        except Exception:
            if copy.is_dir():
                await in_background(remove, self.root, copy)
            raise
        return await in_background(self._settle, copy, verdict, time.monotonic() - started)

    def _take(self, copy: Path) -> None:
        copy.mkdir(mode=0o700)
        rows, held = self.lake.clone_to(copy / LAKE, copy / LOG)
        for name in (LAKE, LOG):
            if (copy / name).exists():
                (copy / name).chmod(0o600)
        (copy / NOTE).write_text(json.dumps({"taken_at": utcnow().isoformat(), "held_seconds": round(held, 3), "rows": rows}), encoding="utf-8")
        log.info("copy of the lake: taken, writes waited %.0f ms; now checking it", held * 1000)

    async def _check(self, copy: Path) -> dict[str, Any]:
        """The verdict of ``copy_check``. It gets none of the engine's keys, and ends when the engine ends."""
        process = await asyncio.create_subprocess_exec(
            sys.executable, "-I", str(Path(copy_check.__file__)), str(copy),
            stdin=asyncio.subprocess.DEVNULL, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
            env={"PATH": os.environ.get("PATH", ""), "HOME": str(copy)},
        )
        try:
            out, err = await asyncio.wait_for(process.communicate(), CHECK_LIMIT_SECONDS)
        finally:
            if process.returncode is None:
                process.kill()
                await process.wait()
        if process.returncode < 0 and -process.returncode in CRASHES:
            return {"ok": False, "problems": [f"DuckDB crashed while reading it (signal {-process.returncode})"]}
        if process.returncode:
            last = err.decode(errors="replace").strip().split("\n")[-1][:200]
            raise RuntimeError(f"the check did not get through (exit {process.returncode}): {last}")
        return json.loads(out.decode().strip().split("\n")[-1])

    def _settle(self, copy: Path, verdict: dict[str, Any], seconds: float) -> str:
        """Gives the copy its name, and only after a good one lets the oldest go."""
        self._remove_check(copy)
        if not verdict["ok"]:
            log.error("copy of the lake: DAMAGED, the good ones stay: %s", "; ".join(verdict["problems"]))
            if copies(self.root, "damaged"):
                remove(self.root, copy)
            else:
                copy.rename(self.root / copy.name.replace("unchecked", "damaged"))
            return "damaged"
        copy.rename(self.root / copy.name.replace("unchecked", "daily"))
        log.info("copy of the lake: good, %d tables and %d rows read in %.0f s", verdict["tables"], verdict["rows"], seconds)
        for old in copies(self.root)[:-KEEP]:
            if remove(self.root, old):
                log.info("copy of the lake: %s removed, %d newer ones are good", old.name, KEEP)
        return "good"

    @staticmethod
    def _remove_check(copy: Path) -> None:
        place = copy / CHECK
        for entry in [*(place / (LAKE + ".tmp")).glob("*"), *place.glob(LAKE + ".wal*"), place / LAKE]:
            entry.unlink(missing_ok=True)
        for folder in (place / (LAKE + ".tmp"), place):
            if folder.is_dir():
                folder.rmdir()

    # ------------------------------------------------------------------ for /api/health
    def status(self) -> dict[str, Any]:
        """Times and counts only: no folder, no reason (those are in the log)."""
        try:
            good, damaged = copies(self.root), copies(self.root, "damaged")
        except OSError as exc:  # pages and pushes carry this too: say that something is wrong, never fail them
            log.warning("copy of the lake: the folder cannot be read: %s", exc)
            return {"last_good": None, "last_try": None, "good": 0, "damaged": 0, "late": True}
        notes = self.notes()
        newest = taken_at(good[-1]) if good else None
        since = newest or (dt.datetime.fromisoformat(notes["since"]) if "since" in notes else self._started)
        return {
            "last_good": newest.isoformat() if newest else None,
            "last_try": notes.get("result"),
            "good": len(good),
            "damaged": len(damaged),
            "late": utcnow() - since > LATE_AFTER,
        }


CRASHES = {4, 5, 6, 8, 10, 11}  # SIGILL, SIGTRAP, SIGABRT, SIGFPE, SIGBUS, SIGSEGV


# ---------------------------------------------------------------------- the way back
def restore_copy(name: str, root: Path, lake: Path, snapshots: Path) -> Path:
    """Put a good copy in the place of the lake; the server must be stopped. Returns where the old lake went."""
    copy = root / name
    if copy not in copies(root):
        raise NoCopy(f"there is no good copy called {name}")
    with _lock(root / ".lock"):
        if lake.exists():
            _refuse_open(lake)
        suffixes = ("", ".wal", ".wal.checkpoint", ".wal.recovery")
        waiting = lake.with_name(lake.name + ".restoring")
        waiting.unlink(missing_ok=True)
        clone(copy / LAKE, waiting)  # the step that can fail, before anything is moved
        aside = root / f"replaced-{utcnow():{STAMP}}"
        aside.mkdir(mode=0o700)
        for suffix in suffixes:
            old = lake.with_name(lake.name + suffix)
            if old.exists():
                old.rename(aside / (LAKE + suffix))
        if (copy / LOG).exists():
            clone(copy / LOG, lake.with_name(lake.name + ".wal"))
        waiting.rename(lake)
        _forget_newer(snapshots, taken_at(copy))
    return aside


def _refuse_open(lake: Path) -> None:
    with lake.open("r+b") as handle:
        try:
            fcntl.lockf(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)  # the kind of lock DuckDB holds
        except OSError as exc:
            raise NoCopy("the lake is open in another program: stop the server first") from exc


def _forget_newer(snapshots: Path, moment: dt.datetime) -> None:
    """A snapshot marked LATEST counts as stored, and the same answer from the publisher is then not stored again.
    That is no longer true for what came after the copy, so those marks go; the snapshots stay."""
    limit = (moment - MARKER_MARGIN).replace(tzinfo=dt.UTC).timestamp()
    for marker in snapshots.glob(f"*/{LATEST_MARKER}"):
        if marker.stat().st_mtime > limit:
            marker.unlink()
