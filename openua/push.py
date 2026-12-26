"""Keep the online copy fresh: send the pages and sources that changed to the Cloudflare Worker.

Every push renders the same rows as cloudflare/export.py (openua.online), hashes them and POSTs only
the changed ones to ``<OPENUA_PUSH_URL>/ingest/live``. The Worker stores one D1 row per page or source,
so one changed source costs one row written; the D1 free tier (100k rows a day) is shared by the whole
Cloudflare account, hence a daily budget here.

- Pages (stats, topics, views, indexes) go first and always, when a figure on them changes. When each source was
  last checked goes separately, in one row (/api/checks).
- Sources go when they were fetched since the last push and their data changed. A new "last checked"
  time alone refreshes a source row at most every NOISE_SECONDS.
- After a restart the Worker's hashes (GET /ingest/live) tell what it already has.
- A failed push is logged and retried next time; it never raises into the engine.
"""

from __future__ import annotations

import asyncio
import datetime as dt
import hashlib
import json
import logging
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any, Protocol

import httpx

from .background import in_background
from .online import Reader, Row, dump, render_site, source_row

log = logging.getLogger("openua.push")

PUSH_PATH = "/ingest/live"
MAX_REQUEST_BYTES = 880_000  # the Worker refuses bodies over 900 KB; the rest is room for the envelope
MAX_ROWS_PER_REQUEST = 50
NOISE_SECONDS = 6 * 3600
INGEST_MARGIN = dt.timedelta(minutes=10)  # a pull is stamped before it is stored; big ones take a while
DEFAULT_INTERVAL_SECONDS = 600
MIN_PAUSE_SECONDS = 20
ROUND_LEAD_SECONDS = 120  # a push takes about a minute, so the page finds the new round when its countdown ends
FOLLOW_UP_SECONDS = 150  # after a push that still had untranslated page texts: send their English soon
DEFAULT_DAILY_ROWS = 25_000
FIRST_PUSH_DELAY_SECONDS = 30
RETRIES = 4
BACKOFF_SECONDS = 2.0
REQUEST_TIMEOUT_SECONDS = 60.0


class PushError(RuntimeError):
    """The Worker did not take the rows (after retries, or refused them outright)."""


class PushRefused(PushError):
    """The Worker refused what was in this request (HTTP 400/413): sending the rows one by one helps."""


def row_hash(row: Row) -> str:
    """'<stable>.<full>': the second part changes with anything, the first only with real data."""
    full = hashlib.sha256(dump(row.texts()).encode()).hexdigest()[:16]
    stable = hashlib.sha256(row.stable.encode()).hexdigest()[:16] if row.stable else full
    return f"{stable}.{full}"


def wire(row: Row) -> dict[str, Any]:
    return {"key": row.key, "hash": row_hash(row), **row.texts()}


def wire_size(row: Row) -> int:
    return len(json.dumps(wire(row), ensure_ascii=False).encode()) + 1  # + the comma between rows


def batches(rows: list[Row], max_bytes: int = MAX_REQUEST_BYTES, max_rows: int = MAX_ROWS_PER_REQUEST) -> list[list[Row]]:
    """Consecutive groups under both caps; callers drop rows that alone exceed max_bytes first."""
    out: list[list[Row]] = []
    current: list[Row] = []
    size = 0
    for row in rows:
        n = wire_size(row)
        if current and (size + n > max_bytes or len(current) >= max_rows):
            out.append(current)
            current, size = [], 0
        current.append(row)
        size += n
    if current:
        out.append(current)
    return out


class Transport(Protocol):
    def hashes(self) -> dict[str, str]: ...
    def send(self, at: str, rows: list[dict[str, Any]]) -> dict[str, Any]: ...


