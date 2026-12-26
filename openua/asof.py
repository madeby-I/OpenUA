"""The data's own date: what period a number is FOR (not when we last checked its source).

A view names, per headline and block, a column of its SQL that holds that date (``as_of``), or the literal
``"live"`` for things true at the moment of checking (shop prices, open tenders). This module reads such a
column, keeps its newest value, and says whether it is older than the data's normal rhythm allows.
"""

from __future__ import annotations

import calendar
import datetime as dt
import re
from dataclasses import dataclass
from typing import Any

LIVE = "live"
AS_OF_PATTERN = r"^(live|[a-z_][a-z0-9_]*)$"
# ``stale_by``: what decides the old-number dot when it is not the item's own date: a column (its newest value),
# "check" (the newest check is late) or "never". It keeps the dot where it was when an item's dating changes.
STALE_CHECK, STALE_NEVER = "check", "never"
STALE_BY_PATTERN = r"^[a-z_][a-z0-9_]*$"

# How late a period may normally be published, on top of how often we check its source.
LAG_DAYS = {"time": 4, "day": 4, "month": 62, "quarter": 153, "year": 548}
# "30 November" on data checked less often than daily is a monthly figure dated by its last day.
MONTHLY_CHECK_SECONDS = 86_400
# A day further ahead than this (a bond's maturity, a planned auction) is not what a number is for.
FUTURE_DAYS = 4
LIVE_FACTOR = 3  # "live" data goes stale after this many missed checks …
LIVE_SLACK = dt.timedelta(hours=1)  # … plus an hour

UK_MONTHS = ["січень", "лютий", "березень", "квітень", "травень", "червень",
             "липень", "серпень", "вересень", "жовтень", "листопад", "грудень"]
UK_MONTHS_OF = ["січня", "лютого", "березня", "квітня", "травня", "червня",
                "липня", "серпня", "вересня", "жовтня", "листопада", "грудня"]

_TIME = re.compile(r"^(\d{4}-\d{2}-\d{2})[T ](\d{2}:\d{2})")
_DAY = re.compile(r"^(\d{4})-(\d{2})-(\d{2})$")
_COMPACT_DAY = re.compile(r"^(\d{4})(\d{2})(\d{2})$")
_DMY = re.compile(r"^(\d{1,2})\.(\d{1,2})\.(\d{4})$")
_MONTH = re.compile(r"^(\d{4})-(\d{2})$")
_QUARTER = re.compile(r"^(\d{4})-?Q([1-4])$", re.IGNORECASE)
_YEAR = re.compile(r"^(\d{4})$")
_UK_MONTH = re.compile(r"^(\w+)\s+(\d{4})(?:\s*р\.?)?$")


@dataclass(frozen=True)
class Period:
    value: str  # "2026-11", "2026-Q3", "2026", "2026-12-24", "2026-12-24T19:38"
    precision: str  # time | day | month | quarter | year
    end: dt.date  # the last day the period covers

    def payload(self) -> dict[str, str]:
        return {"value": self.value, "precision": self.precision}


def _month_end(year: int, month: int) -> dt.date:
    return dt.date(year, month, calendar.monthrange(year, month)[1])


def _day(year: int, month: int, day: int) -> Period | None:
    try:
        date = dt.date(year, month, day)
    except ValueError:
        return None
    return Period(date.isoformat(), "day", date)


def _from_datetime(value: dt.datetime) -> Period:
    """A moment in UTC, as the portal reads it: "06:57+01:00" is 05:57, not 06:57. Midnight as written is a day;
    a moment that only falls on midnight in UTC ("01:00+01:00") stays a moment."""
    if value.time() == dt.time(0, 0):
        return Period(value.date().isoformat(), "day", value.date())
    if value.tzinfo is not None:
        value = value.astimezone(dt.UTC)
    return Period(value.strftime("%Y-%m-%dT%H:%M"), "time", value.date())


