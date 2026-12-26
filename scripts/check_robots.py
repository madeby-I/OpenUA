"""Read robots.txt once for every host in the catalog and report which sources it disallows.

Polite by design: one request per host, OpenUA's normal User-Agent, a 10 s timeout, at most 8 hosts at
a time. Writes docs/robots-report.json. A source that *crawls* (an html recipe, or an unofficial endpoint)
and is disallowed must be off in catalog/policy.json (reason "robots"); tests/test_policy_catalog.py
checks that. Official APIs and open-data portals are not crawling: their result is recorded, not enforced.

Run:  .venv/bin/python scripts/check_robots.py
"""

from __future__ import annotations

import asyncio
import datetime as dt
import json
import sys
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import httpx

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from openua.catalog import Catalog, Source  # noqa: E402
from openua.config import DEFAULT_USER_AGENT  # noqa: E402
from openua.http import make_ssl_context  # noqa: E402
from openua.robots import Robots, from_response, product_token, robots_url  # noqa: E402

REPORT = ROOT / "docs" / "robots-report.json"
TIMEOUT_SECONDS = 10.0
MAX_HOSTS_AT_ONCE = 8


def source_url(source: Source) -> str:
    recipe = source.recipe
    if recipe.kind == "ckan":
        base = (recipe.ckan.get("base_url") or "https://data.gov.ua").rstrip("/")
        return f"{base}/api/3/action/package_show"
    return recipe.url


def host_class(source: Source, licence: str) -> str:
    """Crawling or not: html pages and unofficial endpoints crawl; official APIs and portals do not."""
    if source.recipe.kind == "html":
        return "web page"
    if source.recipe.kind == "ckan":
        return "open-data portal"
    if licence == "unofficial":
        return "unofficial endpoint"
    return "official API"


def crawls(kind: str) -> bool:
    return kind in {"web page", "unofficial endpoint"}


async def read_robots(client: httpx.AsyncClient, url: str, slots: asyncio.Semaphore) -> tuple[Robots, str]:
    async with slots:
        try:
            response = await client.get(robots_url(url))
            return from_response(response.status_code, response.text), str(response.status_code)
        except httpx.HTTPError as exc:
            return Robots(deny_all=True, status=f"unreachable ({type(exc).__name__})"), type(exc).__name__


async def scan(catalog: Catalog) -> dict[str, Any]:
    by_host: dict[str, list[Source]] = {}
    for source in catalog:
        url = source_url(source)
        if urlsplit(url).scheme in {"http", "https"}:
            by_host.setdefault(robots_url(url), []).append(source)
    slots = asyncio.Semaphore(MAX_HOSTS_AT_ONCE)
    headers = {"User-Agent": DEFAULT_USER_AGENT}
    async with httpx.AsyncClient(timeout=TIMEOUT_SECONDS, headers=headers, verify=make_ssl_context(), follow_redirects=True) as client:
        results = await asyncio.gather(*(read_robots(client, key, slots) for key in by_host))
    token = product_token(DEFAULT_USER_AGENT)
    hosts: dict[str, Any] = {}
    disallowed: list[dict[str, Any]] = []
    for (key, sources), (robots, status) in zip(by_host.items(), results):
        host = urlsplit(key).netloc
        hosts[host] = {"robots": robots.status if robots.status != "ok" else "ok", "http": status, "sources": len(sources)}
        for source in sources:
            url = source_url(source)
            if robots.allowed(token, url):
                continue
            kind = host_class(source, catalog.verdict(source).licence)
            disallowed.append({"id": source.id, "host": host, "path": urlsplit(url).path or "/", "class": kind,
                               "crawls": crawls(kind), "robots": robots.status})
    return {
        "generated_at": dt.datetime.now(dt.UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "robots_token": product_token(DEFAULT_USER_AGENT),  # what robots.txt rules are matched against
        "hosts": dict(sorted(hosts.items())),
        "disallowed": sorted(disallowed, key=lambda d: d["id"]),
    }


def summary(report: dict[str, Any], catalog: Catalog) -> list[str]:
    classes: dict[str, dict[str, int]] = {}
    blocked = {d["id"] for d in report["disallowed"]}
    for source in catalog:
        if urlsplit(source_url(source)).scheme not in {"http", "https"}:
            continue
        kind = host_class(source, catalog.verdict(source).licence)
        row = classes.setdefault(kind, {"sources": 0, "disallowed": 0})
        row["sources"] += 1
        row["disallowed"] += source.id in blocked
    lines = [f"{len(report['hosts'])} hosts, {len(report['disallowed'])} sources disallowed"]
    lines += [f"  {kind:<20} {row['sources']:>4} sources, {row['disallowed']:>3} disallowed" for kind, row in sorted(classes.items())]
    must_be_off = [d["id"] for d in report["disallowed"] if d["crawls"] and catalog.policy.off_reason(d["id"]) is None]
    if must_be_off:
        lines.append("crawling sources disallowed but not off in policy.json: " + ", ".join(must_be_off))
    return lines


def main() -> int:
    catalog = Catalog.load(ROOT / "catalog")
    report = asyncio.run(scan(catalog))
    REPORT.write_text(json.dumps(report, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    for line in summary(report, catalog):
        print(line)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
