"""Keeps every source fresh: fetches whatever is due, with backoff on failures."""

from __future__ import annotations

import asyncio
import datetime as dt
import logging
from dataclasses import replace
from typing import Any

from .background import in_background
from .catalog import Catalog, Source, source_host
from .checks import DAY, HOST_MIN_CHECK, ChangeCheck, Memo, NotModified, check_interval, next_check, share
from .config import Settings
from .guard import SETTLES_AFTER, PreviousPull, hold_reason, page_columns, settled
from .http import Http
from .lake import IngestResult, Lake, QueryTimeout, utcnow
from .recipes import fetch_source
from .recipes.base import FetchResult
from .recipes.ckan import DEFAULT_BASE
from .redact import redact
from .views import ViewError

log = logging.getLogger("openua.scheduler")

HELD_RECHECK = dt.timedelta(hours=6)  # look again soon: a held pull is either a hiccup or a real change
# A read of our own lake that ran out of time is tried again this often: the publisher's answer is already here.
LAKE_TRIES = 3
LAKE_PAUSE_SECONDS = 5.0

TICK_SECONDS = 20
MIN_RETRY_SECONDS = 300
MAX_BACKOFF_SECONDS = 3 * 86_400
# A source answered "400" this many times in a row: from then on it backs off past its own interval, up to a day.
REJECTED_IN_A_ROW = 2
REJECTED_MAX_SECONDS = DAY
# Sources per upstream host fetched at once. Taken BEFORE a global slot, so a long queue on one
# host (data.gov.ua is paced at 3 s per request) never holds global slots other hosts could use.
PER_HOST_SOURCES = 2


def primary_host(source: Source) -> str:
    return source_host(source)


def retry_delay(refresh_seconds: int, failures: int, longest: int | None = None) -> int:
    """Seconds until the next attempt after ``failures`` consecutive failures.

    Starts at MIN_RETRY_SECONDS and doubles, but never waits longer than ``longest``: by default the source's own
    refresh interval (a daily source is retried within the day, not after two days), and MAX_BACKOFF_SECONDS at most.
    """
    backoff = MIN_RETRY_SECONDS * (2 ** min(max(failures - 1, 0), 16))
    longest = longest if longest is not None else max(refresh_seconds, MIN_RETRY_SECONDS)
    return int(min(backoff, longest, MAX_BACKOFF_SECONDS))


def _parse_ts(value: Any) -> dt.datetime | None:
    if not value:
        return None
    if isinstance(value, dt.datetime):
        return value
    try:
        return dt.datetime.fromisoformat(str(value))
    except ValueError:
        return None


