"""Keeps the lake's write-ahead log small, however busy the lake is.

DuckDB folds its log into the lake file by itself once it passes 16 MB, but only when a write ends at a moment
with no read open. With reads that always overlap that moment never comes: the log, the memory and every query
grow for hours. So when the log has outgrown DuckDB's own folding, new reads wait at a gate, the running ones
finish, and the log is folded.

The fold cancels nothing, and nobody waits without a limit (``FORCE CHECKPOINT`` has none). What makes the log
sure to be folded in the end is that no read lasts longer than ``longest_read`` (see ``Lake._reading``).
"""

from __future__ import annotations

import contextlib
import logging
import threading
import time
from collections.abc import Iterator
from pathlib import Path

import duckdb

log = logging.getLogger(__name__)

# DuckDB folds at 16 MB by itself: past this size it has been missing its chance.
FOLD_AT_BYTES = 64_000_000
# Past this size folding goes first: new reads then wait until even the longest running read has ended.
FOLD_MUST_BYTES = 256_000_000
HOLD_SECONDS = 2.0
# After a try that failed, reads are left alone for this many times as long as they were held.
REST_FACTOR = 10
# A read goes ahead after this long, whatever the gate says.
GATE_LIMIT_SECONDS = 60.0


class Folding:
    """The gate every read of the lake passes, and the fold that closes it for a moment."""

    def __init__(self, con: duckdb.DuckDBPyConnection, log_path: Path, longest_read: float) -> None:
        self._con = con
        self._log_path = log_path
        self.fold_at, self.fold_must = FOLD_AT_BYTES, FOLD_MUST_BYTES
        self.hold, self.hold_must = HOLD_SECONDS, longest_read + HOLD_SECONDS
        self._gate = threading.Condition()
        self._closed = False
        self.shut = False  # for good: the lake is being closed
        self._reads = 0
        self._mine = threading.local()
        self._rest_until = {False: 0.0, True: 0.0}

    def log_bytes(self) -> int:
        try:
            return self._log_path.stat().st_size
        except OSError:  # no log at the moment
            return 0

    @contextlib.contextmanager
    def reading(self) -> Iterator[None]:
        """Around every read. A read inside a read does not wait, so a thread can never wait for itself."""
        depth = getattr(self._mine, "depth", 0)
        if not depth:
            with self._gate:
                self._gate.wait_for(lambda: not self._closed or self.shut, GATE_LIMIT_SECONDS)
                if self.shut:
                    raise duckdb.ConnectionException("the lake is closed")
                self._reads += 1
        self._mine.depth = depth + 1
        try:
            yield
        finally:
            self._mine.depth = depth
            if not depth:
                with self._gate:
                    self._reads -= 1
                    self._gate.notify_all()

    def close(self) -> None:
        """No read starts from now on: each one raises at the gate."""
        with self._gate:
            self.shut = True
            self._gate.notify_all()

    def quiet_within(self, seconds: float) -> bool:
        """True once no read is running, waiting at most ``seconds``."""
        with self._gate:
            return self._gate.wait_for(lambda: not self._reads, seconds)

    @contextlib.contextmanager
    def _quiet(self, patience: float) -> Iterator[bool]:
        """New reads wait until this ends. True when the running ones finished within ``patience`` seconds."""
        if getattr(self._mine, "depth", 0):  # called from inside a read: it would wait for itself
            yield False
            return
        try:
            with self._gate:
                self._closed = True
                quiet = self._gate.wait_for(lambda: not self._reads, patience)
            yield quiet
        finally:  # also after a Ctrl-C while waiting: a gate left closed would hold up every read
            with self._gate:
                self._closed = False
                self._gate.notify_all()

    def after_write(self) -> None:
        """Fold the log when it is too large. Call it with the write lock held and no transaction open."""
        size = self.log_bytes()
        if size < self.fold_at:
            return
        must = size >= self.fold_must
        started = time.monotonic()
        if started < self._rest_until[must]:
            return
        patience = self.hold_must if must else self.hold
        why = "reads were still running"
        with self._quiet(patience) as quiet:
            waited = time.monotonic() - started
            if quiet:
                try:
                    self._con.execute("CHECKPOINT")
                    why = ""
                except duckdb.Error as exc:
                    why = str(exc).strip().split("\n")[0]
        took = time.monotonic() - started
        if why:
            rest = REST_FACTOR * patience
            self._rest_until[must] = time.monotonic() + rest
            log.warning("the lake's log is %d MB and was not folded in %.1fs: %s; next try in %.0fs", size // 10**6, took, why, rest)
        else:
            log.info("the lake's log was folded: %d MB in %.1fs, %.1fs of it waiting for reads", size // 10**6, took, waited)
