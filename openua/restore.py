"""Rebuild a lake from archived snapshots, e.g. on a new host, without re-pulling any upstream.

Every successful pull is archived as ``<snapshots>/<source id>/<YYYYmmddTHHMMSS>.jsonl.gz``.
Copying that folder to another machine and running ``openua restore`` there gives it the same
current data within minutes; the scheduler then keeps it fresh as usual.
"""

from __future__ import annotations

import datetime as dt
import gzip
import logging
from collections.abc import Callable, Iterable
from pathlib import Path
from typing import Any

import orjson

from .catalog import Catalog, Source
from .lake import Lake

log = logging.getLogger("openua.restore")
SNAPSHOT_TIME_FORMAT = "%Y%m%dT%H%M%S"


def snapshot_time(path: Path) -> dt.datetime:
    """'20260926T092717.jsonl.gz' -> naive UTC datetime (the lake stores naive UTC)."""
    stamp = path.name.split(".", 1)[0]
    return dt.datetime.strptime(stamp, SNAPSHOT_TIME_FORMAT)


def read_snapshot(path: Path) -> list[dict[str, Any]]:
    with gzip.open(path, "rb") as handle:
        return [orjson.loads(line) for line in handle if line.strip()]


def restore_source(lake: Lake, source: Source) -> dict[str, Any] | None:
    """Ingest the newest snapshot of one source and record its state. None when it has no snapshot."""
    snapshots = lake.snapshots(source.id)
    if not snapshots:
        return None
    latest = snapshots[-1]
    records = read_snapshot(latest)
    fetched_at = snapshot_time(latest)
    ingest = lake.ingest(source, records, fetched_at)
    total = lake.count(source.id)
    lake.update_state(
        source.id,
        last_fetch_at=fetched_at,
        last_success_at=fetched_at,
        last_status="ok" if records else "empty",
        last_error=ingest.typed_error,
        last_count=len(records),
        total_records=total,
        consecutive_failures=0,
        next_due_at=fetched_at + dt.timedelta(seconds=source.refresh_seconds),
        typed_table=ingest.typed_table if records else None,
        last_snapshot=str(ingest.snapshot) if ingest.snapshot else None,
    )
    return {"source_id": source.id, "records": total, "snapshot": latest.name, "typed_error": ingest.typed_error}


def restore(
    lake: Lake,
    catalog: Catalog,
    ids: Iterable[str] | None = None,
    progress: Callable[[dict[str, Any]], None] | None = None,
) -> list[dict[str, Any]]:
    """Restore every catalog source (or only ``ids``) that has a snapshot. Failures are reported, not raised."""
    wanted = set(ids or [])
    results: list[dict[str, Any]] = []
    for source in catalog:
        if wanted and source.id not in wanted:
            continue
        try:
            result = restore_source(lake, source)
        except Exception as exc:  # noqa: BLE001 — one bad snapshot must not stop the rest
            log.warning("%s: restore failed: %s", source.id, exc)
            result = {"source_id": source.id, "error": f"{type(exc).__name__}: {exc}"[:500]}
        if result is None:
            continue
        results.append(result)
        if progress:
            progress(result)
    return results
