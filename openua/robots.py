"""robots.txt, read the way RFC 9309 says, for the sources that crawl web pages.

Official APIs and open-data portals are not crawling; ``html`` recipes are, and they honour the host's
robots.txt before every pull (one cached read per host per day). ``scripts/check_robots.py`` uses the
same rules for the whole catalog.

RFC 9309 in short: the group for our product token wins over ``*``; within a group the longest
matching rule wins and ``Allow`` wins a tie; ``*`` matches anything and ``$`` ends a path. A missing
robots.txt (4xx) allows everything; an unreachable one (5xx, network error) disallows everything.
"""

from __future__ import annotations

import asyncio
import logging
import re
import time
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import urlsplit

log = logging.getLogger("openua.robots")

ALLOW_TTL_SECONDS = 86_400
ERROR_TTL_SECONDS = 3_600
MAX_ROBOTS_BYTES = 512 * 1024  # RFC 9309: at least 500 KiB must be parsed


def product_token(user_agent: str) -> str:
    """'OpenUA/0.1 (+https://…)' -> 'openua'."""
    return re.split(r"[/\s]", user_agent.strip(), maxsplit=1)[0].lower() or "*"


def _rule_regex(path: str) -> re.Pattern[str]:
    anchored = path.endswith("$")
    body = re.escape(path[:-1] if anchored else path).replace(r"\*", ".*")
    return re.compile(body + ("$" if anchored else ""))


@dataclass(frozen=True)
class Robots:
    """Parsed rules for one host (``allow_all`` / ``deny_all`` for missing or unreachable files)."""

    groups: dict[str, list[tuple[bool, str]]] = field(default_factory=dict)
    allow_all: bool = False
    deny_all: bool = False
    status: str = "ok"

    @classmethod
    def parse(cls, text: str) -> Robots:
        groups: dict[str, list[tuple[bool, str]]] = {}
        agents: list[str] = []
        in_rules = False
        for raw in text[:MAX_ROBOTS_BYTES].splitlines():
            line = raw.split("#", 1)[0].strip()
            if ":" not in line:
                continue
            name, _, value = line.partition(":")
            name, value = name.strip().lower(), value.strip()
            if name == "user-agent":
                if in_rules:
                    agents, in_rules = [], False
                agents.append(value.lower())
                for agent in agents:
                    groups.setdefault(agent, [])
            elif name in {"allow", "disallow"} and agents:
                in_rules = True
                if value:  # an empty Disallow allows everything
                    for agent in agents:
                        groups[agent].append((name == "allow", value))
        return cls(groups=groups)

    def rules_for(self, token: str) -> list[tuple[bool, str]]:
        for agent, rules in self.groups.items():
            if agent != "*" and agent == token:
                return rules
        return self.groups.get("*", [])

    def allowed(self, token: str, url: str) -> bool:
        if self.allow_all:
            return True
        if self.deny_all:
            return False
        parts = urlsplit(url)
        target = (parts.path or "/") + (f"?{parts.query}" if parts.query else "")
        best: tuple[int, bool] = (-1, True)
        for allow, path in self.rules_for(token):
            if _rule_regex(path).match(target):
                length = len(path)
                if length > best[0] or (length == best[0] and allow):
                    best = (length, allow)
        return best[1]


def from_response(status: int, text: str) -> Robots:
    if 200 <= status < 300:
        return Robots.parse(text)
    if 400 <= status < 500:
        return Robots(allow_all=True, status=f"none ({status})")
    return Robots(deny_all=True, status=f"unreachable ({status})")


def robots_url(url: str) -> str:
    parts = urlsplit(url)
    return f"{parts.scheme or 'https'}://{parts.netloc}/robots.txt"


class RobotsDenied(RuntimeError):
    """The host's robots.txt does not let OpenUA fetch this URL."""


class RobotsCache:
    """One robots.txt read per host, kept for a day (an hour after an error)."""

    def __init__(self) -> None:
        self._cache: dict[str, tuple[float, Robots]] = {}
        self._locks: dict[str, asyncio.Lock] = {}

    async def get(self, http: Any, url: str) -> Robots:
        key = robots_url(url)
        lock = self._locks.setdefault(key, asyncio.Lock())
        async with lock:
            hit = self._cache.get(key)
            if hit and hit[0] > time.monotonic():
                return hit[1]
            try:
                response = await http.get(key, lookup=True)
                robots = from_response(response.status, response.text())
            except Exception as exc:  # noqa: BLE001 — any failure: RFC 9309 says assume complete disallow
                log.warning("robots.txt %s unreachable (%s): treating the host as disallowed for now", key, exc)
                robots = Robots(deny_all=True, status=f"unreachable ({type(exc).__name__})")
            ttl = ERROR_TTL_SECONDS if robots.deny_all and robots.status.startswith("unreachable") else ALLOW_TTL_SECONDS
            self._cache[key] = (time.monotonic() + ttl, robots)
            return robots

    async def ensure_allowed(self, http: Any, url: str, user_agent: str, source_id: str = "") -> None:
        robots = await self.get(http, url)
        if not robots.allowed(product_token(user_agent), url):
            log.warning("%s: robots.txt of %s does not allow %s — not fetched", source_id or "?", urlsplit(url).netloc, url)
            raise RobotsDenied(f"robots.txt of {urlsplit(url).netloc} does not allow this page ({robots.status})")
