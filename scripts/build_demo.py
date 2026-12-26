"""Build demo/ (the bundled offline dataset) from a lake. Rerun it after views or the policy change.

Usage:  .venv/bin/python scripts/build_demo.py --lake COPY_OF/lake.duckdb [--translations COPY_OF/translations.sqlite]
                                               [--out demo] [--cap-kb 450] [--budget-mb 7.5]

Never point --lake at a lake a server is using: the file is opened read-only, but DuckDB allows one
process per file. Copy it first.

`--prune` only removes the sources the data policy no longer allows (after a policy change).

What goes in: every source a topic page reads that the demo may carry (openua.demo.eligible: shown by the
data policy, an open or public licence, no personal fields), newest rows first up to --cap-kb of JSON
per source. A source with a date column is cut by that date, so time series keep their latest periods.
The whole folder must stay under --budget-mb; the cap shrinks until it does.

Every page query is answered on the full lake and its answer shipped (openua.demo.Answers), so the pages
show true totals and never run dry as the sample ages. Where a query reads a source the demo may not
carry, only bare numbers are shipped, and only when the licence allows it; otherwise the page says so.
"""

from __future__ import annotations

import argparse
import datetime as dt
import gzip
import json
import re
import shutil
import sys
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import duckdb  # noqa: E402
import orjson  # noqa: E402
from fastapi.encoders import jsonable_encoder  # noqa: E402

from openua.asof import parse_period  # noqa: E402
from openua.catalog import Catalog, Source  # noqa: E402
from openua.demo import (  # noqa: E402
    ANSWERS,
    FULL_REDISTRIBUTION,
    LEFT_OUT,
    MANIFEST,
    SCHEMAS,
    TRANSLATIONS,
    Answers,
    answer_key,
    eligible,
    install,
    minimise,
)
from openua.lake import Lake, QueryFailed, QueryRejected, QueryTimeout, quote_ident  # noqa: E402
from openua.policy import TYPED_TABLE_RE  # noqa: E402
from openua.translate import text_hash  # noqa: E402
from openua.views import CONVERSION_SOURCE, Block, ViewService, load_hubs  # noqa: E402

KYIV = ZoneInfo("Europe/Kyiv")
SNAPSHOT_FORMAT = "%Y%m%dT%H%M%S"
DATE_NAME = re.compile(r"^dt$|_dt$|date|period|month|year|time|day|week|quarter|дата|період|рік|місяць", re.I)
DATE_FORMATS = "['%d.%m.%Y %H:%M:%S', '%d.%m.%Y %H:%M', '%d.%m.%Y', '%d/%m/%Y', '%Y%m%d', '%Y-%m', '%Y%m', '%m.%Y', '%Y']"
MOSTLY = 0.9  # share of values that must read as a time for a column to order the rows
SHRINK = 0.8  # cap multiplier per retry when the folder is over budget


def connect(lake: Path) -> duckdb.DuckDBPyConnection:
    con = duckdb.connect(str(lake), read_only=True)
    con.execute("SET memory_limit = '2GB'")
    con.execute("SET threads = 3")
    return con


def page_sources(catalog: Catalog) -> list[str]:
    """Every catalog source a topic page reads, in a stable order."""
    wanted: dict[str, None] = {}
    for hub in load_hubs(ROOT / "views"):
        for view in hub.views:
            wanted.update((source_id, None) for source_id in view.sources if catalog.get(source_id) is not None)
    return list(wanted)


def table_schema(con: duckdb.DuckDBPyConnection, table: str) -> list[list[str]]:
    """[[column, type], ...] of a typed table, or [] when the lake has none."""
    try:
        return [[name, kind] for name, kind, *_ in con.execute(f"DESCRIBE {quote_ident(table)}").fetchall()]
    except duckdb.Error:
        return []


def as_time(column: str) -> str:
    """SQL reading a JSON field as a time, however the publisher writes it (NULL when it is not one)."""
    text = f"replace(trim(json_extract_string(data, {json_path(column)})), '-M', '-')"
    return (f"coalesce(TRY_CAST({text} AS TIMESTAMP), TRY_STRPTIME({text}, {DATE_FORMATS}), "
            f"CASE WHEN regexp_full_match({text}, '1[0-9]{{9}}') THEN make_timestamp(CAST({text} AS BIGINT) * 1000000) END)")


