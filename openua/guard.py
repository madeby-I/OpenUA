"""The shrink guard: keep the last good table when a pull looks broken.

Upstream sites change without notice. A page that suddenly gets 3 rows instead of 300, or loses the
column it sorts by, would show a wrong number as if it were true. So before a pull replaces a source's
table, it is compared with the previous good pull; when it has far fewer rows, comes back empty, or
loses a column a page uses, the old table stays, and the pull is logged and reported as ``held``.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .views import load_hubs

# A pull with fewer than this share of the previous rows is held …
SHRINK_RATIO = 0.5
# … but only when the previous pull was big enough for the share to mean something.
SHRINK_MIN_PREVIOUS = 10
# A smaller table is believed once this many checks in a row agree on its size, so that a real change
# upstream does not freeze a page for ever with nobody watching. Empty pulls and lost columns never are.
SETTLES_AFTER = 3
SETTLES_WITHIN = 0.2

TABLE_RE = re.compile(r"\bt_[a-z0-9_]+\b", re.IGNORECASE)
WORD_RE = re.compile(r'"((?:[^"]|"")+)"|\b([^\W\d][\w]*)\b')
STRING_RE = re.compile(r"'(?:[^']|'')*'")


@dataclass(frozen=True)
class PreviousPull:
    """What the last stored pull looked like: its row count and the page columns it had filled."""

    count: int = 0
    page_columns: frozenset[str] | set[str] = field(default_factory=frozenset)


def sql_columns(sql: str) -> set[str]:
    """Every identifier-like word in a query, lower-cased; string literals are ignored."""
    words: set[str] = set()
    for quoted, bare in WORD_RE.findall(STRING_RE.sub(" ", sql)):
        words.add((quoted.replace('""', '"') if quoted else bare).lower())
    return words


def _queries(views_dir: Path) -> list[str]:
    out: list[str] = []
    for hub in load_hubs(views_dir):
        for view in hub.views:
            if view.headline:
                out.append(view.headline.sql)
            out.extend(block.sql for block in view.blocks)
    return out


def page_columns(views_dir: Path) -> dict[str, set[str]]:
    """Typed table -> words its page queries use. Intersect with the table's real columns before use.

    A query naming two tables credits its words to both: a guard that is sometimes too careful is
    better than one that lets a page lose its column.
    """
    used: dict[str, set[str]] = {}
    for sql in _queries(views_dir):
        words = sql_columns(sql)
        for table in {t.lower() for t in TABLE_RE.findall(sql)}:
            used.setdefault(table, set()).update(words)
    return used


def _filled_columns(records: list[dict[str, Any]]) -> set[str]:
    filled: set[str] = set()
    for record in records:
        filled.update(k.lower() for k, v in record.items() if v not in (None, ""))
    return filled


def settled(count: int, recent: list[dict[str, Any]]) -> bool:
    """Whether the pulls held just before this one (newest first) returned about as many rows."""
    before = recent[: SETTLES_AFTER - 1]
    return count > 0 and len(before) == SETTLES_AFTER - 1 and all(
        f.get("status") == "held" and abs(int(f.get("records") or 0) - count) <= count * SETTLES_WITHIN for f in before
    )


def _lost_columns(records: list[dict[str, Any]], previous: PreviousPull) -> str | None:
    lost = sorted(set(previous.page_columns) - _filled_columns(records))
    return f"lost columns used by pages: {', '.join(lost)}; kept the previous pull" if lost else None


def hold_reason(records: list[dict[str, Any]], previous: PreviousPull, volatile: bool = False) -> str | None:
    """Why this pull must not replace the previous one, or None when it may.

    ``volatile`` sources (live alerts, outage lists) legitimately swing from many rows to few or none. Rows
    that no longer fill the page columns are still an error answer (``{"error": ...}`` read as one record).
    """
    count = len(records)
    if volatile:
        return _lost_columns(records, previous) if count else None
    if previous.count and not count:
        return f"returned no rows; kept the previous {previous.count}"
    if previous.count >= SHRINK_MIN_PREVIOUS and count < previous.count * SHRINK_RATIO:
        return f"returned {count} rows instead of {previous.count}; kept the previous pull"
    return _lost_columns(records, previous)
