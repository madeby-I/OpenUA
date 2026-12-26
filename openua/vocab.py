"""Fixed English words for values that come from a closed list: regions, cities, periods, legal forms.

These never need a model: "Донецька обл." is always "Donetsk region" and "II кв. 2026" is "Q2 2026".
The words live in ``openua/data/vocab_en.json``. ``lookup`` answers instantly or returns None;
``name_fallback`` romanises a person or company name by the official table until a translation exists.
"""

from __future__ import annotations

import json
import re
from functools import lru_cache
from pathlib import Path
from typing import Any

from .romanize import romanize

VOCAB_PATH = Path(__file__).resolve().parent / "data" / "vocab_en.json"
CYRILLIC = re.compile(r"[\u0400-\u04ff]")
APOSTROPHES = re.compile(r"[’ʼ`‘]")
QUARTERS = {"I": 1, "II": 2, "III": 3, "IV": 4}


def normalize(text: str) -> str:
    """One spelling for lookups: single spaces, one apostrophe form."""
    return APOSTROPHES.sub("'", " ".join(str(text).split()))


@lru_cache(maxsize=1)
def _vocab() -> dict[str, Any]:
    data = json.loads(VOCAB_PATH.read_text(encoding="utf-8"))
    regions = data["regions"]
    months_en = ["January", "February", "March", "April", "May", "June", "July", "August", "September",
                 "October", "November", "December"]
    month_of = {form: months_en[i] for i, forms in enumerate(data["months"]) for form in forms}
    month_re = re.compile(rf"(?<![^\W\d_])({'|'.join(month_of)})(?![^\W\d_])", re.IGNORECASE)
    # longest form first, so "Приватне акціонерне товариство" wins over "акціонерне товариство"
    forms = sorted(data["legal_forms"], key=len, reverse=True)
    legal_re = re.compile(rf"^({'|'.join(re.escape(f) for f in forms)})(?![^\W\d_])\s*", re.IGNORECASE)
    return {
        "exact": {normalize(k).lower(): v for k, v in data["exact"].items()},
        "regions": regions,
        # genitive / locative forms: "Київської області", "у Київській області"
        "region_stems": {name[:-1].lower(): en for name, en in regions.items()},
        "month_of": month_of,
        "month_re": month_re,
        "legal": {k.lower(): v for k, v in data["legal_forms"].items()},
        "legal_re": legal_re,
    }


REGION_RE = re.compile(r"^(?P<adj>[\w'-]+?)(?P<end>а|ої|ій)(?:\s+(?:область|області|обл\.?))?$", re.IGNORECASE)


def _region(text: str) -> str | None:
    match = REGION_RE.match(text)
    if not match:
        return None
    en = _vocab()["region_stems"].get(match["adj"].lower())
    if en is None:
        return None
    bare = match["end"].lower() == "а" and text.lower() == f"{match['adj']}{match['end']}".lower()
    if bare and not text[:1].isupper():
        return None  # "київська" in running text is an adjective, not a region name
    return f"{en} region"


def _period(text: str) -> str | None:
    """'серпень 2026' -> 'August 2026', 'II кв. 2026' -> 'Q2 2026', 'I півріччя 2026 р.' -> 'H1 2026'."""
    vocab = _vocab()
    out = vocab["month_re"].sub(lambda m: vocab["month_of"][m[1].lower()], text)
    out = re.sub(r"(?<![^\W\d_])(IV|III|II|I)\s*кв(?:\.|артал)", lambda m: f"Q{QUARTERS[m[1]]}", out)
    out = re.sub(r"(?<![^\W\d_])(I|II)\s*півріччя", lambda m: f"H{QUARTERS[m[1]]}", out)
    out = re.sub(r"з початку року", "year to date", out, flags=re.IGNORECASE)
    out = re.sub(r"(\d{4})\s*(?:р\.|року|рік)", r"\1", out)
    if out == text or CYRILLIC.search(out):
        return None
    return out[:1].upper() + out[1:]


TOWN_RE = re.compile(r"^(?P<town>[^,]{2,60}),\s*(?P<region>[^,]+)$")


def _town_and_region(text: str) -> str | None:
    """'Нова Ушиця, Хмельницька обл.' -> 'Nova Ushytsia, Khmelnytskyi region' (the town is a name: romanised)."""
    match = TOWN_RE.match(text)
    if not match:
        return None
    region = _region(match["region"].strip())
    if region is None:
        return None
    town = match["town"].strip()
    bare = re.sub(r"^(?:м\.|с\.|смт\.?|селище|село|місто)\s*", "", town)  # "м. Долина" -> "Долина"
    town_en = _vocab()["exact"].get(town.lower()) or _vocab()["exact"].get(bare.lower()) or romanize(bare)
    return f"{town_en}, {region}"


REGION_DOT_RE = re.compile(r"^(?P<region>[^·]+?)\s*·\s*(?P<town>[^·]{2,60})$")


def _region_dot_town(text: str) -> str | None:
    """'Одеська область · Олександрівка' -> 'Odesa region · Oleksandrivka'."""
    match = REGION_DOT_RE.match(text)
    region = _region(match["region"]) if match else None
    if region is None:
        return None
    town = match["town"].strip()
    return f"{region} · {_vocab()['exact'].get(town.lower()) or romanize(town)}"


def lookup(text: str) -> str | None:
    """English for a value from a closed list, or None."""
    key = normalize(text)
    if not key or not CYRILLIC.search(key):
        return None
    exact = _vocab()["exact"].get(key.lower())
    if exact is not None:
        return exact
    return _region(key) or _town_and_region(key) or _region_dot_town(key) or _period(key)


def name_fallback(text: str) -> str:
    """'ТОВ "Ромашка"' -> 'LLC "Romashka"': legal form in English, the name itself romanised."""
    key = normalize(text)
    vocab = _vocab()
    match = vocab["legal_re"].match(key)
    if match:
        form = vocab["legal"][match[1].lower()]
        rest = key[match.end():]
        return f"{form} {romanize(rest)}".strip()
    return romanize(key)
