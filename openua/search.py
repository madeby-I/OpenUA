"""Word search for the copilots' list_sources and list_views, in Ukrainian, English and Russian.

The copilot no longer carries the whole source list in its prompt (see copilot_map.py), so finding a
source is this search's job. A question like "Скільки коштує бензин у Львові?" becomes concepts
(stop words dropped, words stemmed: бензин, львов), each widened by its synonym group (бензин →
пальне, fuel, petrol…; львів → lviv), and matched as word prefixes against weighted fields
(name and tags count more than the description). Ranking: score, then how many concepts matched,
then sources that have data.

cloudflare/src/search.js is the same algorithm for the Worker's copilot; both read
search_words.json, and the same 30 test questions run against both (tests/fixtures/).
"""

from __future__ import annotations

import json
import re
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Any

WORDS_FILE = Path(__file__).with_name("search_words.json")
MIN_STEM = 3
PREFIX_FACTOR = 0.8   # "долар" in "долара" counts a little less than the word itself
SYNONYM_FACTOR = 0.9  # a synonym counts a little less than the word that was asked
COVERAGE_BONUS = 2.0  # per matched concept: three words matched beat one word matched three times

# Field weights. Sources: what the copilot passes as q is usually a topic word.
SOURCE_FIELDS: tuple[tuple[str, float], ...] = (
    ("id", 3.0), ("name", 3.0), ("name_uk", 3.0), ("tags", 2.5), ("category", 1.5), ("about", 1.0),
)
PAGE_FIELDS: tuple[tuple[str, float], ...] = (
    ("id", 3.0), ("title", 3.0), ("summary", 2.0), ("topic", 1.5),
)

_TOKEN = re.compile(r"[^\W_]+")
_APOSTROPHES = re.compile(r"[’'ʼ`´]")
_CYRILLIC = re.compile(r"[а-яіїєґё]")


@lru_cache(maxsize=1)
def _words() -> dict[str, Any]:
    data = json.loads(WORDS_FILE.read_text(encoding="utf-8"))
    suffixes = {script: sorted(items, key=len, reverse=True) for script, items in data["suffixes"].items()}
    stopwords = frozenset(normalize(w) for w in data["stopwords"])
    groups: dict[str, frozenset[str]] = {}
    for group in data["synonyms"]:
        stems = frozenset(stem(t, suffixes) for w in group for t in tokens(w))
        for s in stems:
            groups[s] = groups.get(s, frozenset()) | stems
    return {"stopwords": stopwords, "groups": groups, "suffixes": suffixes}


def normalize(text: str) -> str:
    return _APOSTROPHES.sub("", str(text).lower()).replace("ё", "е").replace("ґ", "г")


def tokens(text: str) -> list[str]:
    return _TOKEN.findall(normalize(text))


def stem(word: str, suffixes: dict[str, list[str]] | None = None) -> str:
    """A light stem: one common ending off, never below MIN_STEM letters (short words stay whole)."""
    suffixes = suffixes or _words()["suffixes"]
    if len(word) <= MIN_STEM:
        return word
    if _CYRILLIC.search(word):
        for suffix in suffixes["cyrillic"]:
            if word.endswith(suffix) and len(word) - len(suffix) >= MIN_STEM:
                return word[: -len(suffix)]
        return word
    if word.endswith("ies") and len(word) > 4:
        return word[:-3] + "y"
    if word.endswith("ss"):
        return word
    for suffix in suffixes["latin"]:
        if suffix != "ies" and word.endswith(suffix) and len(word) - len(suffix) >= MIN_STEM:
            return word[: -len(suffix)]
    return word


@dataclass(frozen=True)
class Concept:
    asked: str                  # the stem of the word in the question
    alternatives: frozenset[str]  # its synonym group's stems (asked included)


