"""Check often, download rarely.

The scheduler may look at a source far more often than its publisher changes it (``OPENUA_CHECK_SECONDS``).
So a check first asks whether anything changed, in the cheapest way that publisher offers:

1. An open-data portal (CKAN) lists when each dataset last changed: one request covers all of them
   (``openua/datasets.py``).
2. A server that sends ``ETag`` or ``Last-Modified`` answers "304 Not Modified" without the file.
3. The State Statistics Service answers "what changed since …" for each table (``CHANGES_SINCE``).
4. Otherwise the file is downloaded and compared with the last one; the same bytes are not processed again.

``ChangeCheck`` stands in for the HTTP client during one pull and raises :class:`NotModified` as soon as the
answer is known. It only does so when the last pull took a single data request, so a source that reads many
pages is always read in full. ``check_interval`` then keeps the pace fair: a big file that cannot say whether
it changed gets a daily download allowance, and a publisher that answers "too many requests" is asked less often.
"""

from __future__ import annotations

import datetime as dt
import hashlib
import json
import math
from dataclasses import asdict, dataclass, fields, replace
from typing import Any
from urllib.parse import urlsplit

from .http import Http, HttpResponse

DAY = 86_400
EPOCH = dt.datetime(1970, 1, 1)
# Requests a day to one source, however small the answers: 7 a minute, so a pull of 100 pages fits every 15 minutes.
MAX_REQUESTS_A_DAY = 10_080
# Minimum seconds between checks (and retries) of one source at these hosts, whatever its catalog interval says.
# prozorro.gov.ua answered every hourly check and has refused (HTTP 400) since it was asked every 15 and 30 minutes.
# www.apk-inform.com and www.delivery-auto.com refused us at 15 minutes and answered again after 8 hours of rest.
HOST_MIN_CHECK = {
    "comtradeapi.un.org": 1_800, "prozorro.gov.ua": 3_600, "www.apk-inform.com": 21_600, "www.delivery-auto.com": 21_600,
}
# What a service asks of its users: overpass-api.de, at most about 1 GB a day in all (a dozen sources read it).
HOST_DAILY_BYTES = {"overpass-api.de": 80_000_000}
# SDMX services that list only the figures changed after a moment, and the parameter that asks for it. Their
# "last updated" date of a table is about its structure and misses new figures, so it is not used.
CHANGES_SINCE = {"stat.gov.ua": "updatedAfter"}
CHANGES_MARGIN = dt.timedelta(hours=6)  # asked from before the last full read: a release may take a while to appear
REFUSED = frozenset({403, 429})  # "not allowed right now" / "too many requests"
REJECTED = 400  # "bad request": our mistake once, a refusal when it comes again and again (prozorro.gov.ua)
FIRST_PAUSE_SECONDS = 1_800
NEGLIGIBLE_BYTES = 50_000


class NotModified(Exception):
    """The publisher's data is the same as at the last good pull."""


@dataclass(frozen=True)
class Memo:
    """What the last good pull looked like from the outside, enough to recognise it. Holds no address and no key."""

    recipe_hash: str = ""
    stored_at: str = ""  # when the data was last read in full
    requests: int = 0  # requests the last check took, all kinds
    data_requests: int = 0
    request: str = ""  # hash of the data request
    etag: str = ""
    last_modified: str = ""
    body: str = ""  # hash of the answer
    mark: str = ""  # the publisher's own change mark (CKAN)
    average_bytes: int = 0  # sent per check, recent checks weighing more
    pause: int = 0  # seconds between checks learned from refusals; 0 = never refused

    def dump(self) -> str:
        return json.dumps(asdict(self), separators=(",", ":"))

    @classmethod
    def load(cls, text: str) -> Memo:
        try:
            data = json.loads(text)
            return cls(**{f.name: data[f.name] for f in fields(cls) if f.name in data})
        except (TypeError, ValueError):
            return cls()

    @property
    def can_skip(self) -> bool:
        return bool(self.etag or self.last_modified or self.mark)


