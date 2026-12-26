"""Human-readable previews of a source's latest records.

A catalog entry may carry a ``display`` spec (see ``presentation.Display``). Without one, a
heuristic picks a title, a number, a date and a status from the typed table, so every source
still shows something readable instead of a raw table.
"""

from __future__ import annotations

import logging
import re
from typing import Any

from .autodisplay import (
    LINK_PATH_RE,
    MAX_TEXT_CANDIDATES,
    NULLISH,
    SAMPLE_ROWS,
    STATUS_RE,
    Column,
    choose_display,
    flatten,
    text_candidates,
)
from .catalog import Source
from .lake import Lake, QueryFailed, QueryRejected, QueryTimeout, quote_ident
from .presentation import Display, ValueField, readable

log = logging.getLogger("openua.display")

PREVIEW_ITEMS = 12
SPARE_ROWS = 5  # rows read per row shown when some may have a hidden name
WIDER_READ = 2000  # and when nearly all of those were hidden, before the whole table is searched


def column_expr(field: ValueField) -> str:
    if field.expr:
        return field.expr
    return ".".join(quote_ident(part) for part in field.key.split("."))


def sample_values(lake: Lake, source: Source, columns: list[Column]) -> dict[str, list[Any]]:
    """Up to SAMPLE_ROWS values per column path."""
    if not columns:
        return {}
    select = ", ".join(f"{column_expr(ValueField(key=c.path))} AS {quote_ident(f'c{i}')}" for i, c in enumerate(columns))
    result = lake.query(f"SELECT {select} FROM {quote_ident(source.typed_table)}", limit=SAMPLE_ROWS)
    return {c.path: [row[i] for row in result["rows"]] for i, c in enumerate(columns)}


def sample_columns(columns: list[Column]) -> list[Column]:
    """Text candidates plus status-like and link-like columns, without duplicates."""
    picked = text_candidates(columns)
    extra = [c for c in columns if c.is_text() and (STATUS_RE.match(c.leaf) or LINK_PATH_RE.search(c.leaf))]
    seen: set[str] = set()
    return [c for c in [*picked, *extra] if not (c.path in seen or seen.add(c.path))][:MAX_TEXT_CANDIDATES + 8]


def auto_display(schema: list[dict[str, str]], sample: dict[str, list[Any]] | None = None) -> Display | None:
    """Pick readable fields from a typed table's schema and (ideally) a sample of its values."""
    return choose_display(flatten(schema), sample or {})


def build_sql(
    source: Source, display: Display, read: int | None = None, named: str | None = None
) -> tuple[str, list[tuple[str, ValueField]]]:
    """SQL for a display spec, plus the (alias, field) pairs to read back.

    ``read`` picks that many rows before any expression runs: DuckDB would otherwise clean the title of
    every row of a register and only then sort. ``named`` leaves out rows where this expression is blank.
    """
    slots: list[tuple[str, ValueField]] = [("title", display.title)]
    for name in ("subtitle", "value", "date", "badge", "link"):
        field = getattr(display, name)
        if field is not None:
            slots.append((name, field))
    slots.extend((f"meta{i}", field) for i, field in enumerate(display.meta))
    select = ", ".join(f"{column_expr(field)} AS {quote_ident(alias)}" for alias, field in slots)
    table = quote_ident(source.typed_table)
    conditions = [display.where] if display.where else []
    if named:
        conditions.append(f"nullif(trim(CAST(({named}) AS VARCHAR)), '') IS NOT NULL")
    rows = f"FROM {table}"
    if conditions:
        rows += " WHERE " + (conditions[0] if len(conditions) == 1 else " AND ".join(f"({c})" for c in conditions))
    order = display.order_by or (column_expr(display.date) if display.date and display.date.format in {"date", "datetime", "ago"} else None)
    if order and not re.search(r"\b(asc|desc)\b", order, re.I):
        order += " DESC NULLS LAST"
    sort = f" ORDER BY {order}" if order else ""
    if read:
        rows = f"FROM (SELECT * {rows}{sort} LIMIT {read}) AS {table}"
    sql = f"SELECT {select} {rows}{sort}"
    return sql, slots


def _field_meta(field: ValueField) -> dict[str, Any]:
    return {
        "label": field.label.model_dump() if field.label else None,
        "format": field.format,
        "unit": field.unit,
        "digits": field.digits,
        "map": {k: m.model_dump() for k, m in field.map.items()} if field.map else None,
        "better": field.better,
    }


def _preview_rows(lake: Lake, source: Source, spec: Display) -> tuple[list[tuple[str, ValueField]], list[str], list[Any]]:
    """The rows a preview shows. In a masked source the data policy blanks people's names, and a card
    without a name tells a visitor nothing: extra rows are read, and the nameless ones left out."""
    limit = spec.limit or PREVIEW_ITEMS
    if source.id not in lake.policy.masked_ids:
        sql, slots = build_sql(source, spec)
        result = lake.query(sql, limit=limit)
        return slots, result["columns"], result["rows"]
    columns = {column["column"] for column in lake.schema(source.typed_table)}
    name = quote_ident(spec.title.key) if spec.title.key in columns else column_expr(spec.title)
    for read, named in ((limit * SPARE_ROWS, None), (WIDER_READ, None), (limit * SPARE_ROWS, name)):
        sql, slots = build_sql(source, spec, read=read, named=named)
        result = lake.query(sql, limit=read)
        title = result["columns"].index("title")
        found = [row for row in result["rows"] if str(row[title] if row[title] is not None else "").strip()]
        if len(found) >= limit or len(result["rows"]) < read:
            break
    return slots, result["columns"], found[:limit]


def render_preview(lake: Lake, source: Source, display: Display | None = None) -> dict[str, Any]:
    """Readable items for a source page. Raises lake query errors to the caller."""
    auto = False
    spec = display or source.display
    if spec is None:
        schema = lake.schema(source.typed_table)
        if schema:
            columns = flatten(schema)
            spec = choose_display(columns, sample_values(lake, source, sample_columns(columns)))
        auto = True
    if spec is None:
        return {"kind": "cards", "items": [], "auto": auto}
    slots, columns, rows = _preview_rows(lake, source, spec)
    items = []
    for row in rows:
        record = {c: readable(v) for c, v in zip(columns, row)}
        item: dict[str, Any] = {"title": record.get("title")}
        for alias, field in slots:
            if alias == "title":
                continue
            value = record.get(alias)
            if isinstance(value, str) and value.strip().lower() in NULLISH:
                value = None
            if alias.startswith("meta"):
                # keep empty meta slots in tables so columns stay aligned; cards skip them
                if value not in (None, "") or spec.kind == "table":
                    item.setdefault("meta", []).append({"value": value, **_field_meta(field)})
            elif value not in (None, ""):
                item[alias] = {"value": value, **_field_meta(field)}
        items.append(item)
    # the title column's own label and code->word map (table header, currency names in English, …)
    return {"kind": spec.kind, "items": items, "auto": auto, "title_field": _field_meta(spec.title)}


def preview_or_unavailable(lake: Lake, source: Source) -> dict[str, Any]:
    """The source page preview; a failing query becomes a quiet "unavailable", never an error."""
    try:
        return render_preview(lake, source)
    except (QueryRejected, QueryFailed, QueryTimeout) as exc:
        log.warning("preview %s failed: %s", source.id, exc)
        return {"kind": "cards", "items": [], "unavailable": True}