class Scheduler:
    def __init__(self, catalog: Catalog, lake: Lake, http: Http, settings: Settings) -> None:
        self.catalog = catalog
        self.lake = lake
        self.http = http
        self.settings = settings
        self._semaphore = asyncio.Semaphore(settings.fetch_concurrency)
        self._host_semaphores: dict[str, asyncio.Semaphore] = {}
        self._running: set[str] = set()
        self._tasks: set[asyncio.Task[Any]] = set()
        self._stop = asyncio.Event()
        self._loop_task: asyncio.Task[Any] | None = None
        self.started_at: dt.datetime | None = None
        self._page_columns: dict[str, set[str]] = {}
        self._page_columns_stamp: float | None = None
        self.memos: dict[str, Memo] = {sid: Memo.load(text) for sid, text in lake.all_checks().items()}
        for source in catalog:
            if source.recipe.kind == "ckan" and catalog.fetchability(source)[0]:
                conf = source.recipe.ckan
                http.datasets.watch(conf.get("base_url") or DEFAULT_BASE, [str(conf.get("package_id") or "")])

    # ------------------------------------------------------------------ how often
    def interval(self, source: Source) -> int:
        """Seconds until the next check of a source that answered (see openua/checks.py)."""
        settings = self.settings
        every = check_interval(source.refresh_seconds, settings.check_seconds, self.memos.get(source.id),
                               primary_host(source), settings.check_daily_mb * 1_000_000)
        return max(every, source.min_check_seconds)

    @staticmethod
    def shortest_wait(source: Source) -> int:
        """Seconds a retry waits at least: what the host allows, or the source's own ``min_check_seconds``."""
        return max(HOST_MIN_CHECK.get(primary_host(source), 0), source.min_check_seconds)

    def next_check(self, source: Source, started: dt.datetime) -> dt.datetime:
        on_page = source.typed_table.lower() in self.page_columns()
        return next_check(started, self.interval(source), self.settings.check_seconds, source.id, on_page,
                          source.min_check_seconds)

    def _usable_memo(self, source: Source) -> Memo | None:
        """The last pull's memo, unless the recipe changed since or the data is due to be read in full anyway."""
        memo = self.memos.get(source.id)
        stored = _parse_ts(memo.stored_at) if memo else None
        if memo is None or stored is None or memo.recipe_hash != source.recipe_hash:
            return None
        # Not all on the same day or in the same round: each source has its own moment for a full read.
        full_read_every = max(source.refresh_seconds, DAY) * (0.7 + 0.3 * share(source.id))
        return memo if utcnow() - stored < dt.timedelta(seconds=full_read_every) else None

    async def _lake(self, work: Any, *args: Any, **kwargs: Any) -> Any:
        """One step in the lake. A slow lake is our problem, not the publisher's: the step is tried again, and
        only if it never gets through does the pull end (see ``_lake_busy``)."""
        for attempt in range(1, LAKE_TRIES + 1):
            try:
                return await in_background(work, *args, **kwargs)
            except QueryTimeout:
                if attempt == LAKE_TRIES:
                    raise
                log.info("the lake was slow (%s), trying again in %.0fs", getattr(work, "__name__", work), LAKE_PAUSE_SECONDS)
                await asyncio.sleep(LAKE_PAUSE_SECONDS)
        raise AssertionError("unreachable")

    async def _remember(self, source: Source, memo: Memo) -> None:
        if self.memos.get(source.id) != memo:
            self.memos[source.id] = memo
            await in_background(self.lake.save_check, source.id, memo.dump())

    # ------------------------------------------------------------------ one source
    # ------------------------------------------------------------------ shrink guard
    def page_columns(self) -> dict[str, set[str]]:
        """Columns each typed table's pages use, re-read when a views file changes."""
        folder = self.settings.views_dir
        files = list(folder.glob("*.json")) if folder.is_dir() else []
        stamp = max((p.stat().st_mtime for p in files), default=0.0) + len(files)
        if stamp != self._page_columns_stamp:
            try:
                self._page_columns = page_columns(folder)
            except ViewError as exc:
                log.warning("shrink guard cannot read views, page columns unchecked: %s", exc)
                self._page_columns = {}
            self._page_columns_stamp = stamp
        return self._page_columns

    def hold_reason(self, source: Source, records: list[dict[str, Any]]) -> str | None:
        state = self.lake.source_state(source.id) or {}
        needed = self.page_columns().get(source.typed_table.lower(), set())
        if source.volatile:  # rows without their key are an error answer read as a record, not fewer vehicles
            needed = needed | {k.lower() for k in source.recipe.key}
        filled = self.lake.filled_columns(source.typed_table, needed) if needed else set()
        previous = PreviousPull(count=int(state.get("last_count") or 0), page_columns=filled)
        reason = hold_reason(records, previous, source.volatile)
        only_smaller = reason and not hold_reason(records, PreviousPull(page_columns=filled))
        if only_smaller and settled(len(records), self.lake.recent_fetches(SETTLES_AFTER - 1, source.id)):
            log.info("%s: %s checks in a row returned about %s rows, storing them", source.id, SETTLES_AFTER, len(records))
            return None
        return reason

    async def _hold(self, source: Source, started: dt.datetime, raw_bytes: int, count: int, reason: str) -> dict[str, Any]:
        """Keep the previous table; log the pull as held. last_success_at and last_count stay as they were."""
        finished = utcnow()
        await in_background(self.lake.log_fetch, source.id, started, finished, "held", count, 0, raw_bytes, reason)
        await in_background(
            self.lake.update_state,
            source.id,
            last_fetch_at=finished,
            last_status="held",
            last_error=reason,
            next_due_at=finished + min(dt.timedelta(seconds=source.refresh_seconds), HELD_RECHECK),
            recipe_hash=source.recipe_hash,
        )
        log.warning("%s: held, %s (store anyway with: openua fetch --accept %s)", source.id, reason, source.id)
        return {"source_id": source.id, "status": "held", "records": count, "reason": reason}

    async def fetch_source(self, source: Source, force: bool = False, accept: bool = False, check: bool = False) -> dict[str, Any]:
        """Pull one source. ``check``: stop as soon as the publisher shows that nothing changed since the last pull."""
        fetchable, reason = self.catalog.fetchability(source)
        if self.catalog.policy.is_off(source.id):  # not even on a forced refresh
            log.info("%s: not pulled — %s", source.id, reason)
            return {"source_id": source.id, "status": "off", "reason": reason}
        if not fetchable and not force:
            await in_background(self.lake.update_state, source.id, last_status="skipped", last_error=reason)
            return {"source_id": source.id, "status": "skipped", "reason": reason}
        if source.id in self._running:
            return {"source_id": source.id, "status": "already-running"}
        self._running.add(source.id)
        try:
            return await self._pull(source, accept, check)
        except QueryTimeout as exc:  # also one raised while a failure or a no-change was being recorded
            return await self._lake_busy(source, exc)
        finally:
            self._running.discard(source.id)

    async def _pull(self, source: Source, accept: bool, check: bool) -> dict[str, Any]:
        """Ask the publisher, then store what it said (see ``fetch_source``)."""
        started = utcnow()
        if (old := self.memos.get(source.id)) and old.recipe_hash != source.recipe_hash:  # an undo's older code must
            await self._remember(source, replace(old, recipe_hash=source.recipe_hash, stored_at=""))  # not reuse it
        watch = ChangeCheck(self.http, self._usable_memo(source) if check else None)
        try:
            host = primary_host(source)
            host_slot = self._host_semaphores.setdefault(host, asyncio.Semaphore(PER_HOST_SOURCES))
            async with host_slot, self._semaphore:
                started = utcnow()  # waiting for a slot is not part of the pull
                result = await fetch_source(source, watch, self.settings)
            if not accept:
                reason = await self._lake(self.hold_reason, source, result.records)
                if reason:
                    return await self._hold(source, started, result.raw_bytes, len(result.records), reason)
            ingest = await self._lake(self.lake.ingest, source, result.records)
            if not result.records and source.volatile:
                await self._lake(self.lake.empty_typed_table, source.typed_table)
            before = self.memos.get(source.id)
            await self._remember(source, watch.after_pull(source.recipe_hash, utcnow().isoformat(timespec="seconds"), before))
            return await self._record_success(source, started, result, ingest)
        except NotModified:
            await self._remember(source, watch.after_no_change(self.memos[source.id], utcnow().isoformat(timespec="seconds")))
            return await self._record_no_change(source, started, watch.sent_bytes)
        except QueryTimeout:
            raise
        except Exception as exc:  # noqa: BLE001 — one failing source (any error) must never stop the scheduler
            if watch.refused:
                before = self.memos.get(source.id)
                await self._remember(source, watch.after_refusal(before, source.refresh_seconds, self.interval(source)))
            return await self._record_failure(source, started, exc, rejected=watch.rejected)

    async def _record_success(self, source: Source, started: dt.datetime, result: FetchResult, ingest: IngestResult) -> dict[str, Any]:
        """Log the pull, move the source's state forward, and say what happened."""
        finished = utcnow()
        status = "ok" if result.records else "empty"
        total = await self._lake(self.lake.count, source.id)
        state = await self._lake(self.lake.source_state, source.id) or {}
        if not (ingest.unchanged and state.get("last_status") == status):  # the log keeps pulls that brought news
            await in_background(
                self.lake.log_fetch,
                source.id, started, finished, status, len(result.records), ingest.new, result.raw_bytes, ingest.typed_error,
            )
        await in_background(
            self.lake.update_state,
            source.id,
            last_fetch_at=finished,
            last_success_at=finished,
            last_status=status,
            last_error=ingest.typed_error,
            last_count=len(result.records),
            total_records=total,
            consecutive_failures=0,
            next_due_at=self.next_check(source, started),
            recipe_hash=source.recipe_hash,
            typed_table=ingest.typed_table if result.records else None,
            last_snapshot=str(ingest.snapshot) if ingest.snapshot else None,
        )
        log.info(
            "%s: %s — %d records (%d new%s) in %.1fs", source.id, status, len(result.records), ingest.new,
            ", unchanged" if ingest.unchanged else "", (finished - started).total_seconds(),
        )
        return {
            "source_id": source.id,
            "status": status,
            "records": len(result.records),
            "new": ingest.new,
            "updated": ingest.updated,
            "seconds": round((finished - started).total_seconds(), 2),
            "meta": result.meta,
            "typed_table": ingest.typed_table,
            "typed_error": ingest.typed_error,
            "unchanged": ingest.unchanged,
        }

    async def _record_no_change(self, source: Source, started: dt.datetime, sent_bytes: int) -> dict[str, Any]:
        """The publisher has nothing new: the stored data is good as of now."""
        finished = utcnow()
        state = await self._lake(self.lake.source_state, source.id) or {}
        count = int(state.get("last_count") or 0)
        status = "ok" if count else "empty"
        recovered = state.get("last_status") != status
        if recovered:
            await in_background(self.lake.log_fetch, source.id, started, finished, status, count, 0, sent_bytes)
        await in_background(
            self.lake.update_state,
            source.id,
            last_fetch_at=finished,
            last_success_at=finished,
            last_status=status,
            last_error=None if recovered else state.get("last_error"),
            consecutive_failures=0,
            next_due_at=self.next_check(source, started),
            recipe_hash=source.recipe_hash,  # the memo that said "no change" was made with this recipe
        )
        log.debug("%s: no change (%d bytes)", source.id, sent_bytes)
        return {"source_id": source.id, "status": status, "records": count, "new": 0, "unchanged": True}

    async def _record_failure(self, source: Source, started: dt.datetime, exc: Exception, rejected: bool = False) -> dict[str, Any]:
        """Log the error and schedule the retry: backing off the more it fails in a row, never sooner than the
        host and the source allow (``shortest_wait``), and past the source's own interval once it keeps
        answering "400"."""
        finished = utcnow()
        message = redact(f"{type(exc).__name__}: {exc}")[:1000]
        state = await self._lake(self.lake.source_state, source.id) or {}
        failures = int(state.get("consecutive_failures") or 0) + 1
        memo = self.memos.get(source.id)
        longest = REJECTED_MAX_SECONDS if rejected and failures >= REJECTED_IN_A_ROW else None
        delay = max(retry_delay(source.refresh_seconds, failures, longest), memo.pause if memo else 0,
                    self.shortest_wait(source))
        await in_background(self.lake.log_fetch, source.id, started, finished, "error", error=message)
        await in_background(
            self.lake.update_state,
            source.id,
            last_fetch_at=finished,
            last_status="error",
            last_error=message,
            consecutive_failures=failures,
            next_due_at=finished + dt.timedelta(seconds=delay),
            recipe_hash=source.recipe_hash,  # a repaired recipe that fails waits its turn like any other
        )
        log.warning("%s: failed (%d in a row, retry in %ds): %s", source.id, failures, delay, message)
        return {"source_id": source.id, "status": "error", "error": message, "retry_in_seconds": delay}

    async def _lake_busy(self, source: Source, exc: QueryTimeout) -> dict[str, Any]:
        """The lake stayed too slow to store a pull. Nothing is held against the publisher: no failure is counted
        and nothing is logged as theirs; the source is simply asked again a little later, never sooner than its host
        and its catalog entry allow, and a repaired recipe waits for that retry like any other."""
        memo = self.memos.get(source.id)
        delay = max(MIN_RETRY_SECONDS, memo.pause if memo else 0, self.shortest_wait(source))
        retry = utcnow() + dt.timedelta(seconds=delay)
        await in_background(self.lake.update_state, source.id, next_due_at=retry, last_fetch_at=utcnow(),  # no time limit
                            recipe_hash=source.recipe_hash)
        log.warning("%s: not stored, the lake was too slow %d times in a row (%s); asked again in %ds",
                    source.id, LAKE_TRIES, exc, delay)
        return {"source_id": source.id, "status": "lake-busy", "error": str(exc), "retry_in_seconds": delay}

    async def fetch_by_id(self, source_id: str, force: bool = False, accept: bool = False) -> dict[str, Any]:
        return await self.fetch_source(self.catalog.require(source_id), force=force, accept=accept)

    # ------------------------------------------------------------------ scheduling
    def due_sources(self, now: dt.datetime | None = None) -> list[Source]:
        now = now or utcnow()
        states = self.lake.all_states()
        due: list[Source] = []
        for source in self.catalog:
            fetchable, _ = self.catalog.fetchability(source)
            if not fetchable or source.id in self._running:
                continue
            state = states.get(source.id)
            next_due = _parse_ts(state.get("next_due_at")) if state else None
            pulled_with = state.get("recipe_hash") if state else None
            repaired = pulled_with is not None and pulled_with != source.recipe_hash
            if next_due is not None and self.settings.check_seconds and state.get("last_status") in {"ok", "empty"}:
                checked = _parse_ts(state.get("last_fetch_at"))  # planned before the interval was shortened
                if checked is not None:
                    next_due = min(next_due, self.next_check(source, checked))
            if next_due is None or next_due <= now or repaired:
                due.append(source)
        return sorted(due, key=lambda s: s.refresh_seconds)  # the liveliest first in every queue

    async def run_all(self, force: bool = False, only: list[str] | None = None, accept: bool = False) -> list[dict[str, Any]]:
        sources = [s for s in self.catalog if not only or s.id in only]
        results = await asyncio.gather(*(self.fetch_source(s, force=force, accept=accept) for s in sources))
        return list(results)

    async def _tick(self) -> None:
        for source in await in_background(self.due_sources):
            task = asyncio.create_task(self.fetch_source(source, check=True), name=f"fetch:{source.id}")
            self._tasks.add(task)
            task.add_done_callback(self._tasks.discard)

    async def run_forever(self) -> None:
        self.started_at = utcnow()
        log.info("scheduler started: %d sources, concurrency %d", len(self.catalog), self.settings.fetch_concurrency)
        while not self._stop.is_set():
            try:
                await self._tick()
            except Exception:  # keep the loop alive no matter what
                log.exception("scheduler tick failed")
            try:
                await asyncio.wait_for(self._stop.wait(), timeout=TICK_SECONDS)
            except TimeoutError:
                continue
        # Shutting down: cancel in-flight pulls instead of waiting for long downloads to finish.
        # Their state is untouched, so they are simply due again on the next start.
        for task in list(self._tasks):
            task.cancel()
        if self._tasks:
            await asyncio.gather(*self._tasks, return_exceptions=True)

    def start(self) -> None:
        if self._loop_task is None:
            self._loop_task = asyncio.create_task(self.run_forever(), name="openua-scheduler")

    def halt(self) -> None:
        """Start no more pulls and cancel the running ones."""
        self._stop.set()

    async def stop(self) -> None:
        self.halt()
        if self._loop_task is not None:
            await self._loop_task
            self._loop_task = None

    def status(self) -> dict[str, Any]:
        states = self.lake.all_states()
        upcoming = []
        for source in self.catalog:
            state = states.get(source.id) or {}
            if state.get("next_due_at"):
                upcoming.append({"source_id": source.id, "next_due_at": state["next_due_at"]})
        upcoming.sort(key=lambda x: x["next_due_at"])
        return {
            "enabled": self.settings.scheduler_enabled,
            "running": sorted(self._running),
            "started_at": self.started_at.isoformat() if self.started_at else None,
            "upcoming": upcoming[:15],
            "concurrency": self.settings.fetch_concurrency,
        }