def concepts(query: str) -> list[Concept]:
    """The question's meaningful words, each with its synonyms; stop words and repeats dropped."""
    words = _words()
    out: list[Concept] = []
    seen: set[str] = set()
    for token in tokens(query):
        if token in words["stopwords"] or (len(token) < 2 and not token.isdigit()):
            continue
        s = stem(token)
        if s in seen:
            continue
        seen.add(s)
        out.append(Concept(s, words["groups"].get(s, frozenset()) | {s}))
    return out


def _match(alt: str, token: str) -> float:
    """1 for the same word, PREFIX_FACTOR when the token starts with the stem, else 0."""
    if token == alt or stem(token) == alt:
        return 1.0
    if len(alt) >= MIN_STEM and token.startswith(alt):
        return PREFIX_FACTOR
    return 0.0


def _field_text(value: Any) -> str:
    if isinstance(value, dict):
        return " ".join(str(v) for v in value.values() if v)
    if isinstance(value, (list, tuple)):
        return " ".join(str(v) for v in value if v)
    return str(value or "")


@dataclass(frozen=True)
class Indexed:
    item: dict[str, Any]
    fields: tuple[tuple[float, tuple[str, ...]], ...]  # (weight, tokens)
    hay: str                                           # every field, normalised: a cheap pre-filter


def index(items: Iterable[dict[str, Any]], fields: Sequence[tuple[str, float]]) -> list[Indexed]:
    out = []
    for item in items:
        parts = [(weight, tuple(tokens(_field_text(item.get(name))))) for name, weight in fields]
        out.append(Indexed(item, tuple(parts), " ".join(" ".join(t) for _, t in parts)))
    return out


def score(doc: Indexed, wanted: list[Concept]) -> tuple[float, int]:
    total = 0.0
    matched = 0
    for concept in wanted:
        best = 0.0
        for alt in concept.alternatives:
            if alt not in doc.hay:
                continue
            factor = 1.0 if alt == concept.asked else SYNONYM_FACTOR
            for weight, field_tokens in doc.fields:
                for token in field_tokens:
                    m = _match(alt, token)
                    if m:
                        best = max(best, weight * m * factor)
        if best:
            total += best + COVERAGE_BONUS
            matched += 1
    return total, matched


def rank(docs: list[Indexed], query: str, has_data: Any = None) -> list[dict[str, Any]]:
    """Items matching the query, best first; every item (as given) when the query has no words."""
    wanted = concepts(query)
    if not wanted:
        return [d.item for d in docs]
    scored = []
    for position, doc in enumerate(docs):
        total, matched = score(doc, wanted)
        if total:
            data = 1 if has_data and has_data(doc.item) else 0
            scored.append((-total, -matched, -data, position, doc.item))
    scored.sort(key=lambda row: row[:4])
    return [row[4] for row in scored]


def source_doc(source: Any) -> dict[str, Any]:
    """The searchable fields of a source (a catalog Source, or an API / catalog dict). The Worker's
    copy of these (online.brief: _tags, _about) must fit in one push, so no English description."""
    get = _getter(source)
    return {
        "id": get("id"), "name": get("name"), "name_uk": get("name_uk"), "category": get("category"),
        "tags": search_tags(source), "about": search_about(source),
    }


def _getter(source: Any) -> Any:
    return source.get if isinstance(source, dict) else (lambda key, default=None: getattr(source, key, default))


def search_tags(source: Any) -> str:
    get = _getter(source)
    return " ".join([*(get("tags") or []), str(get("subcategory") or "")]).strip()


def search_about(source: Any) -> str:
    get = _getter(source)
    return " ".join(str(get(k) or "") for k in ("publisher", "publisher_uk", "business_value_uk")).strip()


def page_docs(topics: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Pages to search, from copilot_map topics ({id, title, pages: [{id, title, summary}]})."""
    return [
        {"id": page["id"], "title": page["title"], "summary": page.get("summary"), "topic": topic["title"]}
        for topic in topics for page in topic.get("pages", [])
    ]