def _hash(*parts: Any) -> str:
    return hashlib.sha256(json.dumps(parts, sort_keys=True, default=str).encode()).hexdigest()[:32]


class ChangeCheck:
    """The HTTP client of one pull. With a memo it may end the pull early; it always notes what it saw."""

    def __init__(self, http: Http, memo: Memo | None = None) -> None:
        self.http = http
        self.robots = http.robots
        self.datasets = http.datasets
        self.memo = memo
        self.requests = 0
        self.data_requests = 0
        self.sent_bytes = 0
        self.refused = False
        self.rejected = False  # an answer said 400
        self.retry_after = 0
        self.same_file = False  # downloaded in full, and the same as last time
        self._seen = Memo()
        self._mark = ""

    def stop_if(self, mark: str) -> None:
        """End the pull here when the last one noted the same change mark."""
        if self.memo and mark and self.memo.mark == mark:
            raise NotModified

    def mark(self, value: str) -> None:
        """Note the publisher's own change mark for next time."""
        self._mark = value
        if self.memo and self.memo.mark != value:
            self.memo = None  # the listing changed: read the file whatever its validators say

    async def request(self, method: str, url: str, *, lookup: bool = False, **kwargs: Any) -> HttpResponse:
        """``lookup``: the answer only helps to find or allow the data (a dataset card, robots.txt)."""
        self.requests += 1
        if lookup:
            return self._note(await self.http.request(method, url, **kwargs))
        self.data_requests += 1
        key = _hash(method, url, kwargs.get("params"), kwargs.get("json_body"), str(kwargs.get("data")), str(kwargs.get("content")))
        memo = self.memo
        known = memo if memo and memo.data_requests == 1 and self.data_requests == 1 and memo.request == key else None
        if known and method == "GET":
            conditions = {"If-None-Match": known.etag, "If-Modified-Since": known.last_modified}
            kwargs["headers"] = {**(kwargs.get("headers") or {}), **{k: v for k, v in conditions.items() if v}}
            if await self._nothing_since(url, known, kwargs):
                raise NotModified
        response = self._note(await self.http.request(method, url, **kwargs))
        if known and response.status == 304:
            raise NotModified
        body = hashlib.sha256(response.content).hexdigest()[:32]
        if known and response.status == 200 and body == known.body:
            self.same_file = True
            raise NotModified
        if response.status == 200:
            self._seen = Memo(request=key, body=body, etag=response.headers.get("etag", ""),
                              last_modified=response.headers.get("last-modified", ""))
        return response

    async def _nothing_since(self, url: str, known: Memo, kwargs: dict[str, Any]) -> bool:
        """Does the publisher say that no figure changed since the last full read? (False: read the table.)"""
        parts = urlsplit(url)
        since = CHANGES_SINCE.get(parts.hostname or "")
        if not since or "/sdmx/" not in parts.path or "/data/" not in parts.path or not known.stored_at:
            return False
        moment = dt.datetime.fromisoformat(known.stored_at) - CHANGES_MARGIN
        self.requests += 1
        params = {**(kwargs.get("params") or {}), since: moment.strftime("%Y-%m-%dT%H:%M:%SZ")}
        response = self._note(await self.http.request("GET", url, **{**kwargs, "params": params}))
        return response.status == 200 and not response.content.strip()

    async def get(self, url: str, **kwargs: Any) -> HttpResponse:
        return await self.request("GET", url, **kwargs)

    async def post(self, url: str, **kwargs: Any) -> HttpResponse:
        return await self.request("POST", url, **kwargs)

    def _note(self, response: HttpResponse) -> HttpResponse:
        self.sent_bytes += response.sent_bytes
        self.rejected = self.rejected or response.status == REJECTED
        if response.status in REFUSED:
            self.refused = True
            after = response.headers.get("retry-after", "")
            self.retry_after = max(self.retry_after, int(after) if after.isdigit() else 0)
        return response

    # ------------------------------------------------------------------ what to remember
    def after_pull(self, recipe_hash: str, stored_at: str, before: Memo | None) -> Memo:
        """The memo of a pull that was read in full and stored."""
        single = self.data_requests == 1
        seen = replace(self._seen if single else Memo(), mark=self._mark, recipe_hash=recipe_hash, stored_at=stored_at,
                       requests=self.requests, data_requests=self.data_requests)
        # A first pull that left a way to skip the next one is not held against the source.
        average = _average(before, self.sent_bytes) if before else (0 if seen.can_skip else self.sent_bytes)
        return replace(seen, average_bytes=average, pause=_eased(before))

    def after_no_change(self, before: Memo, checked_at: str) -> Memo:
        # An answer without the file costs next to nothing, so the size of the file no longer sets the pace.
        average = _average(before, self.sent_bytes) if self.sent_bytes >= NEGLIGIBLE_BYTES else 0
        stored_at = checked_at if self.same_file else before.stored_at
        return replace(before, requests=self.requests, average_bytes=average, stored_at=stored_at, pause=_eased(before))

    def after_refusal(self, before: Memo | None, refresh_seconds: int, interval: int) -> Memo:
        """Twice as long between checks (never longer than the catalog's own interval)."""
        pause = max(FIRST_PAUSE_SECONDS, 2 * interval, self.retry_after)
        return replace(before or Memo(), pause=min(pause, refresh_seconds))