def _from_text(text: str) -> Period | None:
    if m := _TIME.match(text):
        try:
            return _from_datetime(dt.datetime.fromisoformat(text))  # keeps an offset ("+01:00", "Z")
        except ValueError:
            pass
        try:
            return _from_datetime(dt.datetime.fromisoformat(f"{m.group(1)}T{m.group(2)}"))
        except ValueError:
            return None
    if m := _DAY.match(text) or _COMPACT_DAY.match(text):
        return _day(int(m.group(1)), int(m.group(2)), int(m.group(3)))
    if m := _DMY.match(text):
        return _day(int(m.group(3)), int(m.group(2)), int(m.group(1)))
    if m := _MONTH.match(text):
        year, month = int(m.group(1)), int(m.group(2))
        return Period(text, "month", _month_end(year, month)) if 1 <= month <= 12 else None
    if m := _QUARTER.match(text):
        year, quarter = int(m.group(1)), int(m.group(2))
        return Period(f"{year}-Q{quarter}", "quarter", _month_end(year, quarter * 3))
    if m := _YEAR.match(text):
        return Period(text, "year", dt.date(int(text), 12, 31))
    if m := _UK_MONTH.match(text):  # "серпень 2026", as Ukrainian pages write a month
        word = m.group(1).lower()
        forms = UK_MONTHS if word in UK_MONTHS else UK_MONTHS_OF
        if word in forms:
            month = forms.index(word) + 1
            return Period(f"{m.group(2)}-{month:02d}", "month", _month_end(int(m.group(2)), month))
    return None


def parse_period(value: Any) -> Period | None:
    """The period a value names, or None when it is not a date we can read."""
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, dt.datetime):
        return _from_datetime(value)
    if isinstance(value, dt.date):
        return Period(value.isoformat(), "day", value)
    if isinstance(value, int):
        return Period(str(value), "year", dt.date(value, 12, 31)) if 1900 <= value <= 2100 else None
    if isinstance(value, str):
        return _from_text(value.strip())
    return None


def newest(values: Any) -> Period | None:
    """The latest period among a column's values (unreadable ones ignored)."""
    periods = [p for p in (parse_period(v) for v in values) if p is not None]
    return max(periods, key=lambda p: (p.end, p.value)) if periods else None


def is_stale(period: Period, every_seconds: int | None, now: dt.datetime) -> bool:
    """Older than its rhythm allows: the usual publication lag for its precision plus one check interval."""
    month_end = period.precision == "day" and period.end == _month_end(period.end.year, period.end.month)
    rhythm = "month" if month_end and (every_seconds or 0) > MONTHLY_CHECK_SECONDS else period.precision
    allowed = dt.timedelta(days=LAG_DAYS[rhythm], seconds=every_seconds or 0)
    return now.date() - period.end > allowed


def is_ahead(period: Period, now: dt.datetime) -> bool:
    """A date too far ahead to be the data's own (rates are published a weekend ahead at most)."""
    return period.precision in {"day", "time"} and period.end - now.date() > dt.timedelta(days=FUTURE_DAYS)


def live_stale(checked_at: str | None, every_seconds: int | None, now: dt.datetime) -> bool:
    """'Live' data is old once its source has missed several checks in a row."""
    if not checked_at:
        return False
    try:
        at = dt.datetime.fromisoformat(str(checked_at)).replace(tzinfo=None)
    except ValueError:
        return False
    return now - at > LIVE_FACTOR * dt.timedelta(seconds=every_seconds or 3600) + LIVE_SLACK


# ---------------------------------------------------------------------- words that promise freshness
# On an old number, "now" is a lie. A view may give its own stale caption; otherwise these words go.
_NOW_WORDS = {
    "en": re.compile(r"\b(right now|now|today|currently|current)\b", re.IGNORECASE),
    "uk": re.compile(r"(?<!\w)(зараз|сьогодні|нині|наразі|поточн\w*)(?!\w)", re.IGNORECASE),
}


def _drop(text: str, pattern: re.Pattern[str]) -> str:
    cut = re.sub(r"\s{2,}", " ", pattern.sub("", text)).strip(" ,:–—-")
    if not cut:
        return text  # the whole label was "now": keep it rather than show nothing
    return cut[0].upper() + cut[1:] if text[:1].isupper() else cut


def drop_now(text: dict[str, str] | None) -> dict[str, str] | None:
    if not text:
        return text
    return {lang: _drop(value, _NOW_WORDS[lang]) if lang in _NOW_WORDS and value else value for lang, value in text.items()}


def short_publisher(name: str) -> str:
    """'National Bank of Ukraine (source: Ukrstat)' -> 'National Bank of Ukraine'."""
    return re.split(r"\s+[(—–]|\s+-\s+", name or "", maxsplit=1)[0].strip()
