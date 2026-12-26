"""The copilot's language: tool results in the reader's language, the page-language line, readable chip names.

The model answers in the language of the question, or the page's when the question does not show one.
It gets data already in that language (``<field>__en`` where the site has English, ``{uk, en}`` labels
picked), so it does not have to translate numbers, units and names itself. cloudflare/src/copilot_lang.js
is the Worker's copy: change both together.
"""

from __future__ import annotations

import datetime as dt
import re
from typing import Any
from zoneinfo import ZoneInfo

KYIV = ZoneInfo("Europe/Kyiv")
EN_SUFFIX = "__en"
BILINGUAL = frozenset({"uk", "en"})
MONTHS_EN = ("January", "February", "March", "April", "May", "June", "July", "August", "September",
             "October", "November", "December")


def pick_lang(lang: str) -> str:
    return "en" if lang == "en" else "uk"


def _bilingual(value: dict[str, Any]) -> bool:
    return bool(value) and set(value) <= BILINGUAL and all(isinstance(v, (str, type(None))) for v in value.values())


def localize(payload: Any, lang: str) -> Any:
    """A copy in one language: `x` becomes `x__en` in English, `{uk, en}` labels are picked, the English
    twins and translation flags are dropped."""
    lang = pick_lang(lang)
    if isinstance(payload, list):
        return [localize(v, lang) for v in payload]
    if not isinstance(payload, dict):
        return payload
    if _bilingual(payload):
        return payload.get(lang) or payload.get("uk") or payload.get("en") or ""
    out: dict[str, Any] = {}
    for key, value in payload.items():
        if key.endswith(EN_SUFFIX) or key == "machine_translated":
            continue
        twin = payload.get(key + EN_SUFFIX)
        out[key] = twin if lang == "en" and twin not in (None, "") else localize(value, lang)
    return out


def context_line(lang: str, now: dt.datetime | None = None) -> str:
    """The uncached tail of the system prompt: today in Kyiv and the page language."""
    now = (now or dt.datetime.now(dt.UTC)).astimezone(KYIV)
    today = f"{now.day} {MONTHS_EN[now.month - 1]} {now.year}, {now:%H:%M} Kyiv time"
    page = "English" if pick_lang(lang) == "en" else "Ukrainian"
    return f"Now: {today}. The page the person is on is in {page}."


def _initials(publisher: str) -> str:
    return "".join(w[0] for w in re.findall(r"[^\W\d_]+", publisher) if len(w) > 2 or w[0].isupper()).lower()


def chip_name(name: str, publisher: str = "") -> str:
    """Publisher first, so a chip reads "Minfin · Fuel prices", unless the name already names the publisher
    (by its first word or its initials: "NBU official rates" from the National Bank of Ukraine)."""
    name, publisher = (name or "").strip(), (publisher or "").strip()
    words = re.findall(r"[^\W_]+", publisher.lower())
    if not words:
        return name
    in_name = set(re.findall(r"[^\W_]+", name.lower()))
    if words[0] in in_name or _initials(publisher) in in_name:
        return name
    return f"{publisher} · {name}"
