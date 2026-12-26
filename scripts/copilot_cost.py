"""How big the copilot's cached prompt is, before and after the compact map, and how well search works.

Usage:  .venv/bin/python scripts/copilot_cost.py [--pin]

Offline: reads catalog/ and views/ from the repository, no engine, no API call. Tokens are a local
estimate (characters / 3.2, for Cyrillic-heavy text); the real tokenizer counts somewhat more.
Prints the size of the system prompt's parts, the cold-question cost of the cached part at the
model's prices, and how many of the 30 questions in tests/fixtures/copilot_questions.json find their
page (top 3) or source (top 5). --pin rewrites that fixture's `orders` (the exact top results both
search implementations must agree on) after a deliberate change to the words or weights.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))

from openua import copilot, search  # noqa: E402
from openua.copilot_map import (  # noqa: E402
    category_counts,
    compact_map,
    estimate_tokens,
    full_source_list,
    sources_from_files,
    topics_from_files,
)

FIXTURE = REPO / "tests" / "fixtures" / "copilot_questions.json"
CACHE_WRITE_PER_MTOK = 5.0  # claude-opus-5-5: writing the cache, USD per million tokens (cloudflare/src/cost.js)
PINNED = 8  # questions from the fixture whose exact rankings are pinned, plus a few hand-picked ones
EXTRA = ["бензин", "зарплата IT", "petrol prices by region", "Києві тривоги"]


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--pin", action="store_true", help="rewrite the fixture's exact rankings")
    args = parser.parse_args()

    topics = topics_from_files(REPO / "views")
    sources = sources_from_files(REPO / "catalog")
    rules = copilot.SYSTEM_PROMPT
    tools = json.dumps(copilot.TOOLS, ensure_ascii=False)
    before = full_source_list(sources)
    after = compact_map(topics, category_counts(sources))
    print(f"{len(sources)} sources, {len(topics)} topics, {sum(len(t['pages']) for t in topics)} pages")
    print(f"{'part':<28}{'chars':>9}{'~tokens':>9}")
    for name, text in [("instructions", rules), ("tool definitions", tools), ("source list (before)", before),
                       ("compact map (after)", after)]:
        print(f"{name:<28}{len(text):>9}{estimate_tokens(text):>9}")
    cached_before = estimate_tokens(rules + tools + before)
    cached_after = estimate_tokens(rules + tools + after)
    print(f"cached prompt: ~{cached_before} -> ~{cached_after} tokens "
          f"({100 * (1 - cached_after / cached_before):.0f}% smaller); writing it cold: "
          f"${cached_before * CACHE_WRITE_PER_MTOK / 1e6:.3f} -> ${cached_after * CACHE_WRITE_PER_MTOK / 1e6:.3f} per model call")

    cases = json.loads(FIXTURE.read_text(encoding="utf-8"))
    source_docs = search.index([search.source_doc(s) for s in sources], search.SOURCE_FIELDS)
    page_docs = search.index(search.page_docs(topics), search.PAGE_FIELDS)
    hits = 0
    for kind, docs, top in (("pages", page_docs, 3), ("sources", source_docs, 5)):
        for case in cases[kind]:
            found = [d["id"] for d in search.rank(docs, case["q"])[:top]]
            ok = bool(set(found) & set(case["expect"]))
            hits += ok
            print(f"  {'ok ' if ok else 'MISS'} {kind[:-1]:<7}{case['q'][:52]:<54}{found[0] if found else '-'}")
    total = len(cases["pages"]) + len(cases["sources"])
    print(f"search: {hits}/{total} questions find their page (top 3) or source (top 5)")

    if args.pin:
        questions = [c["q"] for c in cases["pages"][: PINNED // 2] + cases["sources"][: PINNED // 2]] + EXTRA
        cases["orders"] = [{"q": q, "pages": [d["id"] for d in search.rank(page_docs, q)[:3]],
                            "sources": [d["id"] for d in search.rank(source_docs, q)[:5]]} for q in questions]
        FIXTURE.write_text(json.dumps(cases, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
        print(f"pinned {len(questions)} rankings in {FIXTURE.relative_to(REPO)}")
    return 0 if hits == total else 1


if __name__ == "__main__":
    raise SystemExit(main())
