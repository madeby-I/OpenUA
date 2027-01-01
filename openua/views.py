"""Curated, human-readable topic hubs.

``views/*.json`` holds one hub per file: a topic (Finance, Tenders, …) made of views. A view is a
page of blocks (big numbers, a clean table, cards, bars). Every block carries its SQL, which runs
on the server; the API returns labelled values only, so the portal never shows SQL or raw data.
"""

from __future__ import annotations

import datetime as dt
import json
import logging
import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from .asof import (
    AS_OF_PATTERN,
    LIVE,
    STALE_BY_PATTERN,
    STALE_CHECK,
    STALE_NEVER,
    drop_now,
    is_ahead,
    is_stale,
    live_stale,
    newest,
    short_publisher,
)
from .catalog import Catalog
from .demo import Answers
from .lake import Lake, QueryFailed, QueryRejected, QueryTimeout, utcnow
from .policy import TYPED_TABLE_RE, reads_off, reads_only_off
from .presentation import Text, ValueField, readable
from .view_family import load_families

log = logging.getLogger("openua.views")

CACHE_SECONDS = 60
MIN_REFRESH_SECONDS = 60  # a source "every 0 s" must not divide by zero when ranking lag
BlockType = Literal["stats", "table", "cards", "bars", "list"]


class ViewError(ValueError):
    """The views directory is malformed."""


class CardSpec(BaseModel):
    model_config = ConfigDict(extra="forbid")

    title: str
    subtitle: str | None = None
    value: ValueField | None = None
    date: ValueField | None = None
    badge: ValueField | None = None
    meta: list[ValueField] = Field(default_factory=list, max_length=4)
    link: str | None = None


class Block(BaseModel):
    model_config = ConfigDict(extra="forbid")

    type: BlockType
    title: Text | None = None
    note: Text | None = None
    sql: str = Field(min_length=10, max_length=8000)
    fields: list[ValueField] = Field(default_factory=list, max_length=12)
    card: CardSpec | None = None
    limit: int = Field(default=30, ge=1, le=500)
    # A column of this block's SQL holding the data's own date, or "live" (true when checked): asof.py
    as_of: str | None = Field(default=None, pattern=AS_OF_PATTERN)
    since: bool = False  # that date is when the value took effect; it holds until the next change
    stale_by: str | None = Field(default=None, pattern=STALE_BY_PATTERN)  # what decides the old-number dot instead

    @model_validator(mode="after")
    def _shape(self) -> Block:
        if self.type == "cards" and self.card is None:
            raise ValueError("cards block needs a card spec")
        if self.type in {"stats", "table", "list"} and not self.fields:
            raise ValueError(f"{self.type} block needs fields")
        if self.type == "bars" and len(self.fields) != 2:
            raise ValueError("bars block needs exactly two fields: label, value")
        return self


class Headline(BaseModel):
    model_config = ConfigDict(extra="forbid")

    sql: str = Field(min_length=10, max_length=4000)
    value: ValueField
    caption: Text | None = None
    as_of: str | None = Field(default=None, pattern=AS_OF_PATTERN)
    since: bool = False  # that date is when the value took effect; it holds until the next change
    stale_by: str | None = Field(default=None, pattern=STALE_BY_PATTERN)  # what decides the old-number dot instead
    caption_stale: Text | None = None  # the caption once the number is older than usual (else "now" words go)


