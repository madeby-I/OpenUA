"""Every number the docs state about OpenUA, computed from the repository, into docs/facts.json.

Usage:  .venv/bin/python scripts/facts.py           # recompute docs/facts.json and the numbers in the docs
        .venv/bin/python scripts/facts.py --check   # exit 1 when a doc or facts.json is out of date

In Markdown a number is written as <!--fact:name-->1,152<!--/fact-->: the comment is invisible on
GitHub, and this script (and tests/test_facts.py) keep the number between the two in step with the
repository. Nothing here reads a running server or the network.
"""

from __future__ import annotations

import argparse
import json
import logging
import re
import shutil
import sys
import tempfile
from collections import Counter
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from typing import get_args  # noqa: E402

from openua.catalog import Catalog, RecipeKind  # noqa: E402
from openua.demo import Manifest, install  # noqa: E402
from openua.views import load_hubs  # noqa: E402

FACTS = ROOT / "docs" / "facts.json"
DOCS = ["README.md", "README.uk.md", "docs/*.md", "demo/README.md", "CHANGELOG.md"]
# <!--fact:name:uk--> writes the number the Ukrainian way, with a no-break space between thousands: 1 159.
MARKER = re.compile(r"<!--fact:([a-z_]+)(:uk)?-->(.*?)<!--/fact-->")
LIVE_CHECK_SECONDS = 900  # the live site's OPENUA_CHECK_SECONDS: the "every 15 minutes" of the docs


def catalog_facts(catalog: Catalog) -> dict[str, Any]:
    verdicts = [catalog.verdict(s) for s in catalog]
    off = Counter(v.off for v in verdicts if v.off)
    licences = Counter(v.licence for v in verdicts)
    keyed = [s for s in catalog if s.auth.env]
    return {
        "sources": len(catalog),
        "categories": len(catalog.categories()),
        "sources_without_key": sum(1 for s in catalog if catalog.fetchability(s)[0] and not s.auth.env),
        "keyed_sources": len(keyed),
        "key_variables": len({s.auth.env for s in keyed}),
        "recipe_kinds": len(get_args(RecipeKind)),
        "off_sources": sum(off.values()),
        "off_personal": off.get("personal", 0),
        "off_robots": off.get("robots", 0),
        "off_refused": off.get("refused", 0),
        "off_wartime": off.get("wartime", 0),
        "masked_sources": sum(1 for v in verdicts if v.masks and v.shown),
        "licence_open": licences.get("open", 0),
        "licence_public": licences.get("public", 0),
        "licence_noncommercial": licences.get("noncommercial", 0),
        "licence_unofficial": licences.get("unofficial", 0),
    }


def code_facts() -> dict[str, Any]:
    """Settings the docs quote, read from the code so a change there shows up as a stale doc."""
    from openua import config, copilot, lake, push, scheduler, views

    return {
        "per_host_pulls": scheduler.PER_HOST_SOURCES,
        "fetch_concurrency": config.DEFAULT_FETCH_CONCURRENCY,
        "scheduler_tick_seconds": scheduler.TICK_SECONDS,
        "max_backoff_days": scheduler.MAX_BACKOFF_SECONDS // 86_400,
        "snapshot_keep": config.DEFAULT_SNAPSHOT_KEEP,
        "query_timeout_seconds": int(lake.QUERY_TIMEOUT_SECONDS),
        "page_cache_seconds": views.CACHE_SECONDS,
        "push_minutes": push.DEFAULT_INTERVAL_SECONDS // 60,
        "push_daily_rows": push.DEFAULT_DAILY_ROWS,
        "copilot_tool_rounds": copilot.MAX_TOOL_ROUNDS,
        "default_port": config.DEFAULT_PORT,
    }


def round_facts(catalog: Catalog) -> dict[str, Any]:
    """How many sources a round of the live site's length reaches by the catalog's own rules.

    Before any answer is known: a publisher that refuses, answers "too many requests" or sends a big file that
    cannot say whether it changed is asked less often still, so a real round reaches somewhat fewer."""
    from openua.checks import HOST_MIN_CHECK, check_interval
    from openua.scheduler import primary_host

    asked = [s for s in catalog if catalog.fetchability(s)[0] and not s.auth.env]
    every = LIVE_CHECK_SECONDS

    def interval(source: Any) -> int:
        return max(check_interval(source.refresh_seconds, every, None, primary_host(source), 0),
                   source.min_check_seconds)

    slower = [s for s in asked if interval(s) > every]
    return {
        "round_minutes": every // 60,
        "round_sources": len(asked) - len(slower),
        "round_slower": len(slower),
        "round_hourly_lists": sum(1 for s in slower if s.min_check_seconds == 3600),
        "round_six_hour_lists": sum(1 for s in slower if s.min_check_seconds == 6 * 3600),
        "round_host_paced": sum(1 for s in slower if not s.min_check_seconds and primary_host(s) in HOST_MIN_CHECK),
    }