def latest_rows(con: duckdb.DuckDBPyConnection, table: str, shown: str = "FALSE") -> str:
    """A subquery with the rows of the last pull as JSON in ``data``, their ``place`` in it and whether they are ``shown``.

    It reads the table the pages read. ``records`` also keeps what earlier pulls had and the last one no longer
    has: closed tenders, last month's file under other column names.
    """
    columns = [name for name, _ in table_schema(con, table) if not name.startswith("_")]
    packed = ", ".join(f"{quote_ident(name)} := {quote_ident(name)}" for name in columns)
    data = "data" if columns == ["data"] else f"to_json(struct_pack({packed}))"
    return f"(SELECT {data} AS data, row_number() OVER () AS place, coalesce({shown}, FALSE) AS shown FROM {quote_ident(table)})"


def shown_rule(con: duckdb.DuckDBPyConnection, source: Source) -> str:
    """The condition for the rows this source's own page shows, so the cap never cuts exactly those."""
    where = source.display.where if source.display else None
    if not where:
        return "FALSE"
    try:
        con.execute(f"SELECT ({where}) FROM {quote_ident(source.typed_table)} LIMIT 0")
    except duckdb.Error:  # it looks something up in a source this lake does not have
        return "FALSE"
    return f"({where})"


def order_expr(con: duckdb.DuckDBPyConnection, table: str) -> str:
    """Newest-first ordering for a source: by the columns that hold dates, else in the publisher's own order.

    A column counts when its type is a date, or its name sounds like one and nearly every value reads as
    a time. Text order would put 26.02 after 25.12 and, in "202611" columns named "dt", find no date at all.
    """
    columns = [(name, kind) for name, kind in table_schema(con, table) if not name.startswith("_")]
    maybe = [name for name, kind in columns if kind.startswith(("DATE", "TIMESTAMP")) or DATE_NAME.search(name)]
    maybe.sort(key=lambda name: not DATE_NAME.search(name))
    order: list[str] = []
    for name in maybe:
        read, filled = con.execute(
            f"SELECT count({as_time(name)}), count(json_extract_string(data, {json_path(name)})) FROM {latest_rows(con, table)}").fetchone()
        if filled and read >= filled * MOSTLY:
            order.append(f"{as_time(name)} DESC NULLS LAST")
        elif filled:  # a month number beside a year, "2026-Q3"
            order.append(f"TRY_CAST(json_extract_string(data, {json_path(name)}) AS INTEGER) DESC NULLS LAST")
            order.append(f"json_extract_string(data, {json_path(name)}) DESC NULLS LAST")
    return ", ".join([*order, "place"])


def json_path(column: str) -> str:
    return "'$.\"" + column.replace("'", "''").replace('"', '\\"') + "\"'"


def write_source(con: duckdb.DuckDBPyConnection, catalog: Catalog, source_id: str, out: Path, cap: int) -> dict[str, Any] | None:
    """Write one source's newest rows (up to ``cap`` bytes of JSON) as a snapshot; None when it has no data."""
    source = catalog.require(source_id)
    state = con.execute("SELECT last_success_at FROM source_state WHERE source_id = ?", [source_id]).fetchone()
    if not state or state[0] is None:
        return None
    pulled: dt.datetime = state[0]
    latest = latest_rows(con, source.typed_table, shown_rule(con, source))
    order = "shown DESC, " + order_expr(con, source.typed_table)
    cursor = con.cursor()
    cursor.execute(
        "SELECT data FROM (SELECT data, sum(length(data::VARCHAR)) OVER (ORDER BY " + order + " ROWS UNBOUNDED PRECEDING) "
        "- length(data::VARCHAR) AS before FROM " + latest + ") WHERE before <= ? ",
        [cap],
    )
    folder = out / "snapshots" / source_id
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"{pulled:{SNAPSHOT_FORMAT}}.jsonl.gz"
    rows = dropped = 0
    with gzip.open(path, "wb", compresslevel=9) as handle:
        while batch := cursor.fetchmany(2000):
            for (data,) in batch:
                record = minimise(catalog.policy.mask(source_id, orjson.loads(data)))  # mask: a no-op here, kept as a guard
                if record is None:
                    dropped += 1
                    continue
                handle.write(orjson.dumps(record, option=orjson.OPT_SORT_KEYS) + b"\n")
                rows += 1
    cursor.close()
    total = con.execute(f"SELECT count(*) FROM {quote_ident(source.typed_table)}").fetchone()[0]
    return {"rows": rows, "rows_dropped": dropped, "rows_upstream": total, "pulled_at": pulled.isoformat() + "Z", "bytes": path.stat().st_size,
            "licence": catalog.verdict(source).licence, "publisher": source.publisher,
            "name": source.name, "website": source.website, "license_text": source.license}


# ---------------------------------------------------------------------- what the pages say
ROWS_STAND_ALONE = {"cards", "list", "table"}  # each row is true on its own; a total or a ranking is not


