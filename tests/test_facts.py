"""Every number the docs state is computed by scripts/facts.py; this keeps docs/facts.json and the docs in step."""

from __future__ import annotations

import importlib.util
import json

from openua.config import PROJECT_ROOT

spec = importlib.util.spec_from_file_location("facts", PROJECT_ROOT / "scripts" / "facts.py")
facts = importlib.util.module_from_spec(spec)
spec.loader.exec_module(facts)


def test_markers_are_checked_and_rewritten() -> None:
    text = "We have <!--fact:sources-->1,000<!--/fact--> sources and <!--fact:nope-->3<!--/fact--> others."
    known = {"sources": 1152}
    assert facts.stale_markers(text, known) == ["sources: shown 1,000, is 1,152", "nope: no such fact"]
    assert facts.update_markers(text, known) == (
        "We have <!--fact:sources-->1,152<!--/fact--> sources and <!--fact:nope-->3<!--/fact--> others."
    )
    assert facts.render(6.7) == "6.7" and facts.render("2026-12-25") == "2026-12-25"


def test_facts_json_and_every_number_in_the_docs_match_the_repository() -> None:
    current = facts.compute()
    assert json.loads(facts.FACTS.read_text(encoding="utf-8")) == current, "run scripts/facts.py"
    stale = {
        str(path.relative_to(PROJECT_ROOT)): problems
        for path in facts.doc_files()
        if (problems := facts.stale_markers(path.read_text(encoding="utf-8"), current))
    }
    assert stale == {}, "run scripts/facts.py"


def test_the_readme_states_its_numbers_through_facts() -> None:
    readme = (PROJECT_ROOT / "README.md").read_text(encoding="utf-8")
    assert facts.MARKER.search(readme)


def test_a_ukrainian_marker_writes_thousands_with_a_no_break_space() -> None:
    text = "Маємо <!--fact:sources:uk-->1,000<!--/fact--> джерел."
    known = {"sources": 1159}
    assert facts.stale_markers(text, known) == ["sources: shown 1,000, is 1\u00a0159"]
    assert facts.update_markers(text, known) == "Маємо <!--fact:sources:uk-->1\u00a0159<!--/fact--> джерел."
    assert facts.render(3.2, uk=True) == "3,2" and facts.render(3.2) == "3.2"


def test_the_round_counts_add_up_and_name_the_hourly_lists() -> None:
    current = facts.compute()
    assert current["round_minutes"] == 15
    assert current["round_sources"] + current["round_slower"] == current["sources_without_key"]
    assert current["round_hourly_lists"] == 7  # the six big Prozorro.Sale lists and TED (min_check_seconds)
    assert current["round_six_hour_lists"] == 2  # the milk shelves of Silpo and Megamarket
    # The READMEs name these three groups as all that wait: a source with another wait needs its own words there.
    waits = ("round_hourly_lists", "round_six_hour_lists", "round_host_paced")
    assert sum(current[name] for name in waits) == current["round_slower"]
