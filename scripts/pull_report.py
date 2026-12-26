"""Summarise the state of every source from a running OpenUA server.

    .venv/bin/python scripts/pull_report.py                 # table per category + failures by cause
    .venv/bin/python scripts/pull_report.py --wait 5400      # poll until the first full pull settles
    .venv/bin/python scripts/pull_report.py --json out.json  # also write the raw summary

"Settled" means every fetchable source has been attempted at least once and nothing is running.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import time
import urllib.request
from collections import Counter, defaultdict

API = "http://127.0.0.1:8790"
POLL_SECONDS = 60


def get(path: str, attempts: int = 10) -> object:
    """GET JSON from the API, riding out a server restart (up to ~5 minutes)."""
    for attempt in range(attempts):
        try:
            with urllib.request.urlopen(API + path, timeout=120) as response:
                return json.loads(response.read())
        except (OSError, ValueError):
            if attempt == attempts - 1:
                raise
            time.sleep(30)
    raise RuntimeError("unreachable")


def cause(error: str) -> str:
    """Bucket an error message into a short cause label."""
    text = error or ""
    for label, pattern in [
        ("HTTP 429 rate limit", r"HTTP 429|Too Many"),
        ("HTTP 403 forbidden / geo", r"HTTP 403"),
        ("HTTP 404 moved", r"HTTP 404"),
        ("HTTP 5xx upstream error", r"HTTP 5\d\d"),
        ("connection failed / timeout", r"ConnectError|ConnectTimeout|ReadTimeout|TimeoutError|RemoteProtocolError|timed out"),
        ("not JSON / parse error", r"not JSON|could not be parsed|JSONDecode|cannot open xlsx|zip"),
        ("needs key", r"needs environment variable|MissingSecret"),
        ("MCP", r"MCP"),
    ]:
        if re.search(pattern, text, re.I):
            return label
    return "other"


def summarise() -> dict:
    sources = get("/api/sources")
    stats = get("/api/stats")
    per_cat: dict[str, Counter] = defaultdict(Counter)
    failures: dict[str, list[str]] = defaultdict(list)
    for s in sources:
        cat = per_cat[s["category"]]
        cat["sources"] += 1
        cat["fetchable"] += int(s["fetchable"])
        state = s["state"]
        status = state["last_status"] or ("not fetchable" if not s["fetchable"] else "pending")
        cat[status] += 1
        cat["records"] += state["total_records"] or 0
        if status == "error":
            failures[cause(state["last_error"] or "")].append(s["id"])
    return {"stats": stats, "per_category": {k: dict(v) for k, v in sorted(per_cat.items())}, "failures": {k: sorted(v) for k, v in failures.items()}}


def settled(summary: dict) -> bool:
    pending = sum(v.get("pending", 0) for v in summary["per_category"].values())
    return pending == 0 and not summary["stats"]["scheduler"]["running"]


def render(summary: dict) -> str:
    rows = summary["per_category"]
    lines = [f"{'category':<14} {'sources':>7} {'fetchable':>9} {'ok':>5} {'empty':>5} {'error':>5} {'pending':>7} {'records':>11}"]
    total = Counter()
    for name, c in rows.items():
        lines.append(f"{name:<14} {c.get('sources', 0):>7} {c.get('fetchable', 0):>9} {c.get('ok', 0):>5} {c.get('empty', 0):>5} {c.get('error', 0):>5} {c.get('pending', 0):>7} {c.get('records', 0):>11,}")
        total.update(c)
    lines.append(f"{'TOTAL':<14} {total['sources']:>7} {total['fetchable']:>9} {total['ok']:>5} {total['empty']:>5} {total['error']:>5} {total['pending']:>7} {total['records']:>11,}")
    lines.append("")
    for label, ids in sorted(summary["failures"].items(), key=lambda kv: -len(kv[1])):
        lines.append(f"{label}: {len(ids)} — {', '.join(ids[:12])}{' …' if len(ids) > 12 else ''}")
    lake = summary["stats"]["lake"]
    lines.append(f"\nlake: {lake['records']:,} records, db {lake['db_bytes'] / 1e6:,.0f} MB, snapshots {lake['snapshot_bytes'] / 1e6:,.0f} MB, {lake['fetches']:,} fetches")
    return "\n".join(lines)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--wait", type=int, default=0, help="seconds to wait for the first full pull to settle")
    parser.add_argument("--json", help="write the summary as JSON to this path")
    args = parser.parse_args()
    deadline = time.monotonic() + args.wait
    summary = summarise()
    while args.wait and not settled(summary) and time.monotonic() < deadline:
        pending = sum(v.get("pending", 0) for v in summary["per_category"].values())
        print(f"{time.strftime('%H:%M:%S')} pending {pending}, running {len(summary['stats']['scheduler']['running'])}, records {summary['stats']['lake']['records']:,}", flush=True)
        time.sleep(POLL_SECONDS)
        summary = summarise()
    print(render(summary))
    if args.json:
        with open(args.json, "w", encoding="utf-8") as handle:
            json.dump(summary, handle, ensure_ascii=False, indent=2)
    return 0 if settled(summary) else 1


if __name__ == "__main__":
    sys.exit(main())