def view_facts() -> dict[str, Any]:
    hubs = load_hubs(ROOT / "views")
    return {"topics": len(hubs), "pages": sum(len(h.views) for h in hubs)}


def demo_facts(catalog: Catalog) -> dict[str, Any]:
    demo_dir = ROOT / "demo"
    manifest = Manifest.load(demo_dir)
    raw = json.loads((demo_dir / "manifest.json").read_text(encoding="utf-8"))
    size = sum(p.stat().st_size for p in demo_dir.rglob("*") if p.is_file())
    alive, total = demo_pages_alive(catalog)
    return {
        "demo_date": manifest.data_as_of,
        "demo_sources": len(manifest.sources),
        "demo_records": sum(s["rows"] for s in manifest.sources.values()),
        "demo_mb": round(size / 1e6, 1),
        "demo_translations": raw.get("translations", 0),
        "demo_pages_alive": alive,
        "demo_pages": total,
    }


def demo_pages_alive(catalog: Catalog) -> tuple[int, int]:
    """Pages of the demo where at least half the blocks show data (rendered in this process)."""
    from openua.lake import Lake
    from openua.views import ViewService

    log = logging.getLogger("openua")
    level = log.level
    log.setLevel(logging.ERROR)  # blocks over sources the demo lacks are expected
    scratch = Path(tempfile.mkdtemp(prefix="openua-facts-"))
    try:
        install(ROOT / "demo", scratch / "data", catalog)
        lake = Lake(scratch / "data" / "lake.duckdb", scratch / "data" / "snapshots", policy=catalog.policy)
        try:
            lake.refresh_public()
            views = ViewService(ROOT / "views", lake, lambda: catalog, cache_seconds=0)
            alive = shown = 0
            for view_id in views.all_view_ids():
                try:
                    blocks = views.view(view_id).get("blocks") or []
                except KeyError:  # a page built only on switched-off sources is not on the site at all
                    continue
                shown += 1
                alive += bool(blocks) and 2 * sum(1 for b in blocks if b.get("rows")) >= len(blocks)
            return alive, shown
        finally:
            lake.close()
    finally:
        log.setLevel(level)
        shutil.rmtree(scratch, ignore_errors=True)


def compute() -> dict[str, Any]:
    catalog = Catalog.load(ROOT / "catalog")
    return {**catalog_facts(catalog), **round_facts(catalog), **code_facts(), **view_facts(), **demo_facts(catalog)}


def render(value: Any, uk: bool = False) -> str:
    if isinstance(value, bool):
        return str(value).lower()
    if isinstance(value, int):
        return f"{value:,}".replace(",", "\u00a0") if uk else f"{value:,}"
    if isinstance(value, float) and uk:
        return str(value).replace(".", ",")
    return str(value)


def doc_files() -> list[Path]:
    return sorted({p for pattern in DOCS for p in ROOT.glob(pattern) if p.is_file()})


def stale_markers(text: str, facts: dict[str, Any]) -> list[str]:
    """'name: shown X, is Y' for every marker whose number is out of date or unknown."""
    problems = []
    for match in MARKER.finditer(text):
        name, uk, shown = match.group(1), bool(match.group(2)), match.group(3)
        if name not in facts:
            problems.append(f"{name}: no such fact")
        elif shown != render(facts[name], uk):
            problems.append(f"{name}: shown {shown}, is {render(facts[name], uk)}")
    return problems


def update_markers(text: str, facts: dict[str, Any]) -> str:
    def fresh(m: re.Match[str]) -> str:
        name, suffix, shown = m.group(1), m.group(2) or "", m.group(3)
        value = render(facts[name], bool(suffix)) if name in facts else shown
        return f"<!--fact:{name}{suffix}-->{value}<!--/fact-->"

    return MARKER.sub(fresh, text)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--check", action="store_true", help="report what is out of date, change nothing")
    args = parser.parse_args(argv)
    facts = compute()
    payload = json.dumps(facts, ensure_ascii=False, indent=1) + "\n"
    problems = []
    if not FACTS.is_file() or FACTS.read_text(encoding="utf-8") != payload:
        problems.append(f"{FACTS.relative_to(ROOT)} is out of date")
    for path in doc_files():
        text = path.read_text(encoding="utf-8")
        problems += [f"{path.relative_to(ROOT)}: {p}" for p in stale_markers(text, facts)]
        if not args.check and (updated := update_markers(text, facts)) != text:
            path.write_text(updated, encoding="utf-8")
    if args.check:
        print("\n".join(problems) or "facts and docs are up to date")
        return 1 if problems else 0
    FACTS.write_text(payload, encoding="utf-8")
    print(f"{FACTS.relative_to(ROOT)}: {len(facts)} facts; {len(problems)} out-of-date items brought up to date")
    return 0


if __name__ == "__main__":
    sys.exit(main())