def bare_numbers(rows: list[dict[str, Any]]) -> bool:
    """Only numbers, dates and blanks: a count from a source with personal fields that names nobody."""
    return all(value is None or isinstance(value, (bool, int, float, dt.date)) or (isinstance(value, str) and parse_period(value))
               for row in rows for value in row.values())


def reach(catalog: Catalog, sql: str) -> str:
    """What the demo may say about this query: "rows", "numbers", "part" (some of its sources) or "none"."""
    ids = {m.group(1).replace("_", "-") for m in TYPED_TABLE_RE.finditer(sql)}
    sources = [s for i in sorted(ids) if (s := catalog.get(i)) is not None]
    if all(eligible(catalog, s) for s in sources):
        return "rows"
    if all(s.id not in LEFT_OUT and (v := catalog.verdict(s)).shown and v.redistribution == FULL_REDISTRIBUTION for s in sources):
        return "numbers"
    return "part" if any(eligible(catalog, s) and s.id != CONVERSION_SOURCE for s in sources) else "none"


def ask_pages(views: ViewService, wanted: set[str]) -> dict[str, dict[str, Any] | None]:
    """Answers to every page query the demo may speak about in one of the ``wanted`` ways."""
    found: dict[str, dict[str, Any] | None] = {}
    for view_id in views.all_view_ids():
        view = views.shown(view_id)
        for item in [*([view.headline] if view and view.headline else []), *(view.blocks if view else [])]:
            kind = reach(views.catalog, item.sql)
            if kind not in wanted:
                continue
            key = answer_key(item.sql)
            found[key] = None
            if kind == "none" or (kind == "part" and not (isinstance(item, Block) and item.type in ROWS_STAND_ALONE)):
                continue
            try:
                rows, dating = views.read(item, view)
            except (QueryRejected, QueryFailed, QueryTimeout) as exc:
                print(f"no answer for {view_id}: {str(exc).splitlines()[0][:120]}")
                continue
            if (kind == "numbers" and not bare_numbers(rows)) or (kind == "part" and not rows):
                continue
            rows = [kept for row in rows if (kept := minimise(row)) is not None]
            found[key] = jsonable_encoder({"rows": rows, "dating": dating})
    return found


def full_answers(lake_path: Path, catalog: Catalog) -> dict[str, dict[str, Any] | None]:
    """The page answers that need the full lake (opened by the engine's own reader, so the policy applies)."""
    lake = Lake(lake_path, lake_path.parent / "demo-build-snapshots", policy=catalog.policy)
    try:
        return ask_pages(ViewService(ROOT / "views", lake, lambda: catalog, cache_seconds=0), {"rows", "numbers", "none"})
    finally:
        lake.close()


def sample_answers(out: Path, catalog: Catalog, scratch: Path) -> dict[str, dict[str, Any] | None]:
    """The rest: rows of the sources that are here, on pages that also read sources that are not."""
    lake = open_sample(out, catalog, scratch)
    try:
        return ask_pages(ViewService(ROOT / "views", lake, lambda: catalog, cache_seconds=0), {"part"})
    finally:
        lake.close()
        shutil.rmtree(scratch, ignore_errors=True)


def open_sample(out: Path, catalog: Catalog, scratch: Path) -> Lake:
    if scratch.exists():
        shutil.rmtree(scratch)
    install(out, scratch, catalog)
    return Lake(scratch / "lake.duckdb", scratch / "snapshots", policy=catalog.policy)


def shown_texts(out: Path, catalog: Catalog, scratch: Path) -> set[str]:
    """Hashes of the Ukrainian texts the demo's pages and source previews show.

    The sample is installed into ``scratch`` and every page rendered in this process; the translator
    queues each text it has no English for, and the queue is exactly the list of texts to ship.
    """
    from openua.display import preview_or_unavailable
    from openua.translate import Store, Translator

    lake = open_sample(out, catalog, scratch)
    store = Store(scratch / "wanted.sqlite")
    try:
        lake.refresh_public()
        views = ViewService(ROOT / "views", lake, lambda: catalog, cache_seconds=0, answers=Answers.load(scratch))
        translator = Translator(store)
        translator.hubs(views.list_hubs())
        for hub in views.hubs:
            translator.hub(views.hub(hub.id))
        for view_id in views.all_view_ids():
            translator.view(views.view(view_id))
        for source_id in json.loads((out / MANIFEST).read_text(encoding="utf-8"))["sources"]:
            translator.preview(preview_or_unavailable(lake, catalog.require(source_id)))
        return {text_hash(row["source"]) for row in store.export(status="queued")}
    finally:
        store.close()
        lake.close()
        shutil.rmtree(scratch, ignore_errors=True)


