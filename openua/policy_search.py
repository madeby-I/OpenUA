"""Text search that honours the data policy without running the masking SQL over millions of rows.

The text is matched on the stored rows first, the cheap way DuckDB does it anyway. Rows of sources with
hidden fields are then masked in Python with the same rules as everywhere else and matched again, so a
hidden name never selects a record and never counts as a match. Rows of switched-off sources are never read.
"""

from __future__ import annotations

import contextlib
from collections.abc import Iterator
from typing import Any

import duckdb
import orjson

from .policy import Policy
from .public_records import Unreadable, parse

MASKED_SCAN_LIMIT = 20_000  # rows of masked sources re-checked per search; enough for a page of answers
BATCH = 500


def like(q: str) -> str:
    return "%" + q.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"


def _ids(ids: frozenset[str] | set[str]) -> str:
    return ", ".join("'" + i.replace("'", "''") + "'" for i in sorted(ids)) or "''"


def _still_matches(record: Any, needle: str) -> bool:
    return needle in orjson.dumps(record).decode().lower()


def masked_rows(
    cur: duckdb.DuckDBPyConnection, raw: str, policy: Policy, ids: set[str], q: str
) -> Iterator[tuple[str, str, Any, Any, Any]]:
    """(source_id, key, first_seen, last_seen, masked data) of rows that still match after masking, newest first."""
    if not ids:
        return
    needle = q.lower()
    cur.execute(
        f"SELECT source_id, record_key, first_seen, last_seen, data FROM {raw} "
        f"WHERE source_id IN ({_ids(ids)}) AND data::VARCHAR ILIKE ? ESCAPE '\\' ORDER BY last_seen DESC, record_key LIMIT ?",
        [like(q), MASKED_SCAN_LIMIT],
    )
    while batch := cur.fetchmany(BATCH):
        for source_id, key, first_seen, last_seen, data in batch:
            try:
                record = policy.mask(source_id, parse(source_id, key, data))
            except Unreadable:
                continue
            if _still_matches(record, needle):
                yield source_id, key, first_seen, last_seen, record


def search(cur: duckdb.DuckDBPyConnection, raw: str, policy: Policy, q: str, limit: int, source_id: str | None,
           plain: Any) -> dict[str, Any]:
    """per_source counts and the newest hits; ``plain`` converts DuckDB values for JSON."""
    hidden = policy.off_ids | policy.masked_ids
    if source_id and policy.is_off(source_id):
        return {"query": q, "per_source": [], "hits": []}
    counts: dict[str, int] = {}
    hits: list[dict[str, Any]] = []
    if not source_id or source_id not in hidden:
        where = f"data::VARCHAR ILIKE ? ESCAPE '\\' AND source_id NOT IN ({_ids(hidden)})" + (" AND source_id = ?" if source_id else "")
        params = [like(q), *([source_id] if source_id else [])]
        cur.execute(f"SELECT source_id, count(*) FROM {raw} WHERE {where} GROUP BY source_id", params)
        counts.update(dict(cur.fetchall()))
        cur.execute(f"SELECT source_id, record_key, last_seen, data FROM {raw} WHERE {where} ORDER BY last_seen DESC LIMIT ?",
                    [*params, limit])
        for sid, key, last_seen, data in cur.fetchall():
            with contextlib.suppress(Unreadable):
                hits.append({"source_id": sid, "key": key, "last_seen": plain(last_seen), "data": parse(sid, key, data)})
    masked = {source_id} & policy.masked_ids if source_id else set(policy.masked_ids)
    for sid, key, _first, last_seen, record in masked_rows(cur, raw, policy, masked, q):
        counts[sid] = counts.get(sid, 0) + 1
        hits.append({"source_id": sid, "key": key, "last_seen": plain(last_seen), "data": record})
    hits.sort(key=lambda h: str(h["last_seen"] or ""), reverse=True)
    per_source = [{"source_id": s, "matches": n} for s, n in sorted(counts.items(), key=lambda kv: -kv[1])]
    return {"query": q, "per_source": per_source, "hits": hits[:limit]}


def records_matching(cur: duckdb.DuckDBPyConnection, raw: str, policy: Policy, source_id: str, q: str, limit: int,
                     offset: int, plain: Any) -> list[dict[str, Any]]:
    """One masked source's records whose masked text contains ``q``."""
    out: list[dict[str, Any]] = []
    for index, (_sid, key, first_seen, last_seen, record) in enumerate(masked_rows(cur, raw, policy, {source_id}, q)):
        if index < offset:
            continue
        out.append({"key": key, "first_seen": plain(first_seen), "last_seen": plain(last_seen), "data": record})
        if len(out) >= limit:
            break
    return out
