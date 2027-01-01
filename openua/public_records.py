"""``records_public``: the masked JSON of sources with hidden fields, for the policy's ``records`` view.

Blanking fields inside large JSON documents in SQL copies every document once per rule; over a million
rows that took gigabytes outside DuckDB's memory limit. So the masked copy is computed in Python, with the
same rules as every other read (``Policy.mask``), and kept next to the raw rows:

* after a pull of a masked source, its rows are rebuilt;
* when a source's rules change (or personal data is switched on), its fingerprint no longer matches and
  ``refresh`` rebuilds it;
* until a source has been built, the view shows none of its rows: a gap fails closed, never open;
* a stored record that is no longer readable JSON is left out and named in the log, and
  comes back when the publisher sends it again: a pull replaces the stored record with the same key.

The raw rows in ``records`` are never changed.
"""

from __future__ import annotations

import gzip
import hashlib
import logging
from pathlib import Path
from typing import Any

import duckdb
import orjson

from .policy import Policy

log = logging.getLogger("openua.public_records")

SCHEMA = """
CREATE TABLE IF NOT EXISTS records_public (
    source_id  VARCHAR NOT NULL,
    record_key VARCHAR NOT NULL,
    data       JSON NOT NULL,
    PRIMARY KEY (source_id, record_key)
);
CREATE TABLE IF NOT EXISTS records_public_state (
    source_id   VARCHAR PRIMARY KEY,
    fingerprint VARCHAR NOT NULL
);
"""
BATCH = 1000


class Unreadable(ValueError):
    """A stored record that is not JSON any more."""


def fingerprint(policy: Policy, source_id: str) -> str:
    spec = policy.spec(source_id)
    text = (spec.model_dump_json() if spec else "") + f"|personal={policy.include_personal}"
    return hashlib.sha256(text.encode()).hexdigest()[:16]


def built(con: duckdb.DuckDBPyConnection, policy: Policy) -> set[str]:
    """Masked sources whose public copy matches their current rules."""
    rows = con.execute("SELECT source_id, fingerprint FROM records_public_state").fetchall()
    return {sid for sid, fp in rows if sid in policy.masked_ids and fp == fingerprint(policy, sid)}


def parse(source_id: str, key: str, data: str) -> Any:
    """One stored record; ``Unreadable`` when the stored text is damaged, which the log then says."""
    try:
        return orjson.loads(data)
    except orjson.JSONDecodeError as exc:
        log.warning("%s: the stored record %s is damaged and left out until the publisher sends it again (%s)", source_id, key, exc)
        raise Unreadable(key) from exc


def rebuild(con: duckdb.DuckDBPyConnection, policy: Policy, source_id: str, raw: str, scratch: Path) -> int:
    """Recompute one source's masked rows (call under the lake's write lock). Returns the row count."""
    scratch.mkdir(parents=True, exist_ok=True)
    path = scratch / f"public-{source_id}.jsonl.gz"
    count = 0
    cur = con.cursor()
    try:
        cur.execute(f"SELECT record_key, data FROM {raw} WHERE source_id = ?", [source_id])
        with gzip.open(path, "wb", compresslevel=1) as out:
            while batch := cur.fetchmany(BATCH):
                for key, data in batch:
                    try:
                        masked = policy.mask(source_id, parse(source_id, key, data))
                    except Unreadable:
                        continue
                    out.write(orjson.dumps({"k": key, "d": masked}) + b"\n")
                    count += 1
    finally:
        cur.close()
    literal = "'" + str(path).replace("'", "''") + "'"
    # Its own connection: a statement running on the shared one makes every page read wait for it.
    write = con.cursor()
    try:
        write.execute("BEGIN TRANSACTION")
        write.execute("DELETE FROM records_public WHERE source_id = ?", [source_id])
        # Both fields in one read: two calls parse every document twice and reached a 4 GB limit.
        write.execute(
            "INSERT INTO records_public SELECT ?, f[1]->>'$', f[2] FROM (SELECT json_extract(json, ['$.k', '$.d']) AS f "
            f"FROM read_ndjson_objects({literal}, maximum_object_size=67108864))",
            [source_id],
        )
        write.execute(
            "INSERT INTO records_public_state VALUES (?, ?) ON CONFLICT (source_id) DO UPDATE SET fingerprint = excluded.fingerprint",
            [source_id, fingerprint(policy, source_id)],
        )
        write.execute("COMMIT")
    except Exception:
        write.execute("ROLLBACK")
        raise
    finally:
        write.close()
        path.unlink(missing_ok=True)
    return count


def forget(con: duckdb.DuckDBPyConnection, source_id: str) -> None:
    """A source no longer masked (or now off): drop its public copy."""
    con.execute("DELETE FROM records_public WHERE source_id = ?", [source_id])
    con.execute("DELETE FROM records_public_state WHERE source_id = ?", [source_id])


def stale(con: duckdb.DuckDBPyConnection, policy: Policy) -> tuple[list[str], list[str]]:
    """(masked sources to rebuild, sources whose public copy should go)."""
    have = {sid for (sid,) in con.execute("SELECT source_id FROM records_public_state").fetchall()}
    ok = built(con, policy)
    return sorted(policy.masked_ids - ok), sorted(have - set(policy.masked_ids))


def summary(con: duckdb.DuckDBPyConnection) -> dict[str, Any]:
    [(rows, sources)] = con.execute("SELECT count(*), count(DISTINCT source_id) FROM records_public").fetchall()
    return {"rows": rows, "sources": sources}