def write_translations(path: Path | None, wanted: set[str], out: Path) -> int:
    """Ship the finished English texts for ``wanted`` (hashes), taken from a full store."""
    keep: list[dict[str, Any]] = []
    if path is not None and path.is_file():
        from openua.translate import Store

        store = Store(path)
        try:
            rows = [r for r in store.export(status="done") if text_hash(r["source"]) in wanted]
        finally:
            store.close()
        keep = [{"source": r["source"], "english": r["english"], "kind": r["kind"], "engine": r["engine"]} for r in rows]
    with gzip.open(out / TRANSLATIONS, "wt", encoding="utf-8", compresslevel=9) as handle:
        json.dump(keep, handle, ensure_ascii=False, separators=(",", ":"))
    return len(keep)


def folder_bytes(folder: Path) -> int:
    return sum(p.stat().st_size for p in folder.rglob("*") if p.is_file())


def build(con: duckdb.DuckDBPyConnection, catalog: Catalog, out: Path, cap: int, translations: Path | None,
          answers: dict[str, dict[str, Any] | None]) -> dict[str, Any]:
    if (out / "snapshots").is_dir():
        shutil.rmtree(out / "snapshots")
    out.mkdir(parents=True, exist_ok=True)
    sources: dict[str, dict[str, Any]] = {}
    shared = [sid for sid in page_sources(catalog) if eligible(catalog, catalog.require(sid))]
    for source_id in shared:
        row = write_source(con, catalog, source_id, out, cap)
        if row is None or not row["rows"]:
            shutil.rmtree(out / "snapshots" / source_id, ignore_errors=True)
            continue
        sources[source_id] = row
    # Pages also read sources the demo may not carry; their empty tables (column names only, no rows)
    # keep a page that combines several sources working with the part that is here.
    schemas = {}
    for source_id in page_sources(catalog):
        if source_id not in sources and (columns := table_schema(con, catalog.require(source_id).typed_table)):
            schemas[catalog.require(source_id).typed_table] = columns
    (out / SCHEMAS).write_text(json.dumps(schemas, ensure_ascii=False, indent=0) + "\n", encoding="utf-8")
    newest = max(dt.datetime.fromisoformat(s["pulled_at"].rstrip("Z")) for s in sources.values())
    manifest = {
        "about": "A dated sample of open Ukrainian data for trying OpenUA offline. Not current: run the scheduler for live data.",
        "data_as_of": newest.replace(tzinfo=dt.UTC).astimezone(KYIV).date().isoformat(),
        "built_at": dt.datetime.now(dt.UTC).replace(microsecond=0).isoformat().replace("+00:00", "Z"),
        "cap_bytes_per_source": cap,
        "empty_tables": len(schemas),
        "answers": 0,
        "translations": 0,
        "sources": sources,
    }
    write_manifest(out, manifest)
    (out / TRANSLATIONS).unlink(missing_ok=True)
    (out / ANSWERS).unlink(missing_ok=True)
    scratch = out.parent / "data" / "demo-build"
    answers = {**answers, **sample_answers(out, catalog, scratch)}
    Answers(answers).save(out)
    manifest["answers"] = sum(answer is not None for answer in answers.values())
    manifest["translations"] = write_translations(translations, shown_texts(out, catalog, scratch), out)
    write_manifest(out, manifest)
    return manifest