class HttpTransport:
    """POST/GET /ingest/live with the push key; retries network errors, 429 and 5xx with backoff."""

    def __init__(self, url: str, key: str, stop: threading.Event | None = None,
                 client: httpx.Client | None = None, backoff: float = BACKOFF_SECONDS) -> None:
        self.endpoint = url.rstrip("/") + PUSH_PATH
        self._headers = {"Authorization": f"Bearer {key}"}
        self.stop = stop or threading.Event()
        self.client = client or httpx.Client(timeout=REQUEST_TIMEOUT_SECONDS)
        self.backoff = backoff

    def _request(self, method: str, content: bytes | None = None) -> Any:
        headers = {**self._headers, **({"Content-Type": "application/json"} if content is not None else {})}
        problem = ""
        for attempt in range(RETRIES):
            if attempt and self.stop.wait(self.backoff * 2 ** (attempt - 1)):
                break
            try:
                response = self.client.request(method, self.endpoint, headers=headers, content=content)
            except httpx.HTTPError as exc:
                problem = type(exc).__name__
                continue
            if response.status_code == 429 or response.status_code >= 500:
                problem = f"HTTP {response.status_code}"
                continue
            if response.status_code in (400, 413):  # a row it does not accept: retrying will not help
                raise PushRefused(f"HTTP {response.status_code} {response.text[:200]}")
            if response.status_code >= 400:  # wrong key or no endpoint: the whole push is off
                raise PushError(f"the Worker refused the push: HTTP {response.status_code} {response.text[:200]}")
            return response.json()
        raise PushError(f"the Worker did not answer ({problem or 'stopped'}) after {RETRIES} tries")

    def hashes(self) -> dict[str, str]:
        data = self._request("GET")
        return {str(k): str(v) for k, v in data.items()} if isinstance(data, dict) else {}

    def send(self, at: str, rows: list[dict[str, Any]]) -> dict[str, Any]:
        body = json.dumps({"at": at, "rows": rows}, ensure_ascii=False).encode()
        return self._request("POST", content=body)


@dataclass
class Budget:
    """Rows written per UTC day (D1's quota resets at 00:00 UTC). Kept in memory: a restart forgets."""

    daily: int
    day: str = ""
    used: int = 0

    def left(self, today: str) -> int:
        if today != self.day:
            self.day, self.used = today, 0
        return max(self.daily - self.used, 0)


@dataclass
class Report:
    sent: int = 0
    pages: int = 0
    sources: int = 0
    noise: int = 0
    over_budget: int = 0
    too_big: list[str] = field(default_factory=list)
    refused: list[str] = field(default_factory=list)
    failed: list[str] = field(default_factory=list)
    bytes: int = 0
    error: str = ""

    def line(self, seconds: float, budget: Budget) -> str:
        parts = [f"push: {self.sent} rows sent ({self.pages} pages, {self.sources} sources)", f"{self.bytes / 1000:.0f} KB",
                 f"{seconds:.1f}s", f"{budget.used}/{budget.daily} rows today"]
        if self.noise:
            parts.append(f"{self.noise} only re-checked")
        if self.over_budget:
            parts.append(f"{self.over_budget} sources held back by the daily budget")
        if self.too_big:
            parts.append(f"too big for one row: {', '.join(self.too_big[:5])}")
        if self.refused:
            parts.append(f"refused by the Worker: {', '.join(self.refused[:5])}")
        if self.failed:
            parts.append(f"{len(self.failed)} sources failed to render (retried next push)")
        if self.error:
            parts.append(f"FAILED: {self.error}")
        return "; ".join(parts)


@dataclass
class _Sent:
    hash: str
    at: float  # wall-clock seconds when the Worker got it


