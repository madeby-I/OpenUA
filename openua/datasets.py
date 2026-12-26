"""When did each dataset of an open-data portal last change? One request for all of them.

data.gov.ua carries over a hundred OpenUA datasets and challenges clients that ask more than about 25 times
a minute. Its search answers for many datasets at once, so a round of checks costs it two small requests.
"""

from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import Iterable
from typing import Any

import orjson

log = logging.getLogger("openua.datasets")

ANSWER_TTL_SECONDS = 240.0
IDS_PER_REQUEST = 70  # keeps the address under 8 KB


class DatasetIndex:
    def __init__(self) -> None:
        self._watched: dict[str, set[str]] = {}
        self._answers: dict[str, tuple[float, dict[str, str]]] = {}
        self._locks: dict[str, asyncio.Lock] = {}

    def watch(self, base: str, packages: Iterable[str]) -> None:
        """Name the datasets to ask about. Nothing is asked for a portal with fewer than two."""
        self._watched.setdefault(base.rstrip("/"), set()).update(p for p in packages if p)

    async def modified(self, http: Any, base: str, package: str) -> str:
        """The dataset's last change, to the second; empty when the portal's search does not list it."""
        base = base.rstrip("/")
        watched = self._watched.get(base, set())
        if package not in watched or len(watched) < 2:
            return ""
        async with self._locks.setdefault(base, asyncio.Lock()):
            at, answer = self._answers.get(base, (0.0, {}))
            if not at or time.monotonic() - at > ANSWER_TTL_SECONDS:
                answer = await self._ask(http, base, sorted(watched))
                self._answers[base] = (time.monotonic(), answer)
        return answer.get(package, "")

    async def _ask(self, http: Any, base: str, packages: list[str]) -> dict[str, str]:
        found: dict[str, str] = {}
        for start in range(0, len(packages), IDS_PER_REQUEST):
            ids = " OR ".join(f'"{p}"' for p in packages[start : start + IDS_PER_REQUEST])
            params = {"q": f"id:({ids}) OR name:({ids})", "rows": 2 * IDS_PER_REQUEST, "fl": "id,name,metadata_modified"}
            try:
                response = await http.get(f"{base}/api/3/action/package_search", params=params, lookup=True)
                rows = orjson.loads(response.content)["result"]["results"] if response.status == 200 else []
            except Exception as exc:  # noqa: BLE001 — without the index every dataset is simply asked by itself
                log.info("%s: no list of changes (%s)", base, type(exc).__name__)
                return found
            for row in rows:
                changed = change_time(row)
                found.update({str(row.get(k)): changed for k in ("id", "name") if changed and row.get(k)})
        return found


def change_time(package: dict[str, Any]) -> str:
    """The search and the dataset card write the same moment with different fractions: compare to the second."""
    return str(package.get("metadata_modified") or "")[:19]