def _average(before: Memo, sent: int) -> int:
    average = sent if before.average_bytes == sent else (before.average_bytes + sent) // 2
    return 0 if average < NEGLIGIBLE_BYTES else average


def _eased(before: Memo | None) -> int:
    """After a good answer the learned pause shrinks a little, so the pace settles just under the limit."""
    pause = int((before.pause if before else 0) * 0.9)
    return pause if pause >= 60 else 0


def check_interval(refresh_seconds: int, every: int, memo: Memo | None, host: str, daily_bytes: int) -> int:
    """Seconds until the next check: ``every``, unless that would be unfair to the publisher.

    ``every`` = 0 keeps the catalog's own interval, which is also the longest wait, unless the host asks for more.
    """
    host_min = HOST_MIN_CHECK.get(host, 0)
    if every <= 0 or every >= refresh_seconds:
        return max(refresh_seconds, host_min)
    wait = float(max(every, host_min))
    if memo is not None:
        wait = max(wait, memo.pause, memo.requests * DAY / MAX_REQUESTS_A_DAY)
        allowance = min(HOST_DAILY_BYTES.get(host, daily_bytes or DAY * DAY), daily_bytes or DAY * DAY)
        wait = max(wait, memo.average_bytes * DAY / allowance)
    return max(host_min, min(refresh_seconds, math.ceil(wait)))


# ---------------------------------------------------------------------------- the common round
PAGE_SLOT = 0.6  # of a round: figures shown on pages are checked last, just before the online copy is updated
OTHER_SLOTS = 0.5  # of a round: everything else spreads over its first half
LATE_START = 1 / 3  # of a round: how late a check may start (waiting for a slot) and still keep its place


def share(source_id: str) -> float:
    """A steady number between 0 and 1 for a source, to spread work evenly."""
    return int(hashlib.sha256(source_id.encode()).hexdigest()[:8], 16) / 0xFFFFFFFF


def next_check(started: dt.datetime, interval: int, every: int, source_id: str, on_page: bool,
               shortest: int = 0) -> dt.datetime:
    """When to look again (UTC, naive). Every source has its fixed place in a round of ``every`` seconds that
    starts on the clock (:00, :15, …), so checks do not drift and all of them fit into each round. ``shortest``:
    never sooner than this after ``started``, even for a check that started late in its place."""
    if every <= 0 or interval < every:
        return started + dt.timedelta(seconds=interval)
    place = every * (PAGE_SLOT if on_page else OTHER_SLOTS * share(source_id))
    since_epoch = (started - EPOCH).total_seconds()
    earliest = max(since_epoch + interval - every * LATE_START, since_epoch + shortest)
    return EPOCH + dt.timedelta(seconds=math.ceil((earliest - place) / every) * every + place)
