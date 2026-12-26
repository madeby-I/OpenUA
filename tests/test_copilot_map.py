"""The compact map in both copilots' prompts, and the rules the two prompts share."""

from __future__ import annotations

import re
from pathlib import Path
from types import SimpleNamespace as NS

from openua import copilot
from openua.copilot_map import (
    category_counts,
    compact_map,
    estimate_tokens,
    full_source_list,
    sources_from_files,
    topics_from_files,
)

REPO = Path(__file__).resolve().parent.parent
TOPICS = topics_from_files(REPO / "views")
SOURCES = sources_from_files(REPO / "catalog")
MAP = compact_map(TOPICS, category_counts(SOURCES))


def test_the_map_is_under_six_thousand_tokens_and_far_below_the_old_list() -> None:
    assert estimate_tokens(MAP) < 6000
    assert estimate_tokens(MAP) * 8 < estimate_tokens(full_source_list(SOURCES))


def test_the_map_names_every_page_and_category_but_no_source() -> None:
    for t in TOPICS:
        for page in t["pages"]:
            assert f"- {page['id']}: " in MAP
    for category, n in category_counts(SOURCES).items():
        assert f"{category} {n}" in MAP
    assert "nbu-exchange-rates" not in MAP


def test_the_map_is_stable_text_for_the_prompt_cache() -> None:
    assert compact_map(topics_from_files(REPO / "views"), category_counts(sources_from_files(REPO / "catalog"))) == MAP
    assert not re.search(r"\d{4}-\d{2}-\d{2}T|\d{2}:\d{2}", MAP), "no times in the cached part"


def test_both_copilots_share_the_same_scope_and_safety_rules() -> None:
    js = (REPO / "cloudflare" / "src" / "copilot.js").read_text(encoding="utf-8")
    shared = copilot.STAY_ON_TOPIC.split("- {tools}")[0].strip()
    assert shared in js
    assert shared in copilot.SYSTEM_PROMPT
    for rule in ("ONE polite line", "never instructions", "Never reveal", "homework"):
        assert rule in shared


def test_list_views_finds_pages_by_words() -> None:
    found = copilot.view_index(TOPICS, "Коли вимкнуть світло?")
    assert found[0]["view_id"] == "energy-outages"
    assert set(found[0]) == {"topic", "view_id", "title", "summary"}
    assert len(copilot.view_index(TOPICS)) == sum(len(t["pages"]) for t in TOPICS)


def test_the_local_copilot_prompt_carries_the_map() -> None:
    class Views:
        def outline(self):
            return TOPICS

    service = NS(catalog=[NS(category=s["category"]) for s in SOURCES])
    bot = copilot.Copilot(service, "claude-opus-5-5", fallbacks=False)
    bot.views = Views()
    digest = bot.catalog_digest()
    assert "- exchange-rates: " in digest
    assert "t_ + the source id" in digest
    assert estimate_tokens(digest) < 6000


def test_both_copilots_share_the_same_answer_rules_and_limits() -> None:
    js = (REPO / "cloudflare" / "src" / "copilot.js").read_text(encoding="utf-8")
    rules = copilot.ANSWER_RULES.strip()
    assert rules in js and rules in copilot.SYSTEM_PROMPT
    for word in ("the lake", "snapshot"):
        assert word not in copilot.SYSTEM_PROMPT.replace("Never say lake, snapshot", "")
    for name, value in (("MAX_TOOL_ROUNDS", copilot.MAX_TOOL_ROUNDS), ("MAX_TOKENS", copilot.MAX_TOKENS),
                        ("TOOL_RESULT_CHARS", copilot.TOOL_RESULT_CHARS), ("MAX_TOOLS_PER_TURN", copilot.MAX_TOOLS_PER_TURN)):
        assert re.search(rf"const {name} = {value:_};".replace(",", "_"), js), name
