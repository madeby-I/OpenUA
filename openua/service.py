"""One facade over catalog + lake + scheduler, shared by the REST API, MCP tools and copilot."""

from __future__ import annotations

from collections.abc import Iterable
from pathlib import Path
from typing import Any

from . import search
from .catalog import Catalog, Source
from .config import Settings
from .demo import taken_at as demo_taken_at
from .display import preview_or_unavailable
from .lake import Lake
from .lake_copy import DailyCopy
from .restore import snapshot_time
from .scheduler import Scheduler

SAMPLE_RECORDS = 5
LIST_LIMIT = 120
SEARCH_LIMIT = 25  # a word search shows only the best matches: a tool result costs tokens
# The portal's list of every source (All data, search): one row per source, publishers and the reasons a
# source is switched off listed once. ``updated`` stays last: the online copy drops it as the check time.
SLIM_FIELDS = ("id", "name", "name_uk", "publisher", "category", "tags", "off", "records", "updated")


def brief_row(row: dict[str, Any]) -> dict[str, Any]:
    """One source for tools (copilot, MCP): an off source says why instead of pointing at its table."""
    brief = {k: row[k] for k in ("id", "name", "category", "status", "fetchable", "typed_table")}
    brief |= {"records": row["state"]["total_records"], "last_fetch_at": row["state"]["last_fetch_at"]}
    policy = row.get("policy") or {}
    if not policy.get("shown", True):
        brief |= {"typed_table": None, "off": (policy.get("reason") or {}).get("en")}
    return brief


def brief_listing(rows: list[dict[str, Any]], q: str = "", limit: int = LIST_LIMIT) -> dict[str, Any]:
    """Compact listing for tools (copilot, MCP): words ranked by openua.search (prefixes, stems,
    synonyms in both languages, best first), capped, with a hint to filter when truncated."""
    hint = "Truncated. Filter with q (free text) and/or category; list_categories shows the categories."
    if search.concepts(q):
        docs = search.index([{**search.source_doc(r), "_row": r} for r in rows], search.SOURCE_FIELDS)
        ranked = search.rank(docs, q, has_data=lambda d: bool(d["_row"]["state"]["total_records"]))
        rows = [d["_row"] for d in ranked]
        limit = min(limit, SEARCH_LIMIT)
        hint = f"The {limit} best matches of {len(rows)}. Add or change words, or give a category, to see others."
    slim = [brief_row(r) for r in rows[:limit]]
    result: dict[str, Any] = {"total": len(rows), "shown": len(slim), "sources": slim}
    if len(rows) > limit:
        result["hint"] = hint
    return result


def category_counts(sources: Iterable[tuple[str, int | None]]) -> list[dict[str, Any]]:
    """(category, records) per source -> how many sources each category has, and how many of them hold data."""
    counts: dict[str, list[int]] = {}
    for category, records in sources:
        count = counts.setdefault(category, [0, 0])
        count[0] += 1
        count[1] += bool(records)
    return [{"category": category, "sources": n, "with_data": full} for category, (n, full) in sorted(counts.items())]


def page_tiles(hubs: Iterable[tuple[dict[str, Any], dict[str, Any]]]) -> list[dict[str, Any]]:
    """The MCP list of curated pages, from (topic, topic with its tiles) pairs."""
    return [{"topic": hub["title"]["en"], "view_id": tile["id"], "title": tile["title"], "summary": tile["summary"]["en"]}
            for hub, full in hubs for tile in full["tiles"]]


def _changed_at(snapshot: str | None) -> str | None:
    """When the stored data last changed: identical pulls keep the previous snapshot, whose name is its time."""
    try:
        return snapshot_time(Path(snapshot)).isoformat() if snapshot else None
    except ValueError:
        return None