class View(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str = Field(pattern=r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
    title: Text
    summary: Text
    size: Literal["s", "m", "l"] = "m"
    sources: list[str] = Field(min_length=1)
    headline: Headline | None = None
    blocks: list[Block] = Field(min_length=1, max_length=8)
    ask: list[Text] = Field(default_factory=list, max_length=4)
    parent: str | None = None  # the page that links here (a family page: view_family.py); not a tile of its own


class Hub(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str = Field(pattern=r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
    title: Text
    summary: Text
    icon: str = Field(pattern=r"^[a-z-]+$")
    order: int = 100
    categories: list[str] = Field(default_factory=list)
    views: list[View] = Field(default_factory=list)
    ask: list[Text] = Field(default_factory=list, max_length=4)
    also: list[str] = Field(default_factory=list, max_length=4)  # pages of other topics people look for here


def _attach_families(views_dir: Path, hubs: list[Hub]) -> None:
    by_id = {h.id: h for h in hubs}
    try:
        families = load_families(views_dir)
    except ValueError as exc:
        raise ViewError(str(exc)) from exc
    for family, pages in families:
        hub = by_id.get(family.hub)
        if hub is None or family.parent not in {v.id for v in hub.views}:
            raise ViewError(f"family for {family.parent!r}: its hub {family.hub!r} has no parent page {family.parent!r}")
        try:
            hub.views.extend(View.model_validate(page) for page in pages)
        except Exception as exc:
            raise ViewError(f"family for {family.parent!r}: {exc}") from exc


def _check_also(hubs: list[Hub]) -> None:
    home = {v.id: h.id for h in hubs for v in h.views}
    for hub in hubs:
        for view_id in hub.also:
            if view_id not in home:
                raise ViewError(f"{hub.id}: also names an unknown page {view_id!r}")
            if home[view_id] == hub.id:
                raise ViewError(f"{hub.id}: also names {view_id!r}, one of its own pages")


def load_hubs(views_dir: Path) -> list[Hub]:
    if not views_dir.is_dir():
        return []
    hubs: list[Hub] = []
    seen_views: dict[str, str] = {}
    for path in sorted(views_dir.glob("*.json")):
        try:
            hub = Hub.model_validate(json.loads(path.read_text(encoding="utf-8")))
        except Exception as exc:
            raise ViewError(f"{path.name}: {exc}") from exc
        for view in hub.views:
            if view.id in seen_views:
                raise ViewError(f"duplicate view id {view.id!r} in {path.name} and {seen_views[view.id]}")
            seen_views[view.id] = path.name
        hubs.append(hub)
    ids = [h.id for h in hubs]
    if len(ids) != len(set(ids)):
        raise ViewError("duplicate hub ids")
    _attach_families(views_dir, hubs)
    seen = [v.id for h in hubs for v in h.views]
    if len(seen) != len(set(seen)):
        raise ViewError("a family page has the id of another page")
    _check_also(hubs)
    return sorted(hubs, key=lambda h: (h.order, h.id))


def missing_as_of(hubs: list[Hub]) -> list[str]:
    """Headlines and blocks that do not say what period their numbers are for (``openua validate``)."""
    missing = []
    for hub in hubs:
        for view in hub.views:
            if view.headline is not None and view.headline.as_of is None:
                missing.append(f"{hub.id} / {view.id}: headline")
            missing += [f"{hub.id} / {view.id}: block {i} ({b.type})" for i, b in enumerate(view.blocks, 1) if b.as_of is None]
    return missing


WEEK_SECONDS = 7 * 86400  # a weekly bulletin's newest day is up to a week old before the next one
CONVERSION_SOURCE = "nbu-exchange-rates"


class _Cache:
    def __init__(self, seconds: float) -> None:
        self.seconds = seconds
        self._data: dict[str, tuple[float, Any]] = {}
        self._lock = threading.Lock()

    def get(self, key: str) -> Any:
        with self._lock:
            hit = self._data.get(key)
            if hit and time.monotonic() - hit[0] < self.seconds:
                return hit[1]
        return None

    def put(self, key: str, value: Any) -> Any:
        with self._lock:
            self._data[key] = (time.monotonic(), value)
        return value

    def clear(self) -> None:
        with self._lock:
            self._data.clear()


def field_payload(field: ValueField | None) -> dict[str, Any] | None:
    if field is None:
        return None
    return {
        "key": field.key,
        "label": field.label.model_dump() if field.label else None,
        "format": field.format,
        "unit": field.unit,
        "digits": field.digits,
        "map": {k: m.model_dump() for k, m in field.map.items()} if field.map else None,
        "better": field.better,
    }


class ViewService:
    """Loads hubs and renders them against the lake with a short cache."""

    def __init__(
        self, views_dir: Path, lake: Lake, catalog_getter: Callable[[], Catalog], cache_seconds: float = CACHE_SECONDS,
        answers: Answers | None = None,
    ) -> None:
        self.views_dir = views_dir
        self.lake = lake
        self._catalog_getter = catalog_getter
        self.cache = _Cache(cache_seconds)
        self.answers = answers  # the bundled demo's; None on a real lake
        self._miss_level = logging.DEBUG if answers is not None else logging.WARNING  # a page the demo leaves out is no fault
        self.clock = utcnow  # tests pin "now" to judge how old a period is
        self.hubs: list[Hub] = load_hubs(views_dir)
        self._index()

    def _index(self) -> None:
        self._hub_by_id = {h.id: h for h in self.hubs}
        self._view_by_id: dict[str, tuple[Hub, View]] = {v.id: (h, v) for h in self.hubs for v in h.views}

    def reload(self) -> dict[str, int]:
        hubs = load_hubs(self.views_dir)
        self.hubs = hubs
        self._index()
        self.cache.clear()
        return {"hubs": len(hubs), "views": len(self._view_by_id)}

    @property
    def catalog(self) -> Catalog:
        return self._catalog_getter()

    # ------------------------------------------------------------------ running SQL
    def _rows(self, sql: str, limit: int) -> list[dict[str, Any]]:
        result = self.lake.query(sql, limit=limit)
        columns = result["columns"]
        return [{c: readable(v) for c, v in zip(columns, row)} for row in result["rows"]]

    def read(self, item: Headline | Block, view: View, states: dict[str, dict[str, Any]] | None = None) -> tuple[list[dict[str, Any]], dict[str, Any]]:
        """The rows of a headline or a block, and their dating. Raises when the query cannot be answered."""
        if self.answers is not None and self.answers.has(item.sql):
            answer = self.answers.get(item.sql)
            if answer is None:
                raise QueryFailed("not in the demo data")
            return answer["rows"], answer["dating"]
        rows = self._rows(item.sql, item.limit if isinstance(item, Block) else 1)
        return rows, self._dating(item, rows, view, states if states is not None else self.lake.all_states())

    def _headline(self, view: View, states: dict[str, dict[str, Any]] | None = None) -> dict[str, Any] | None:
        if view.headline is None:
            return None
        key = f"headline:{view.id}"
        cached = self.cache.get(key)
        if cached is not None:
            return cached or None
        try:
            rows, dating = self.read(view.headline, view, states)
        except (QueryRejected, QueryFailed, QueryTimeout) as exc:
            log.log(self._miss_level, "headline %s failed: %s", view.id, exc)
            self.cache.put(key, {})
            return None
        if not rows or rows[0].get(view.headline.value.key) is None:
            self.cache.put(key, {})
            return None
        head = view.headline
        caption = head.caption.model_dump() if head.caption else None
        if dating["stale"]:
            caption = head.caption_stale.model_dump() if head.caption_stale else drop_now(caption)
        payload = {"value": rows[0][head.value.key], "field": field_payload(head.value), "caption": caption, **dating}
        return self.cache.put(key, payload)

    def _block(self, block: Block, view: View, states: dict[str, dict[str, Any]]) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "type": block.type,
            "title": block.title.model_dump() if block.title else None,
            "note": block.note.model_dump() if block.note else None,
            "fields": [field_payload(f) for f in block.fields],
            "card": None,
        }
        if block.card:
            card = block.card
            payload["card"] = {
                "title": card.title,
                "subtitle": card.subtitle,
                "value": field_payload(card.value),
                "date": field_payload(card.date),
                "badge": field_payload(card.badge),
                "meta": [field_payload(f) for f in card.meta],
                "link": card.link,
            }
        try:
            rows, dating = self.read(block, view, states)
        except (QueryRejected, QueryFailed, QueryTimeout) as exc:
            place = next(i for i, other in enumerate(view.blocks, 1) if other is block)
            log.log(self._miss_level, "block %d of %s (%s) failed: %s", place, view.id, block.title.en if block.title else block.type, exc)
            rows, dating = [], self._dating(block, [], view, states)
            payload["unavailable"] = True
        if dating["stale"] and payload["title"]:
            payload["title"] = drop_now(payload["title"])
        payload["rows"] = _without_date_column(rows, block)
        return {**payload, **dating}

    # ------------------------------------------------------------------ the data's own date
    def _read_sources(self, sql: str, view: View) -> list[Any]:
        """The catalog sources a query reads, the page's main ones first, else the page's first source.

        The exchange rate is left out when other sources are read: it only converts their money.
        """
        ids = list(dict.fromkeys(m.group(1).replace("_", "-") for m in TYPED_TABLE_RE.finditer(sql)))
        ids.sort(key=lambda sid: view.sources.index(sid) if sid in view.sources else len(view.sources))
        off = self.catalog.policy.off_ids
        found = [s for sid in ids if sid not in off and (s := self.catalog.get(sid)) is not None]
        main = [s for s in found if s.id != CONVERSION_SOURCE]
        if found:
            return main or found
        first = next((s for sid in view.sources if (s := self.catalog.get(sid)) is not None), None)
        return [first] if first else []

    @staticmethod
    def _dated(column: str, rows: list[dict[str, Any]], sources: list[Any], every: int,
               now: dt.datetime) -> tuple[Any, bool]:
        """The newest date in a column (none when it is still ahead) and whether that date is older than usual."""
        found = newest(row.get(column) for row in rows)
        found = None if found and is_ahead(found, now) else found
        weekly = any(s.upstream_refresh.lower().startswith("weekly") for s in sources)
        return found, bool(found) and is_stale(found, every + (WEEK_SECONDS if weekly else 0), now)

    def _dating(self, item: Headline | Block, rows: list[dict[str, Any]], view: View,
                states: dict[str, dict[str, Any]]) -> dict[str, Any]:
        """as_of {value, precision}, stale, the publisher it comes from, and when we last checked it."""
        sources = self._read_sources(item.sql, view)
        checks = [(str(at), s.id) for s in sources if (at := (states.get(s.id) or {}).get("last_success_at"))]
        checked = max(at for at, _ in checks) if checks else None
        checked_source = None
        every = max((s.refresh_seconds for s in sources), default=0)
        now = self.clock()
        period, stale = None, False
        newest_check = checked
        if item.as_of == LIVE:
            # old only when even the newest check is late; the line under it still says when the source checked
            # longest ago was checked, since the number is only true as of then
            stale = live_stale(checked, every, now)
            if checks:
                checked, checked_source = min(checks)
            period = {"value": checked, "precision": LIVE} if checked else None
        elif item.as_of:
            found, stale = self._dated(item.as_of, rows, sources, every, now)
            period = found.payload() if found else None
            if period and item.since:
                period["since"] = True
                stale = live_stale(checked, every, now)
        if item.stale_by == STALE_NEVER:
            stale = False
        elif item.stale_by == STALE_CHECK:
            stale = live_stale(newest_check, every, now)
        elif item.stale_by:
            stale = self._dated(item.stale_by, rows, sources, every, now)[1]
        # a live line names the publisher whose check it shows, the others as "+ N more"
        lead = next((s for s in sources if s.id == checked_source), sources[0] if sources else None)
        if item.as_of != LIVE and lead is not None:
            # any other line shows the check of the source it names, as its Data chip does (staleness above keeps
            # the newest check of all, so no line turns amber over this)
            checked = next((at for at, sid in checks if sid == lead.id), None)
        source = None
        if lead is not None:
            source = {"id": lead.id, "name": short_publisher(lead.publisher) or lead.name,
                      "name_uk": short_publisher(lead.publisher_uk) or short_publisher(lead.publisher) or lead.name_uk}
            if others := len({short_publisher(s.publisher) for s in sources} - {short_publisher(lead.publisher)}):
                source["more"] = others  # publishers besides the one named
        dating = {"as_of": period, "stale": stale, "source": source, "checked": checked}
        if checked_source and lead is not None and checked_source != lead.id:
            dating["checked_source"] = checked_source  # whose check the line names, when it is not the lead's
        return dating

    # ------------------------------------------------------------------ freshness
    def _freshness(self, source_ids: list[str], states: dict[str, dict[str, Any]]) -> dict[str, Any]:
        """When this data was last checked: the latest check over the sources, and the one most
        behind its own refresh interval (the portal shows that date when it falls far behind)."""
        checked = []
        for source_id in source_ids:
            source = self.catalog.get(source_id)
            at = (states.get(source_id) or {}).get("last_success_at")
            if source is not None and at:
                checked.append((str(at), source.refresh_seconds, source_id))
        if not checked:
            return {"updated": None, "behind": None}
        now = utcnow()

        def lag(item: tuple[str, int, str]) -> float:
            age = (now - dt.datetime.fromisoformat(item[0])).total_seconds()
            return age / max(item[1], MIN_REFRESH_SECONDS)

        oldest, every, behind_id = max(checked, key=lag)
        return {"updated": max(at for at, *_ in checked), "behind": {"id": behind_id, "updated": oldest, "every": every}}

    def _headline_fresh(self, view: View, fresh: dict[str, Any], states: dict[str, dict[str, Any]] | None = None) -> dict[str, Any] | None:
        headline = self._headline(view, states)
        return {**headline, **fresh} if headline else None

    # ------------------------------------------------------------------ the data policy
    def _shown(self, view: View) -> View | None:
        """The page without what reads only switched-off sources (catalog/policy.json); None if nothing is left."""
        if view.parent is not None and self._shown(self._view_by_id[view.parent][1]) is None:
            return None  # a family page goes with the page that lists it
        off = self.catalog.policy.off_ids
        if not off & set(view.sources) and not any(reads_only_off(b.sql, off) for b in view.blocks):
            return view
        blocks = [b for b in view.blocks if not reads_only_off(b.sql, off)]
        sources = [s for s in view.sources if s not in off]
        if not blocks or not sources:
            return None
        headline = view.headline if view.headline and not reads_only_off(view.headline.sql, off) else None
        return view.model_copy(update={"blocks": blocks, "sources": sources, "headline": headline})

    def shown(self, view_id: str) -> View | None:
        """The page as visitors get it, or None when the data policy leaves nothing of it."""
        return self._shown(self._view_by_id[view_id][1])

    def _views(self, hub: Hub) -> list[View]:
        """The topic's own tiles: family pages sit behind their parent page."""
        return [shown for v in hub.views if v.parent is None and (shown := self._shown(v)) is not None]

    def _behind(self, hub: Hub) -> list[dict[str, Any]]:
        return [{"id": v.id, "title": v.title.model_dump(), "parent": v.parent}
                for v in hub.views if v.parent is not None and self._shown(v) is not None]

    def _also(self, hub: Hub) -> list[dict[str, Any]]:
        out = []
        for view_id in hub.also:
            home, view = self._view_by_id[view_id]
            if self._shown(view) is not None:
                out.append({"id": view.id, "title": view.title.model_dump(), "summary": view.summary.model_dump(),
                            "topic": {"id": home.id, "title": home.title.model_dump()}})
        return out

    # ------------------------------------------------------------------ payloads
    def _source_refs(self, ids: list[str]) -> list[dict[str, Any]]:
        states = self.lake.all_states()
        refs = []
        for source_id in ids:
            source = self.catalog.get(source_id)
            if source is None:
                continue
            state = states.get(source_id) or {}
            refs.append({"id": source.id, "name": source.name, "name_uk": source.name_uk, "updated": state.get("last_success_at")})
        return refs

    def list_hubs(self) -> list[dict[str, Any]]:
        # Count only sources that hold data, so the home tiles match the topic page ("84 sources").
        states = self.lake.all_states()
        counts: dict[str, int] = {}
        for source in self.catalog:
            if (states.get(source.id) or {}).get("total_records"):
                counts[source.category] = counts.get(source.category, 0) + 1
        out = []
        for hub in self.hubs:
            views = self._views(hub)
            lead = next((self._headline_fresh(v, self._freshness(v.sources, states), states) for v in views if self._headline(v, states)), None)
            out.append({
                "id": hub.id,
                "title": hub.title.model_dump(),
                "summary": hub.summary.model_dump(),
                "icon": hub.icon,
                "categories": list(hub.categories),
                "views": len(views),
                "sources": sum(counts.get(c, 0) for c in hub.categories),
                "headline": lead,
                "updated": self._freshness([s for v in views for s in v.sources], states)["updated"],
            })
        return out

    def outline(self) -> list[dict[str, Any]]:
        """Topics and their pages, titles and summaries only (no queries): the copilot's map."""
        return [
            {"id": h.id, "title": h.title.model_dump(),
             "pages": [{"id": v.id, "title": v.title.model_dump(), "summary": v.summary.model_dump()} for v in h.views if v.parent is None]}
            for h in self.hubs
        ]

    def hub(self, hub_id: str) -> dict[str, Any]:
        hub = self._hub_by_id.get(hub_id)
        if hub is None:
            raise KeyError(f"unknown topic {hub_id!r}")
        states = self.lake.all_states()
        sources = []
        for source in self.catalog:
            if source.category not in hub.categories:
                continue
            state = states.get(source.id) or {}
            sources.append({
                "id": source.id,
                "name": source.name,
                "name_uk": source.name_uk,
                "value": source.business_value,
                "available": bool(state.get("total_records")) and not self.catalog.policy.is_off(source.id),
                "updated": state.get("last_success_at"),
            })
        # The sources this topic's own pages use come first, then the rest; Ukrainian titles, Ukrainian order.
        featured = {sid for view in self._views(hub) for sid in view.sources}
        sources.sort(key=lambda s: (not s["available"], s["id"] not in featured, (s["name_uk"] or s["name"]).lower()))
        return {
            "id": hub.id,
            "title": hub.title.model_dump(),
            "summary": hub.summary.model_dump(),
            "icon": hub.icon,
            "ask": [a.model_dump() for a in hub.ask],
            "tiles": [self._tile(v, states) for v in self._views(hub)],
            "also": self._also(hub),
            "behind": self._behind(hub),  # family pages: not tiles, but pages the static copy must carry too
            "sources": sources,
        }

    def _tile(self, view: View, states: dict[str, dict[str, Any]]) -> dict[str, Any]:
        fresh = self._freshness(view.sources, states)
        return {
            "id": view.id,
            "title": view.title.model_dump(),
            "summary": view.summary.model_dump(),
            "size": view.size,
            "headline": self._headline_fresh(view, fresh, states),
            "updated": fresh["updated"],
        }

    def view(self, view_id: str) -> dict[str, Any]:
        found = self._view_by_id.get(view_id)
        if found is None:
            raise KeyError(f"unknown view {view_id!r}")
        cached = self.cache.get(f"view:{view_id}")
        if cached is not None:
            return cached
        hub, view = found
        view = self._shown(view)  # type: ignore[assignment]
        if view is None:
            raise KeyError(f"unknown view {view_id!r}")
        states = self.lake.all_states()
        fresh = self._freshness(view.sources, states)
        payload = {
            "id": view.id,
            "hub": {"id": hub.id, "title": hub.title.model_dump()},
            "parent": self._parent(view),
            "title": view.title.model_dump(),
            "summary": view.summary.model_dump(),
            "headline": self._headline_fresh(view, fresh, states),
            # a block left empty because a source it reads is off is dropped, not shown as "no data"
            "blocks": [p for b in view.blocks if (p := self._block(b, view, states))["rows"] or not reads_off(b.sql, self.catalog.policy.off_ids)],
            "ask": [a.model_dump() for a in view.ask],
            "sources": self._source_refs(view.sources),
            **fresh,
        }
        return self.cache.put(f"view:{view_id}", payload)

    def _parent(self, view: View) -> dict[str, Any] | None:
        if view.parent is None:
            return None
        return {"id": view.parent, "title": self._view_by_id[view.parent][1].title.model_dump()}

    def all_view_ids(self) -> list[str]:
        return list(self._view_by_id)


def _shown_keys(block: Block) -> set[str]:
    keys = {f.key for f in block.fields}
    if block.card:
        card = block.card
        keys |= {card.title, card.subtitle or "", card.link or ""}
        keys |= {f.key for f in [card.value, card.date, card.badge, *card.meta] if f}
    return keys


def _without_date_column(rows: list[dict[str, Any]], block: Block) -> list[dict[str, Any]]:
    """The as_of column is read, never shown: drop it unless the block also shows it as a field."""
    column = block.as_of
    if not column or column == LIVE or column in _shown_keys(block):
        return rows
    return [{k: v for k, v in row.items() if k != column} for row in rows]