def write_manifest(out: Path, manifest: dict[str, Any]) -> None:
    (out / MANIFEST).write_text(json.dumps(manifest, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    write_readme(out, manifest)


LICENCE_WORDS = {"open": "open licence", "public": "public information"}


def write_readme(out: Path, manifest: dict[str, Any]) -> None:
    """demo/README.md: the date, what is in the sample and under which terms (generated, never edited)."""
    sources = manifest["sources"]
    rows = sum(s["rows"] for s in sources.values())
    dropped = sum(s.get("rows_dropped", 0) for s in sources.values())
    lines = [
        "# Demo data",
        "",
        f"**A sample taken on {manifest['data_as_of']} (Kyiv time). It does not update.** "
        "`openua demo` serves it; `openua serve` with the scheduler on pulls live data instead.",
        "",
        f"Generated by `scripts/build_demo.py`; do not edit. {len(sources)} sources, {rows:,} records, "
        f"{manifest['translations']} English texts. Every source here is shown by the data policy, has an open "
        "licence or is public information, and has no personal fields to hide "
        "([DATA_POLICY.md](../docs/DATA_POLICY.md)). Large sources are cut to their newest rows "
        f"(at most {manifest['cap_bytes_per_source'] // 1024} KB of JSON each). The topic pages show what their "
        f"queries returned on the full data that day ({manifest['answers']} answers in `{ANSWERS}`), so their totals "
        "are the real ones; counting the tables here gives less. Pages that rest on sources the demo may not "
        f"carry say so: those tables are here with column names only ({manifest['empty_tables']} of them, no rows).",
        "",
        "The demo is stricter than the policy, because it stays in git: e-mail addresses and phone numbers "
        f"are blanked, rows that name a sole trader are left out ({dropped:,} rows), and so are "
        + ", ".join(f"`{sid}` ({why})" for sid, why in LEFT_OUT.items()) + ".",
        "",
        "| source | publisher | licence as stated | records (of) | pulled (UTC) |",
        "|---|---|---|---|---|",
    ]
    for s in sorted(sources.values(), key=lambda source: source["name"].lower()):
        name = s["name"].replace("|", "/")
        link = f"[{name}]({s['website']})" if s.get("website") else name
        stated = (s.get("license_text") or LICENCE_WORDS.get(s["licence"], s["licence"])).replace("|", "/")
        lines.append(f"| {link} | {(s.get('publisher') or '').replace('|', '/')} | {stated} | "
                     f"{s['rows']:,} ({s['rows_upstream']:,}) | {s['pulled_at'][:16].replace('T', ' ')} |")
    (out / "README.md").write_text("\n".join(lines) + "\n", encoding="utf-8")


def prune(con: duckdb.DuckDBPyConnection, catalog: Catalog, out: Path) -> list[str]:
    """Drop the sources the data policy no longer lets the demo carry, without rebuilding the rest.

    Their tables stay as columns only, so pages that read them still render the part that is here.
    """
    manifest = json.loads((out / MANIFEST).read_text(encoding="utf-8"))
    dropped = [sid for sid in manifest["sources"] if (s := catalog.get(sid)) is None or not eligible(catalog, s)]
    schemas = json.loads((out / SCHEMAS).read_text(encoding="utf-8"))
    for source_id in dropped:
        shutil.rmtree(out / "snapshots" / source_id, ignore_errors=True)
        del manifest["sources"][source_id]
        source = catalog.get(source_id)
        if source is not None and (columns := table_schema(con, source.typed_table)):
            schemas[source.typed_table] = columns
    (out / SCHEMAS).write_text(json.dumps(schemas, ensure_ascii=False, indent=0) + "\n", encoding="utf-8")
    manifest["empty_tables"] = len(schemas)
    answers = Answers.load(out)
    if answers is not None:
        for hub in load_hubs(ROOT / "views"):
            for item in [i for view in hub.views for i in (view.headline, *view.blocks) if i is not None]:
                answer = answers.get(item.sql)
                if answer and any(t.group(1).replace("_", "-") in dropped for t in TYPED_TABLE_RE.finditer(item.sql)) and not bare_numbers(answer["rows"]):
                    answers.items[answer_key(item.sql)] = None
        answers.save(out)
        manifest["answers"] = sum(answer is not None for answer in answers.items.values())
    write_manifest(out, manifest)
    return dropped


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--lake", type=Path, required=True, help="a copy of a lake file (opened read-only)")
    parser.add_argument("--translations", type=Path, help="translations.sqlite next to it (English texts)")
    parser.add_argument("--out", type=Path, default=ROOT / "demo")
    parser.add_argument("--cap-kb", type=int, default=450, help="JSON per source before compression")
    parser.add_argument("--budget-mb", type=float, default=7.5, help="the whole folder, compressed")
    parser.add_argument("--prune", action="store_true", help="only drop sources the policy no longer allows")
    args = parser.parse_args(argv)
    catalog = Catalog.load(ROOT / "catalog")
    answers = {} if args.prune else full_answers(args.lake, catalog)
    con = connect(args.lake)
    cap = args.cap_kb * 1024
    try:
        if args.prune:
            dropped = prune(con, catalog, args.out)
            print(f"dropped {len(dropped)} sources: {', '.join(dropped) or 'none'}")
            return 0
        while True:
            manifest = build(con, catalog, args.out, cap, args.translations, answers)
            size = folder_bytes(args.out)
            print(f"cap {cap // 1024} KB: {len(manifest['sources'])} sources, {size / 1e6:.2f} MB, "
                  f"{manifest['answers']} page answers, {manifest['translations']} translations, data as of {manifest['data_as_of']}")
            if size <= args.budget_mb * 1e6:
                return 0
            cap = int(cap * SHRINK)
    finally:
        con.close()


if __name__ == "__main__":
    sys.exit(main())