class Service:
    def __init__(self, settings: Settings, catalog: Catalog, lake: Lake, scheduler: Scheduler) -> None:
        self.settings = settings
        self.catalog = catalog
        self.lake = lake
        self.scheduler = scheduler
        self.copies: DailyCopy | None = None  # set by the server when OPENUA_COPY_DIR is

    # ------------------------------------------------------------------ sources
    def _summary(self, source: Source, state: dict[str, Any] | None) -> dict[str, Any]:
        fetchable, reason = self.catalog.fetchability(source)
        state = state or {}
        return {
            "id": source.id,
            "name": source.name,
            "name_uk": source.name_uk,
            "publisher": source.publisher,
            "publisher_uk": source.publisher_uk,
            "category": source.category,
            "subcategory": source.subcategory,
            "website": source.website,
            "docs_url": source.docs_url,
            "license": source.license,
            "license_uk": source.license_uk,
            "business_value": source.business_value,
            "business_value_uk": source.business_value_uk,
            "refresh_seconds": source.refresh_seconds,
            "check_seconds": self.scheduler.interval(source),
            "upstream_refresh": source.upstream_refresh,
            "tags": source.tags,
            "status": source.status,
            "fetchable": fetchable,
            "fetchable_reason": reason,
            "auth": {
                "type": source.auth.type,
                "env": source.auth.env,
                "signup_url": source.auth.signup_url,
                "key_present": bool(source.secret()) if source.auth.env else None,
            },
            "recipe_kind": source.recipe.kind,
            "endpoint": source.recipe.url or source.recipe.ckan.get("package_id", "") or source.recipe.mcp.get("tool", ""),
            "typed_table": source.typed_table,
            "policy": self.catalog.verdict(source).public(),
            "state": {
                "last_fetch_at": state.get("last_fetch_at"),
                "last_success_at": state.get("last_success_at"),
                "last_change_at": _changed_at(state.get("last_snapshot")),
                "last_status": state.get("last_status"),
                "last_error": state.get("last_error"),
                "last_count": state.get("last_count"),
                "total_records": state.get("total_records") or 0,
                "next_due_at": state.get("next_due_at"),
                "consecutive_failures": state.get("consecutive_failures") or 0,
            },
        }

    def list_sources(self, q: str = "", category: str | None = None, status: str | None = None) -> list[dict[str, Any]]:
        states = self.lake.all_states()
        return [self._summary(s, states.get(s.id)) for s in self.catalog.search(q, category, status)]

    def list_sources_slim(self, q: str = "", category: str | None = None, status: str | None = None) -> dict[str, Any]:
        """What the portal needs from every source, as a table (~5x smaller than the full list)."""
        states = self.lake.all_states()
        publishers: dict[tuple[str, str], int] = {}
        reasons: dict[tuple[str, str], int] = {}
        rows = []
        for source in self.catalog.search(q, category, status):
            state = states.get(source.id) or {}
            publisher = publishers.setdefault((source.publisher, source.publisher_uk), len(publishers))
            reason = self.catalog.verdict(source).reason if self.catalog.policy.is_off(source.id) else None
            off = reasons.setdefault((reason.uk, reason.en), len(reasons)) if reason else None
            checked = state.get("last_success_at")
            rows.append([
                source.id, source.name, source.name_uk, publisher, source.category, list(source.tags), off,
                state.get("total_records") or 0, str(checked)[:19] if checked else None,  # to the second
            ])
        return {
            "fields": list(SLIM_FIELDS), "publishers": [list(p) for p in publishers],
            "reasons": [{"uk": uk, "en": en} for uk, en in reasons], "rows": rows,
        }

    def checks(self) -> dict[str, str]:
        """When each source was last checked, to the minute. Small, so the online copy gets it on every push
        while an unchanged source row waits (openua.push.NOISE_SECONDS)."""
        states = self.lake.all_states()
        return {s.id: str(at)[:16] for s in self.catalog if (at := (states.get(s.id) or {}).get("last_success_at"))}

    def list_sources_brief(self, q: str = "", category: str | None = None, limit: int = LIST_LIMIT) -> dict[str, Any]:
        return brief_listing(self.list_sources("", category), q, limit)

    def describe_source(self, source_id: str, sample: int = SAMPLE_RECORDS) -> dict[str, Any]:
        source = self.catalog.require(source_id)
        summary = self._summary(source, self.lake.source_state(source_id))
        summary["notes"] = source.notes
        summary["sample_fields"] = source.sample_fields
        summary["recipe"] = source.recipe.model_dump(exclude_none=True)
        summary["schema"] = self.lake.schema(source.typed_table)
        summary["sample"] = self.lake.records(source_id, limit=sample)  # [] when off, masked otherwise
        summary["recent_fetches"] = self.lake.recent_fetches(10, source_id)
        summary["snapshots"] = len(self.lake.snapshots(source_id))
        return summary

    def categories(self) -> list[dict[str, Any]]:
        states = self.lake.all_states()
        out = []
        for category, count in self.catalog.categories().items():
            with_data = sum(
                1 for s in self.catalog if s.category == category and (states.get(s.id) or {}).get("total_records")
            )
            out.append({"category": category, "sources": count, "with_data": with_data})
        return out

    def catalog_export(self) -> list[dict[str, Any]]:
        return [s.model_dump(exclude_none=True) | {"policy": self.catalog.verdict(s).public()} for s in self.catalog]

    # ------------------------------------------------------------------ data
    def get_records(self, source_id: str, limit: int = 50, offset: int = 0, q: str | None = None) -> dict[str, Any]:
        source = self.catalog.require(source_id)
        limit = max(1, min(limit, 1000))
        return {
            "source_id": source.id,
            "typed_table": source.typed_table,
            "policy": self.catalog.verdict(source).public(),
            "total": self.lake.count(source.id),
            "limit": limit,
            "offset": offset,
            "records": self.lake.records(source.id, limit, offset, q),
        }

    def query(self, sql: str, limit: int | None = None) -> dict[str, Any]:
        return self.lake.query(sql, limit or self.settings.query_row_limit)

    def search(self, q: str, limit: int = 50, source_id: str | None = None) -> dict[str, Any]:
        result = self.lake.search(q, max(1, min(limit, 500)), source_id)
        catalog_hits = [
            {"id": s.id, "name": s.name, "category": s.category, "business_value": s.business_value}
            for s in self.catalog.search(q)
        ][:20]
        return {**result, "sources": catalog_hits}

    def preview(self, source_id: str) -> dict[str, Any]:
        """Readable items for a source page; an off source says why instead."""
        source = self.catalog.require(source_id)
        verdict = self.catalog.verdict(source)
        if not verdict.shown:
            return {"kind": "cards", "items": [], "off": verdict.off, "reason": verdict.public()["reason"]}
        return preview_or_unavailable(self.lake, source)

    async def fetch_now(self, source_id: str, force: bool = True, accept: bool = False) -> dict[str, Any]:
        return await self.scheduler.fetch_by_id(source_id, force=force, accept=accept)

    # ------------------------------------------------------------------ overview
    def stats(self) -> dict[str, Any]:
        lake_stats = self.lake.stats()
        states = self.lake.all_states()
        by_status: dict[str, int] = {}
        held = []
        fetchable = 0
        needs_key = 0
        for source in self.catalog:
            ok, _ = self.catalog.fetchability(source)
            fetchable += ok
            if source.auth.env and not source.secret():
                needs_key += 1
            state = states.get(source.id) or {}
            last = state.get("last_status") or "never"
            by_status[last] = by_status.get(last, 0) + 1
            if last == "held":
                held.append({
                    "source_id": source.id, "reason": state.get("last_error"),
                    "last_good": state.get("last_success_at"), "checked": state.get("last_fetch_at"),
                })
        checked = [str(state["last_success_at"]) for state in states.values() if state.get("last_success_at")]
        sampled = demo_taken_at(self.settings.data_dir)
        return {
            **({"demo": True, "snapshot_at": sampled} if sampled else {}),  # the page then dates its numbers and says so
            # The common round of checks the portal counts down to; absent when each source keeps its own interval.
            **({"round_seconds": self.settings.check_seconds} if self.settings.check_seconds else {}),
            # Goes to the online copy too, for an alarm that cannot reach this server: yes or no, nothing else.
            **({"copy_late": self.copies.status()["late"]} if self.copies else {}),
            "sources": len(self.catalog),
            "updated": max(checked, default=None),  # the latest successful check of any source
            "categories": len(self.catalog.categories()),
            "fetchable": fetchable,
            "needs_key": needs_key,
            "off_by_policy": len(self.catalog.policy.off_ids & {s.id for s in self.catalog}),
            "by_last_status": by_status,
            "held": held,  # pulls the shrink guard refused; pages still show the previous good data
            "lake": lake_stats,
            "scheduler": self.scheduler.status(),
            "copilot": {"enabled": self.settings.copilot_enabled, "key_present": self.settings.anthropic_key_present, "model": self.settings.model},
        }

    def reload(self) -> dict[str, Any]:
        """Re-read catalog/*.json without restarting; the scheduler picks up new sources next tick."""
        catalog = Catalog.load(self.settings.catalog_dir)
        before = {s.id for s in self.catalog}
        self.catalog = catalog
        self.scheduler.catalog = catalog
        self.lake.set_policy(catalog.policy)
        self.lake.refresh_public()
        after = {s.id for s in catalog}
        return {"sources": len(catalog), "added": sorted(after - before), "removed": sorted(before - after)}

    def tables(self) -> list[dict[str, Any]]:
        names = self.lake.tables()
        known = {s.typed_table: s.id for s in self.catalog}
        return [{"table": n, "source_id": known.get(n)} for n in names]
