"""Ends the program when DuckDB has given up on the lake, so that launchd or systemd starts a fresh one.

After an internal error DuckDB refuses every statement until the file is opened again ("database has been
invalidated"). Nothing inside the program can repair that, yet pages, pulls and pushes each catch their own errors,
so it would run on for days without one new number. This watch asks the lake itself, on a thread of its own.

A lake that breaks again soon after every start must not be opened, and every publisher asked, once a minute for
ever. Each such end is noted next to the lake, and from the third within ``COUNT_WITHIN`` the program stays up
without working before it ends: /api/health answers 503, nothing is pulled or sent, and Ctrl-C or SIGTERM works.
"""

from __future__ import annotations

import json
import logging
import os
import signal
import threading
import time
from collections.abc import Callable
from pathlib import Path

from .lake import Lake

log = logging.getLogger("openua.lake")

LOOK_EVERY_SECONDS = 20.0
COUNT_WITHIN = 6 * 3600
# How long to wait before ending, by the number of earlier ends within COUNT_WITHIN; the last one from then on.
PAUSES = (0, 0, 300, 900, 3600)
# A clean end took up to 22 s on the production machine. Past this the process is ended without one.
CLEAN_END_SECONDS = 60.0
EXIT_CODE = 70  # EX_SOFTWARE


def ask_to_end() -> None:
    """What Ctrl-C or ``kill`` does: the server closes the lake and the translations on its way out."""
    os.kill(os.getpid(), signal.SIGTERM)


class LakeWatch:
    def __init__(self, lake: Lake, on_failure: Callable[[], None], look_every: float = LOOK_EVERY_SECONDS,
                 end: Callable[[], None] = ask_to_end, force: Callable[[int], None] = os._exit) -> None:
        self._lake = lake
        self._on_failure = on_failure
        self._look_every = look_every
        self._end, self._force = end, force
        self._notes = lake.db_path.with_name(lake.db_path.name + ".failures")
        self._stopped = threading.Event()
        self._thread = threading.Thread(target=self._run, daemon=True, name="openua-lake-watch")
        self.failure: str | None = None  # DuckDB's own words once the lake is unusable

    def start(self) -> None:
        self._thread.start()

    def stop(self) -> None:
        """The program is ending by itself. After a failure the forced end still stands behind it."""
        self._stopped.set()

    def _run(self) -> None:
        while not self._stopped.wait(self._look_every):
            self.failure = self._lake.fatal_error()
            if self.failure:
                self._give_up(self.failure)
                return

    def _give_up(self, failure: str) -> None:
        pause = PAUSES[min(self._note_end(), len(PAUSES) - 1)]
        log.critical("the lake cannot be used any more and the program must start again; ending %s: %s",
                     f"in {pause} s, because this keeps happening" if pause else "now", failure)
        self._on_failure()
        if self._stopped.wait(pause):
            return
        self._end()
        time.sleep(CLEAN_END_SECONDS)  # a daemon thread: a clean end takes it along
        log.critical("no clean end within %.0f s: ending at once", CLEAN_END_SECONDS)
        self._force(EXIT_CODE)

    def _note_end(self) -> int:
        """Write this failure down; returns how many came before it within COUNT_WITHIN."""
        now = time.time()
        earlier = [at for at in _read(self._notes) if 0 <= now - at < COUNT_WITHIN]
        try:
            self._notes.write_text(json.dumps([*earlier, now]), encoding="utf-8")
        except OSError as exc:  # a full disk may be the very reason
            log.warning("the failure could not be noted in %s: %s", self._notes, exc)
        return len(earlier)


def _read(notes: Path) -> list[float]:
    try:
        return [float(at) for at in json.loads(notes.read_text(encoding="utf-8"))]
    except (OSError, ValueError, TypeError):  # none yet, or cut off while it was written
        return []

