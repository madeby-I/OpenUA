"""How alive the topic pages are: for every topic, how many pages and blocks show data.

Usage:  .venv/bin/python scripts/check_pages.py [--api http://127.0.0.1:8790] [--json out.json] [--min-views 2]

Reads the running API only (GET /api/hubs and /api/views/<id>). A block is alive when it has at least
one row; a page is alive when at least half of its blocks are. Exit code 1 when a topic has fewer
alive pages than --min-views (default 1; the bundled demo passes it).
"""

from __future__ import annotations

import argparse
import json
import sys
from typing import Any

import httpx


def page_state(view: dict[str, Any]) -> tuple[int, int]:
    """(blocks with rows, blocks) for one rendered page."""
    blocks = view.get("blocks") or []
    return sum(1 for b in blocks if b.get("rows")), len(blocks)


def is_alive(alive_blocks: int, blocks: int) -> bool:
    return blocks > 0 and alive_blocks * 2 >= blocks


def survey(client: httpx.Client) -> list[dict[str, Any]]:
    topics = []
    for hub in client.get("/api/hubs").raise_for_status().json():
        pages = []
        tiles = client.get(f"/api/hubs/{hub['id']}").raise_for_status().json().get("tiles", [])
        for view_id in [tile["id"] for tile in tiles]:
            alive, total = page_state(client.get(f"/api/views/{view_id}").raise_for_status().json())
            pages.append({"id": view_id, "blocks": total, "alive_blocks": alive, "alive": is_alive(alive, total)})
        topics.append({"id": hub["id"], "pages": pages, "alive_pages": sum(p["alive"] for p in pages)})
    return topics


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--api", default="http://127.0.0.1:8790")
    parser.add_argument("--json", help="also write the survey to this file")
    parser.add_argument("--min-views", type=int, default=1, help="alive pages each topic needs")
    args = parser.parse_args(argv)
    with httpx.Client(base_url=args.api, timeout=60) as client:
        topics = survey(client)
    weak = []
    for topic in topics:
        pages = topic["pages"]
        blocks = sum(p["blocks"] for p in pages)
        alive_blocks = sum(p["alive_blocks"] for p in pages)
        print(f"{topic['id']:<12} pages {topic['alive_pages']}/{len(pages)} alive · blocks {alive_blocks}/{blocks} with data")
        if topic["alive_pages"] < min(args.min_views, len(pages)):
            weak.append(topic["id"])
    alive = sum(t["alive_pages"] for t in topics)
    print(f"{alive} of {sum(len(t['pages']) for t in topics)} pages alive")
    if args.json:
        with open(args.json, "w", encoding="utf-8") as handle:
            json.dump(topics, handle, indent=1)
    if weak:
        print(f"topics with fewer than {args.min_views} alive pages: {', '.join(weak)}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
