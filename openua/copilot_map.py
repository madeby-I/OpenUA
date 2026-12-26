"""The compact map both copilots keep in their (cached) system prompt.

The portal's topics with their pages (id, title in both languages, one line) and the source categories
with their counts: a few thousand tokens, where the full source list would be tens of thousands on every
uncached question. Sources are found with list_sources (openua/search.py), pages are read with read_view.
"""

from __future__ import annotations

import json
from collections import Counter
from collections.abc import Iterable
from pathlib import Path
from typing import Any

from .policy import POLICY_FILE

CHARS_PER_TOKEN = 3.2  # a local estimate for Cyrillic-heavy text (no tokenizer call, no API)

INTRO = (
    "OpenUA map: the portal's topics and their pages, then the source categories.\n"
    "- To answer from a page, call read_view with its page id (the id before the colon).\n"
    "- list_views(q) searches the pages; list_sources(q, category) finds any source by words in Ukrainian\n"
    "  or English (word beginnings and synonyms, best match first). Pass what the data is about\n"
    "  (\"бензин\", \"tender winners\"); places and dates are inside the records: filter them with get_records."
)


def _text(value: Any, lang: str) -> str:
    if isinstance(value, dict):
        return str(value.get(lang) or value.get("en") or value.get("uk") or "")
    return str(value or "")


def topic(hub_id: str, title: Any, tiles: Iterable[dict[str, Any]]) -> dict[str, Any]:
    """One topic for the map from a hub and its tiles (both have bilingual title / summary)."""
    return {
        "id": hub_id, "title": title,
        "pages": [{"id": t["id"], "title": t.get("title"), "summary": t.get("summary")} for t in tiles],
    }


def compact_map(topics: list[dict[str, Any]], categories: dict[str, int]) -> str:
    lines = [INTRO, ""]
    for t in topics:
        lines.append(f"{_text(t['title'], 'en')} / {_text(t['title'], 'uk')} (topic {t['id']}):")
        for page in t["pages"]:
            uk, en = _text(page.get("title"), "uk"), _text(page.get("title"), "en")
            lines.append(f"- {page['id']}: {uk} / {en} — {_text(page.get('summary'), 'en')}")
    total = sum(categories.values())
    counts = ", ".join(f"{name} {n}" for name, n in sorted(categories.items(), key=lambda kv: (-kv[1], kv[0])))
    lines += ["", f"Source categories ({total} sources; use as list_sources category): {counts}."]
    return "\n".join(lines)


def category_counts(sources: Iterable[Any]) -> dict[str, int]:
    return dict(Counter(s["category"] if isinstance(s, dict) else s.category for s in sources))


def estimate_tokens(text: str) -> int:
    return round(len(text) / CHARS_PER_TOKEN)


def full_source_list(sources: Iterable[dict[str, Any]]) -> str:
    """What the prompt held before the map (every source by category). Kept only to measure the saving."""
    by_category: dict[str, list[str]] = {}
    for s in sources:
        flag = "" if s.get("status", "live") == "live" else f" [{s.get('status')}]"
        by_category.setdefault(s["category"], []).append(f"  {s['id']}: {s['name']}{flag}")
    blocks = [f"{category}:\n" + "\n".join(lines) for category, lines in sorted(by_category.items())]
    return "Sources in the catalog:\n" + "\n".join(blocks)


# ---------------------------------------------------------------------- from the repository files
def topics_from_files(views_dir: Path) -> list[dict[str, Any]]:
    """Topics straight from views/*.json (tests and scripts: no running engine needed)."""
    hubs = [json.loads(p.read_text(encoding="utf-8")) for p in sorted(views_dir.glob("*.json"))]
    hubs.sort(key=lambda h: h.get("order", 0))
    return [topic(h["id"], h["title"], h.get("views", [])) for h in hubs]


def sources_from_files(catalog_dir: Path) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for path in sorted(catalog_dir.glob("*.json")):
        if path.name == POLICY_FILE:  # the data policy, not sources
            continue
        data = json.loads(path.read_text(encoding="utf-8"))
        out.extend(data["sources"] if isinstance(data, dict) else data)
    return out
