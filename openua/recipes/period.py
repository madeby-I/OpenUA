"""The period a file is FOR, read from what the recipe sees: a file name, a resource title, a caption.

Some publishers put the month only around the data, never in its rows: the file name ("2-sichen-veresen-2026.xlsx"),
the dataset resource title ("Форма 1 (серпень 2026)") or a table caption ("у жовтні 2026"). The recipe option
``"period": {"from": "resource_name"}`` stamps that period on every record (field ``period`` by default), so a view
can point its ``as_of`` at it. Values are written the way :mod:`openua.asof` reads them: 2026-09, 2026-Q1, 2025, 2026-10-01.
"""

from __future__ import annotations

import logging
import re
from pathlib import PurePosixPath
from typing import Any
from urllib.parse import unquote, urlsplit

from ..catalog import PeriodRule

log = logging.getLogger("openua.recipes")

# Each month as Ukrainian word stems (січень, січня, січні), transliterated stems (file names) and its English name.
_MONTHS = [
    ("січ", "sich", "january"), ("лют", "liut|lyut", "february"), ("берез", "berez", "march"), ("квіт", "kvit", "april"),
    ("трав", "trav", "may"), ("черв", "cherv", "june"), ("лип", "lyp|lip", "july"), ("серп", "serp", "august"),
    ("верес", "veres", "september"), ("жовт", "zhovt", "october"), ("листопад", "lystopad|listopad", "november"),
    ("груд", "hrud|grud", "december"),
]
_SEP = r"[\W_]{1,3}"  # spaces, dashes, brackets, underscores between the month and its year
_YEAR = r"((?:19|20)\d{2})(?!\d)"
_MONTH_YEAR = [
    re.compile(rf"(?<![^\W\d_])(?:(?:{uk}|{latin})[^\W\d_]*|{english}){_SEP}{_YEAR}", re.IGNORECASE)
    for uk, latin, english in _MONTHS
]
_QUARTER = re.compile(rf"(?<![^\W\d_])(IV|III|II|I|[1-4])(?:-?(?:й|ий))?\s*(?:квартал|quarter)[^\W\d_]*{_SEP}{_YEAR}", re.IGNORECASE)
_ROMAN = {"I": 1, "II": 2, "III": 3, "IV": 4}
_DMY = re.compile(r"(?<!\d)(\d{1,2})\.(\d{1,2})\.((?:19|20)\d{2})(?!\d)")
_DMY_PACKED = re.compile(r"(?<!\d)([0-3]\d)([01]\d)((?:19|20)\d{2})(?!\d)")  # a file name: 5pf01102026.xlsx
_LONE_YEAR = re.compile(rf"(?<!\d){_YEAR}")


def _last_month_year(text: str) -> str | None:
    found = [(m.start(), m.group(1), month) for month, pattern in enumerate(_MONTH_YEAR, 1) for m in pattern.finditer(text)]
    if not found:
        return None
    _, year, month = max(found)  # "січень-вересень 2026": the period ends with the last month named
    return f"{year}-{month:02d}"


def read_period(text: str | None) -> str | None:
    """The period a title or file name names: a month, a quarter, a day or a year; None when it names none."""
    if not text:
        return None
    if month := _last_month_year(text):
        return month
    if quarter := list(_QUARTER.finditer(text)):
        q = quarter[-1]
        number = _ROMAN.get(q.group(1).upper()) or int(q.group(1))
        return f"{q.group(2)}-Q{number}"
    if day := list(_DMY.finditer(text)) or list(_DMY_PACKED.finditer(text)):
        d = day[-1]
        return f"{d.group(3)}-{int(d.group(2)):02d}-{int(d.group(1)):02d}"
    if year := list(_LONE_YEAR.finditer(text)):
        return year[-1].group(1)
    return None


def _file_name(url: str) -> str:
    return unquote(PurePosixPath(urlsplit(url).path).name)


def _published_day(value: Any) -> str | None:
    match = re.match(r"\d{4}-\d{2}-\d{2}", str(value or ""))
    return match.group(0) if match else None


def period_of(rule: PeriodRule, meta: dict[str, Any], url: str) -> str | None:
    """Read the period from the part of the fetch the rule names (CKAN meta, the file URL, a scraped caption)."""
    if rule.from_ == "published":
        return _published_day(meta.get("resource_modified"))
    if rule.from_ == "resource_name":
        return read_period(meta.get("resource_name"))
    if rule.from_ == "file_name":
        return read_period(_file_name(str(meta.get("resource_url") or url)))
    return read_period(meta.get("period_text"))


def stamp_period(records: list[dict[str, Any]], rule: PeriodRule | None, meta: dict[str, Any], url: str, source_id: str) -> list[dict[str, Any]]:
    """Every record with the period added (new dicts); an unreadable period is logged and left empty."""
    if rule is None:
        return records
    period = period_of(rule, meta, url)
    if period is None:
        log.warning("%s: no period found in %s", source_id, rule.from_)
    return [{**record, rule.field: period} for record in records]
