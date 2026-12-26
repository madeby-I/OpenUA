"""The copilots' search (openua/search.py): 30 real questions must find their page or source offline,
over the repository's catalog and views. The same fixture runs against cloudflare/src/search.js."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from openua import search
from openua.copilot_map import sources_from_files, topics_from_files

REPO = Path(__file__).resolve().parent.parent
CASES = json.loads((REPO / "tests" / "fixtures" / "copilot_questions.json").read_text(encoding="utf-8"))
SOURCES = search.index([search.source_doc(s) for s in sources_from_files(REPO / "catalog")], search.SOURCE_FIELDS)
PAGES = search.index(search.page_docs(topics_from_files(REPO / "views")), search.PAGE_FIELDS)


@pytest.mark.parametrize(("word", "expected"), CASES["stems"])
def test_stems_are_pinned(word: str, expected: str) -> None:
    assert search.stem(search.tokens(word)[0]) == expected


@pytest.mark.parametrize("case", CASES["pages"], ids=lambda c: c["q"])
def test_question_finds_its_page(case: dict) -> None:
    top = [p["id"] for p in search.rank(PAGES, case["q"])[:3]]
    assert set(top) & set(case["expect"]), f"{case['q']!r} -> {top}"


@pytest.mark.parametrize("case", CASES["sources"], ids=lambda c: c["q"])
def test_question_finds_its_source(case: dict) -> None:
    top = [s["id"] for s in search.rank(SOURCES, case["q"])[:5]]
    assert set(top) & set(case["expect"]), f"{case['q']!r} -> {top}"


def test_there_are_thirty_questions() -> None:
    assert len(CASES["pages"]) + len(CASES["sources"]) == 30


def test_stop_words_only_returns_everything_in_order() -> None:
    assert [d["id"] for d in search.rank(PAGES, "що зараз?")] == [d.item["id"] for d in PAGES]


def test_synonyms_cross_languages() -> None:
    assert search.rank(PAGES, "petrol")[0]["id"] in {"prices-fuel", "energy-fuel"}
    assert "exchange-rates" in [p["id"] for p in search.rank(PAGES, "долар")[:2]]


def test_word_prefix_not_substring() -> None:
    # "курс" must not find "конкурс" (inside a word); it must find "курси" (a word beginning).
    docs = search.index([{"id": "a", "name": "Конкурс проєктів"}, {"id": "b", "name": "Курси валют"}], search.SOURCE_FIELDS)
    assert [d["id"] for d in search.rank(docs, "курс")] == ["b"]


def test_sources_with_data_rank_first_on_a_tie() -> None:
    docs = search.index([{"id": "x-empty", "name": "Fuel"}, {"id": "y-live", "name": "Fuel"}], search.SOURCE_FIELDS)
    ranked = search.rank(docs, "fuel", has_data=lambda item: item["id"] == "y-live")
    assert [d["id"] for d in ranked] == ["y-live", "x-empty"]


@pytest.mark.parametrize("case", CASES["orders"], ids=lambda c: c["q"])
def test_rankings_are_pinned(case: dict) -> None:
    """The exact top results the Worker's search.js must also give (scripts/copilot_cost.py --pin)."""
    assert [p["id"] for p in search.rank(PAGES, case["q"])[: len(case["pages"])]] == case["pages"]
    assert [s["id"] for s in search.rank(SOURCES, case["q"])[: len(case["sources"])]] == case["sources"]
