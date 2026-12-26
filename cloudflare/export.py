"""Snapshot the running OpenUA API into static files for the Cloudflare copy.

The Worker serves fresh rows that `openua push` keeps in D1 (see README.md); these files are the
fallback it serves for anything not pushed yet, and the portal itself.

Reads only the local API (default http://127.0.0.1:8790) and web/; writes cloudflare/dist/:
  dist/            the portal (a copy of web/) plus cloudflare/public/ (t.js, admin/)
  dist/api/...     every API answer the portal reads, as .json files
  dist/_c/...      the copilot's tool data, already in Kyiv time and clipped, so the Worker
                   passes text through instead of parsing big JSON (free-plan CPU budget)
The rows are rendered by openua.online, the same code the pusher uses; the key -> file mapping
below must match staticPath() in src/live.js.

Usage: .venv/bin/python cloudflare/export.py [--api URL] [--workers N]
"""

from __future__ import annotations

import argparse
import datetime as dt
import shutil
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
REPO = HERE.parent
sys.path.insert(0, str(REPO))

from openua.apidocs import ONLINE_COPY_PATHS, render_reference  # noqa: E402
from openua.online import HttpReader, Row, dump, render_site, source_row  # noqa: E402

DIST = HERE / "dist"

# Row key (prefix) -> {row field: file path with {id}}. Mirrors staticPath() in src/live.js.
FILES: dict[str, dict[str, str]] = {
    "stats": {"body": "api/stats.json", "copilot": "_c/stats.txt"},
    "hubs": {"body": "api/hubs.json"},
    "sources": {"body": "api/sources.brief.json"},
    "checks": {"body": "api/checks.json"},
    "hub": {"body": "api/hubs/{id}.json"},
    "view": {"body": "api/views/{id}.json", "copilot": "_c/view/{id}.txt"},
    "source": {"body": "api/sources/{id}.json", "preview": "api/sources/{id}/preview.json",
               "copilot": "_c/source/{id}.txt", "records": "_c/records/{id}.json"},
    "c:views_index": {"body": "_c/views_index.txt"},
    "c:sources": {"body": "_c/sources.ndjson"},
    "c:digest": {"body": "_c/digest.txt"},
    "c:meta": {"body": "_c/meta.json"},
}


def write_text(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def write_row(row: Row) -> None:
    prefix, _, ident = row.key.partition(":")
    files = FILES.get(row.key) or FILES[prefix]
    texts = row.texts()
    for field, template in files.items():
        if field in texts:
            write_text(DIST / template.format(id=ident), texts[field])


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--api", default="http://127.0.0.1:8790")
    parser.add_argument("--workers", type=int, default=8)
    args = parser.parse_args()
    reader = HttpReader(args.api)
    started = time.monotonic()

    if DIST.exists():
        shutil.rmtree(DIST)
    shutil.copytree(REPO / "web", DIST)
    # Cloudflare-only files on top: the analytics script (/t.js) and the owner's dashboard (/admin/).
    shutil.copytree(HERE / "public", DIST, dirs_exist_ok=True)
    # /api/docs: a reference of the GET routes this copy really serves, with no outside files.
    write_text(DIST / "api" / "docs.html", render_reference(
        reader.get("/api/openapi.json"), only=ONLINE_COPY_PATHS, openapi_link=False,
        note="This is the online copy: the pages and their latest data. SQL, search and MCP need the full install."))

    snapshot_at = dt.datetime.now(dt.UTC).replace(microsecond=0).isoformat().replace("+00:00", "Z")
    site = render_site(reader, {"snapshot_at": snapshot_at})
    for row in site.rows:
        write_row(row)
    write_text(DIST / "api" / "sources.json", dump(site.sources))  # the full list, for API users

    failures: list[str] = []
    ids = [s["id"] for s in site.sources]
    with ThreadPoolExecutor(max_workers=args.workers) as pool:
        for source_id, error in zip(ids, pool.map(lambda sid: _safe(lambda: write_row(source_row(reader, sid))), ids)):
            if error:
                failures.append(f"{source_id}: {error}")

    files = sum(1 for p in DIST.rglob("*") if p.is_file())
    size = sum(p.stat().st_size for p in DIST.rglob("*") if p.is_file())
    pages = sum(1 for r in site.rows if r.key.startswith("view:"))
    topics = sum(1 for r in site.rows if r.key.startswith("hub:"))
    print(f"snapshot {snapshot_at}: {topics} topics, {pages} pages, {len(ids)} sources, "
          f"{files} files, {size / 1e6:.1f} MB in {time.monotonic() - started:.0f}s")
    for line in failures[:20]:
        print("  failed", line)
    return 1 if len(failures) > len(ids) // 20 else 0


def _safe(fn: Any) -> str | None:
    try:
        fn()
        return None
    except Exception as exc:  # noqa: BLE001 — one bad source must not sink the snapshot
        return str(exc)


if __name__ == "__main__":
    raise SystemExit(main())
