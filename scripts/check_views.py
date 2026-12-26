"""Check topic-hub view files against the live API before they go live.

Usage:  .venv/bin/python scripts/check_views.py views/20-prices.json [more files…]
        .venv/bin/python scripts/check_views.py            # every file in views/ and views/families/
        .venv/bin/python scripts/check_views.py --show views/20-prices.json   # also print what users see

Validates each file with the same models the server uses, then runs every headline and block
query through POST /api/query on the running server (OPENUA_URL, default http://localhost:8790)
and checks the result has rows and the columns the fields need. Exit code 1 on any problem.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from openua.view_family import Family, expand  # noqa: E402
from openua.views import Block, Hub, View  # noqa: E402

BASE = os.environ.get("OPENUA_URL", "http://localhost:8790")
ICONS = {
    "coins", "tag", "gavel", "briefcase", "chart", "bolt", "home", "users", "truck", "shield", "globe", "news",
    "landmark", "heart", "wheat", "hammer", "city", "leaf", "book", "wifi", "spark", "car", "scale",
}


def query(sql: str, limit: int) -> dict[str, Any]:
    body = json.dumps({"sql": sql, "limit": limit})
    out = subprocess.run(
        ["curl", "-s", "-X", "POST", f"{BASE}/api/query", "-H", "content-type: application/json", "-d", body],
        capture_output=True, text=True, check=False,
    ).stdout
    try:
        return json.loads(out)
    except json.JSONDecodeError:
        return {"detail": out[:200] or "no response from server"}


def needed_keys(block: Block) -> set[str]:
    keys = {f.key for f in block.fields}
    if block.card:
        card = block.card
        keys |= {card.title} | {k for k in (card.subtitle, card.link) if k}
        keys |= {f.key for f in (card.value, card.date, card.badge) if f} | {f.key for f in card.meta}
    return keys


SHOW = False


def show_value(value: Any, fmt: str, unit: str, mapping: dict[str, Any] | None) -> str:
    if value is None:
        return "—"
    if mapping and str(value) in mapping:
        return mapping[str(value)]["uk"]
    if fmt in {"money", "number", "percent", "change"} and isinstance(value, (int, float)):
        return f"{value:,.2f}".replace(",", " ") + (f" {unit}" if unit else "") + (" %" if fmt == "percent" else "")
    text = str(value).replace("\n", " ")
    return (text[:90] + "…") if len(text) > 90 else text


def show_block(block: Block, result: dict[str, Any]) -> None:
    title = block.title.uk if block.title else ""
    print(f"      [{block.type}] {title}")
    cols = result["columns"]
    if block.card:
        c = block.card
        parts = [("title", c.title, "text", "", None), ("subtitle", c.subtitle, "text", "", None)]
        parts += [(n, f.key, f.format, f.unit, {k: v.model_dump() for k, v in f.map.items()} if f.map else None) for n, f in (("value", c.value), ("date", c.date), ("badge", c.badge)) if f]
        parts += [(f.label.uk if f.label else "meta", f.key, f.format, f.unit, None) for f in c.meta]
    else:
        parts = [(f.label.uk if f.label else f.key, f.key, f.format, f.unit, {k: v.model_dump() for k, v in f.map.items()} if f.map else None) for f in block.fields]
    for row in result["rows"][:4]:
        record = dict(zip(cols, row))
        cells = [f"{name}={show_value(record.get(key), fmt, unit, m)}" for name, key, fmt, unit, m in parts if key]
        print("        · " + " · ".join(cells))


def check_block(view: View, index: int, block: Block) -> list[str]:
    where = f"{view.id} block {index + 1} ({block.type})"
    result = query(block.sql, block.limit)
    if "rows" not in result:
        return [f"{where}: query failed: {result.get('detail')}"]
    if SHOW:
        show_block(block, result)
    problems = []
    missing = needed_keys(block) - set(result["columns"])
    if missing:
        problems.append(f"{where}: result lacks columns {sorted(missing)} (has {result['columns']})")
    if not result["rows"]:
        problems.append(f"{where}: no rows")
    if block.type == "stats" and len(result["rows"]) != 1:
        problems.append(f"{where}: stats must return exactly one row, got {len(result['rows'])}")
    if block.type == "bars" and result["rows"]:
        col = result["columns"].index(block.fields[1].key) if block.fields[1].key in result["columns"] else None
        if col is not None and not all(isinstance(r[col], (int, float)) for r in result["rows"]):
            problems.append(f"{where}: bar values must be numbers")
    return problems


def check_view(view: View, catalog_ids: set[str]) -> list[str]:
    problems = [f"{view.id}: unknown source {s!r}" for s in view.sources if s not in catalog_ids]
    if SHOW:
        print(f"   view {view.id} [{view.size}] {view.title.uk} — {view.summary.uk}")
    if view.headline:
        result = query(view.headline.sql, 1)
        if "rows" not in result:
            problems.append(f"{view.id} headline: query failed: {result.get('detail')}")
        elif not result["rows"] or view.headline.value.key not in result["columns"]:
            problems.append(f"{view.id} headline: no row or no column {view.headline.value.key!r}")
        elif result["rows"][0][result["columns"].index(view.headline.value.key)] is None:
            problems.append(f"{view.id} headline: value is null")
    for i, block in enumerate(view.blocks):
        problems += check_block(view, i, block)
    return problems


def check_file(path: Path, catalog_ids: set[str]) -> tuple[int, list[str]]:
    try:
        hub = Hub.model_validate(json.loads(path.read_text(encoding="utf-8")))
    except Exception as exc:  # noqa: BLE001 — report any parse/validation error as text
        return 0, [f"{path.name}: invalid: {exc}"]
    problems = [] if hub.icon in ICONS else [f"{path.name}: icon {hub.icon!r} not in {sorted(ICONS)}"]
    for view in hub.views:
        problems += check_view(view, catalog_ids)
    return len(hub.views), problems


def check_family(path: Path, catalog_ids: set[str]) -> tuple[int, list[str]]:
    """A family file: every page it expands to is checked like a hand-written one."""
    try:
        views = [View.model_validate(page) for page in expand(Family.model_validate(json.loads(path.read_text(encoding="utf-8"))))]
    except Exception as exc:  # noqa: BLE001 — report any parse/validation error as text
        return 0, [f"{path.name}: invalid: {exc}"]
    return len(views), [p for view in views for p in check_view(view, catalog_ids)]


def main(argv: list[str]) -> int:
    global SHOW
    SHOW = "--show" in argv
    files = [Path(a) for a in argv if a != "--show"] or [*sorted((ROOT / "views").glob("*.json")), *sorted((ROOT / "views" / "families").glob("*.json"))]
    catalog = json.loads(subprocess.run(["curl", "-s", f"{BASE}/api/catalog.json"], capture_output=True, text=True, check=False).stdout or "[]")
    catalog_ids = {s["id"] for s in catalog}
    failed = False
    for path in files:
        count, problems = (check_family if path.parent.name == "families" else check_file)(path, catalog_ids)
        status = "OK " if not problems else "BAD"
        print(f"{status} {path.name}: {count} views")
        for p in problems:
            print(f"    - {p}")
        failed |= bool(problems)
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