class Pusher:
    def __init__(self, reader: Reader, transport: Transport, daily_rows: int = DEFAULT_DAILY_ROWS,
                 clock: Callable[[], float] = time.time, stop: threading.Event | None = None,
                 max_request_bytes: int = MAX_REQUEST_BYTES, unfinished: Callable[[], bool] | None = None) -> None:
        self.reader = reader
        self.unfinished = unfinished or (lambda: False)  # True: pages just sent still wait for translations
        self.transport = transport
        self.budget = Budget(daily_rows)
        self.clock = clock
        self.stop = stop or threading.Event()
        self.max_request_bytes = max_request_bytes
        self.known: dict[str, _Sent] | None = None
        self.last_push: dt.datetime | None = None  # start of the last complete push (UTC, naive like the lake)
        self.waiting: dict[str, float] = {}  # source id -> when its re-check-only change may go out

    # ------------------------------------------------------------------ what to send
    def _due_sources(self, sources: list[dict[str, Any]], now: float) -> list[str]:
        """Sources worth rendering: changed since the last push, new to the Worker, or a held-back re-check."""
        assert self.known is not None
        due = []
        for source in sources:
            sid = source["id"]
            state = source.get("state") or {}
            fetched = _parse(state.get("last_fetch_at"))
            changed = _parse(state.get("last_change_at"))
            if (self.last_push is None or f"source:{sid}" not in self.known
                    or self.waiting.get(sid, float("inf")) <= now
                    or (fetched is not None and fetched >= self.last_push
                        and (changed is None or changed >= self.last_push - INGEST_MARGIN
                             or now - self.known[f"source:{sid}"].at >= NOISE_SECONDS))):
                due.append(sid)
        return due

    def _wanted(self, row: Row, now: float) -> str:
        """'send', 'same' or 'noise' (only a re-check, sent at most every NOISE_SECONDS)."""
        assert self.known is not None
        prev = self.known.get(row.key)
        current = row_hash(row)
        if prev is None:
            return "send"
        if prev.hash == current:
            return "same"
        if not row.stable or prev.hash.split(".")[0] != current.split(".")[0]:
            return "send"
        return "send" if now - prev.at >= NOISE_SECONDS else "noise"

    def _render_sources(self, ids: list[str], report: Report) -> list[Row]:
        rows = []
        for sid in ids:
            if self.stop.is_set():
                break
            try:
                rows.append(source_row(self.reader, sid))
            except Exception as exc:  # noqa: BLE001 — one broken source must not stop the others
                report.failed.append(sid)
                self.waiting[sid] = self.clock()  # due again on the next push, fetched or not
                log.debug("push: %s did not render: %s", sid, exc)
        return rows

    def _select(self, pages: list[Row], sources: list[Row], now: float, report: Report) -> list[Row]:
        """Changed rows, pages first. Pages always go (they count against the budget all the same);
        sources only while today's budget lasts."""
        assert self.known is not None
        today = dt.datetime.fromtimestamp(now, dt.UTC).date().isoformat()
        left = self.budget.left(today)
        chosen: list[Row] = []
        for row in pages + sources:
            is_source = row.key.startswith("source:")
            sid = row.key.partition(":")[2]
            verdict = self._wanted(row, now)
            if verdict == "noise":
                report.noise += 1
                if is_source:
                    self.waiting[sid] = self.known[row.key].at + NOISE_SECONDS
                continue
            if is_source:
                self.waiting.pop(sid, None)
            if verdict == "same":
                continue
            if wire_size(row) > self.max_request_bytes - 1_000:
                report.too_big.append(row.key)  # the static file keeps serving it
                continue
            if is_source and left <= 0:
                report.over_budget += 1
                self.waiting[sid] = _next_utc_day(now)  # goes out when the budget resets, fetched or not
                continue
            left -= 1
            chosen.append(row)
        return chosen

    # ------------------------------------------------------------------ one push
    def push_once(self) -> Report:
        started = time.monotonic()
        report = Report()
        at = dt.datetime.fromtimestamp(self.clock(), dt.UTC).replace(tzinfo=None)
        try:
            if self.known is None:
                self.known = {k: _Sent(h, self.clock()) for k, h in self.transport.hashes().items()}
            site = render_site(self.reader)
            sources = self._render_sources(self._due_sources(site.sources, self.clock()), report)
            now = self.clock()
            chosen = self._select(site.rows, sources, now, report)
            self._send(chosen, at, now, report)
            self.last_push = at
        except Exception as exc:  # noqa: BLE001 — a failed push is reported, never raised into the engine
            report.error = str(exc) or type(exc).__name__
        log.info(report.line(time.monotonic() - started, self.budget))
        return report

    def _send(self, rows: list[Row], at: dt.datetime, now: float, report: Report) -> None:
        assert self.known is not None
        stamp = at.isoformat(timespec="seconds") + "Z"
        groups = batches(rows, self.max_request_bytes) or [[]]  # an empty push is still a heartbeat
        for group in groups:
            try:
                self._post(stamp, group, now, report)
            except PushRefused:
                if not group:
                    raise
                # One row the Worker will not take must not hold back the others: try them one by one.
                for row in group:
                    try:
                        self._post(stamp, [row], now, report)
                    except PushRefused as exc:
                        self._refused(row, now, report, exc)

    def _post(self, stamp: str, group: list[Row], now: float, report: Report) -> None:
        assert self.known is not None
        payload = [wire(r) for r in group]
        self.transport.send(stamp, payload)
        for row, item in zip(group, payload):
            self.known[row.key] = _Sent(item["hash"], now)
            report.sent += 1
            report.bytes += wire_size(row)
            if row.key.startswith("source:"):
                report.sources += 1
            else:
                report.pages += 1
        self.budget.used += len(group)

    def _refused(self, row: Row, now: float, report: Report, exc: Exception) -> None:
        """Remember the refused version so it is not resent every push; a change tries again."""
        assert self.known is not None
        self.known[row.key] = _Sent(row_hash(row), now)
        report.refused.append(row.key)
        log.warning("push: the Worker refused %s (%s); its static file stays", row.key, exc)

    # ------------------------------------------------------------------ the loop inside the API
    async def run_forever(self, interval: float, first_delay: float = FIRST_PUSH_DELAY_SECONDS, round_seconds: int = 0) -> None:
        log.info("push: every %ds to the online copy", int(interval))
        delay, extra = first_delay, False
        while not self.stop.is_set():
            if await _sleep(self.stop, delay):
                break
            await in_background(self.push_once)  # rendering reads the lake: never on the event loop
            extra = not extra and self.unfinished()  # at most one early push between two regular ones
            regular = until_next_push(self.clock(), interval, round_seconds)
            delay = min(regular, FOLLOW_UP_SECONDS) if extra else regular


def until_next_push(now: float, interval: float, round_seconds: int) -> float:
    """Seconds to the next push. With a common round (openua/checks.py) pushes keep to the clock, one of them
    just before each round ends."""
    if not round_seconds or round_seconds % interval:
        return interval
    wait = (-ROUND_LEAD_SECONDS - now) % interval
    return wait if wait >= MIN_PAUSE_SECONDS else wait + interval


async def _sleep(stop: threading.Event, seconds: float) -> bool:
    """Sleep without blocking the loop; True when stop was set meanwhile."""
    end = time.monotonic() + seconds
    while not stop.is_set():
        remaining = end - time.monotonic()
        if remaining <= 0:
            return False
        await asyncio.sleep(min(remaining, 1.0))
    return True


def _next_utc_day(now: float) -> float:
    today = dt.datetime.fromtimestamp(now, dt.UTC).date()
    return dt.datetime.combine(today + dt.timedelta(days=1), dt.time(), dt.UTC).timestamp()


def _parse(value: Any) -> dt.datetime | None:
    if not value:
        return None
    try:
        parsed = dt.datetime.fromisoformat(str(value))
    except ValueError:
        return None
    return parsed.astimezone(dt.UTC).replace(tzinfo=None) if parsed.tzinfo else parsed
