"""The bundled demo: a small, dated sample of open data that makes every topic page work offline.

``demo/`` in the repository holds one gzip'd JSON-lines snapshot per source (the same format the lake
archives every pull in), a ``manifest.json`` with the date and the licence of each source, and the
English translations of the texts in it. ``openua demo`` restores that into its own data folder and
serves the portal from it with the scheduler off, so a fresh clone works without keys or pulls.

Only sources that a public copy may carry in full go in: shown by the data policy, an open or public
licence, and no personal fields to hide. ``scripts/build_demo.py`` builds the folder from a lake.
"""

from __future__ import annotations

import gzip
import hashlib
import json
import logging
import os
import re
import shutil
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import duckdb

from .catalog import Catalog, Source
from .config import RESOURCES, default_data_dir, get_settings
from .lake import Lake, quote_ident
from .restore import restore

log = logging.getLogger("openua.demo")

DEMO_DIR = RESOURCES / "demo"
DEFAULT_DATA_DIR = default_data_dir() / "demo"
MANIFEST = "manifest.json"
TRANSLATIONS = "translations.json.gz"
SCHEMAS = "empty_tables.json"
ANSWERS = "answers.json.gz"
INSTALLED_MARKER = "demo-installed.json"
FULL_REDISTRIBUTION = "full"
TABLE_NAME = re.compile(r"^t_[a-z0-9_]+$")
UNSAFE_TYPE = re.compile(r";|'|--|/\*")  # a column type is never a second statement, a string or a comment


# Stricter than the policy, because the demo lives in git for good: contact details are blanked and rows
# that name a sole trader are dropped, even in sources the policy shows in full.
LEFT_OUT: dict[str, str] = {"nszu-primary-care-doctors": "names individual doctors"}
EMAIL = re.compile(r"[\w.%+-]+@[\w-]+(\.[\w-]+)+")
CONTACT_KEY = re.compile(r"phone|tel\b|fax|e-?mail|телефон|пошт|факс", re.IGNORECASE)
# A value that IS a sole trader ("ФОП Петренко І.І.", or the bare legal form), not text that mentions one.
_FORM = r"(?:ФОП|ФО-П|[Фф]ізична особа\s*[-–—]?\s*підприємець|ФІЗИЧНА ОСОБА\s*[-–—]?\s*ПІДПРИЄМЕЦЬ)"
SOLE_TRADER = re.compile(rf"^\s*{_FORM}\s*(?:$|[\"«„']?\s*[А-ЯІЇЄҐ][А-ЯІЇЄҐа-яіїєґ'’ʼ-]+)")


class DemoError(RuntimeError):
    """The demo folder is missing or does not match the catalog."""


def eligible(catalog: Catalog, source: Source) -> bool:
    """May this source's records ship in the public demo? (shown, freely redistributable, nothing hidden)"""
    verdict = catalog.verdict(source)
    return source.id not in LEFT_OUT and verdict.shown and verdict.redistribution == FULL_REDISTRIBUTION and not verdict.masks


def _blank_contacts(value: Any, key: str = "") -> Any:
    if isinstance(value, dict):
        return {k: _blank_contacts(v, str(k)) for k, v in value.items()}
    if isinstance(value, list):
        return [_blank_contacts(v, key) for v in value]
    if isinstance(value, str) and (EMAIL.search(value) or (CONTACT_KEY.search(key) and value.strip())):
        return None
    return value


def _names_a_sole_trader(value: Any) -> bool:
    if isinstance(value, dict):
        return any(_names_a_sole_trader(v) for v in value.values())
    if isinstance(value, list):
        return any(_names_a_sole_trader(v) for v in value)
    return isinstance(value, str) and bool(SOLE_TRADER.match(value))


def minimise(record: dict[str, Any]) -> dict[str, Any] | None:
    """The record as the demo ships it: contact details blanked, None when it is about a sole trader."""
    if _names_a_sole_trader(record):
        return None
    return _blank_contacts(record)


@dataclass(frozen=True)
class Manifest:
    """What ``demo/manifest.json`` says: when the sample was taken and what is in it."""

    data_as_of: str  # ISO date of the newest pull in the sample (Kyiv time)
    built_at: str
    sources: dict[str, dict[str, Any]]

    @classmethod
    def load(cls, demo_dir: Path) -> Manifest:
        path = demo_dir / MANIFEST
        if not path.is_file():
            raise DemoError(f"no demo dataset at {demo_dir} (expected {MANIFEST}); see demo/README.md")
        raw = json.loads(path.read_text(encoding="utf-8"))
        try:
            return cls(data_as_of=raw["data_as_of"], built_at=raw["built_at"], sources=dict(raw["sources"]))
        except KeyError as exc:
            raise DemoError(f"{path} is missing {exc}") from exc

    def fingerprint(self) -> str:
        return f"{self.built_at}|{len(self.sources)}"

    def taken_at(self) -> str | None:
        """The newest pull in the sample (UTC), the date the pages put on it."""
        return max((source["pulled_at"] for source in self.sources.values() if source.get("pulled_at")), default=None)


def answer_key(sql: str) -> str:
    """Names one page query: its text, spacing aside."""
    return hashlib.sha256(" ".join(sql.split()).encode("utf-8")).hexdigest()[:16]


@dataclass(frozen=True)
class Answers:
    """What each page query returned on the full data the day the sample was taken.

    The sample holds only the newest rows of a large source and leaves some sources out, so counting it
    again would give wrong totals (a register that is not here would count 0), and "the last 7 days"
    would be empty a week later. A query is here with its rows and dates, or with None: not in the demo.
    """

    items: dict[str, dict[str, Any] | None] = field(default_factory=dict)

    @classmethod
    def load(cls, folder: Path) -> Answers | None:
        path = folder / ANSWERS
        if not path.is_file():
            return None
        with gzip.open(path, "rt", encoding="utf-8") as handle:
            return cls(json.load(handle))

    def save(self, folder: Path) -> None:
        body = json.dumps(self.items, ensure_ascii=False, separators=(",", ":"), sort_keys=True).encode("utf-8")
        (folder / ANSWERS).write_bytes(gzip.compress(body, compresslevel=9, mtime=0))

    def has(self, sql: str) -> bool:
        return answer_key(sql) in self.items

    def get(self, sql: str) -> dict[str, Any] | None:
        return self.items.get(answer_key(sql))


def _installed(data_dir: Path, manifest: Manifest) -> bool:
    marker = data_dir / INSTALLED_MARKER
    if not marker.is_file() or not (data_dir / "lake.duckdb").is_file():
        return False
    try:
        return json.loads(marker.read_text(encoding="utf-8")).get("fingerprint") == manifest.fingerprint()
    except (OSError, ValueError):
        return False


def _copy_snapshots(demo_dir: Path, snapshots_dir: Path, ids: list[str]) -> None:
    for source_id in ids:
        target = snapshots_dir / source_id
        target.mkdir(parents=True, exist_ok=True)
        for snapshot in sorted((demo_dir / "snapshots" / source_id).glob("*.jsonl.gz")):
            shutil.copy2(snapshot, target / snapshot.name)


def _copy_answers(demo_dir: Path, data_dir: Path) -> None:
    """Every time, also over an installed sample: answers are found by the text of a query, and a release may
    write a query differently without a new sample."""
    if (demo_dir / ANSWERS).is_file():
        shutil.copy2(demo_dir / ANSWERS, data_dir / ANSWERS)


def _create_empty_tables(demo_dir: Path, db_path: Path) -> int:
    """Column-only tables for sources a page reads but the demo may not carry (no rows ever ship for them)."""
    path = demo_dir / SCHEMAS
    if not path.is_file():
        return 0
    schemas: dict[str, list[list[str]]] = json.loads(path.read_text(encoding="utf-8"))
    created = 0
    con = duckdb.connect(str(db_path))
    try:
        for table, columns in schemas.items():
            if not TABLE_NAME.match(table) or not columns or any(UNSAFE_TYPE.search(kind) for _, kind in columns):
                log.warning("demo: empty table %s skipped: unexpected name or column type", table)
                continue
            body = ", ".join(f"{quote_ident(name)} {kind}" for name, kind in columns)
            try:
                con.execute(f"CREATE TABLE IF NOT EXISTS {quote_ident(table)} ({body})")
                created += 1
            except duckdb.Error as exc:
                log.warning("demo: empty table %s skipped: %s", table, exc)
    finally:
        con.close()
    return created


def _import_translations(demo_dir: Path, translations_path: Path) -> int:
    path = demo_dir / TRANSLATIONS
    if not path.is_file():
        return 0
    from .translate import Store

    with gzip.open(path, "rt", encoding="utf-8") as handle:
        rows = json.load(handle)
    store = Store(translations_path)
    try:
        saved, _ = store.import_rows(rows, engine="demo")
    finally:
        store.close()
    return saved


def taken_at(data_dir: Path) -> str | None:
    """When the demo in ``data_dir`` was sampled; None for a real lake (it has no marker)."""
    try:
        return json.loads((data_dir / INSTALLED_MARKER).read_text(encoding="utf-8")).get("taken_at")
    except (OSError, ValueError):
        return None


# What a demo never does: use another lake, push, or start the translation engine.
ENV_OFF = ("OPENUA_DB", "OPENUA_PUSH_URL", "OPENUA_PUSH_KEY", "OPENUA_PUSH_KEY_FILE", "OPENUA_TRANSLATE")


def use_folder(data_dir: Path, port: int | None = None) -> None:
    """Point every setting of this process at the demo folder; no scheduler, no pushes, no translation engine."""
    for name in ENV_OFF:
        os.environ.pop(name, None)
    os.environ["OPENUA_DATA_DIR"] = str(data_dir)
    os.environ["OPENUA_SCHEDULER"] = "0"
    if port:
        os.environ["OPENUA_PORT"] = str(port)
        os.environ.pop("OPENUA_API_URL", None)
    get_settings.cache_clear()


def install(demo_dir: Path, data_dir: Path, catalog: Catalog, force: bool = False) -> dict[str, Any]:
    """Restore the demo into ``data_dir`` (skipped when the same build is there already).

    Returns {"sources", "records", "translations", "data_as_of", "skipped"}. Sources the catalog no
    longer knows, or that the data policy no longer allows, are left out rather than shown.
    """
    manifest = Manifest.load(demo_dir)
    if not force and _installed(data_dir, manifest):
        _copy_answers(demo_dir, data_dir)
        return {"sources": len(manifest.sources), "records": None, "translations": None,
                "data_as_of": manifest.data_as_of, "skipped": True}
    if (data_dir / "lake.duckdb").exists() and not (data_dir / INSTALLED_MARKER).exists():
        # Never overwrite a real lake: the demo only ever replaces a lake it installed itself.
        raise DemoError(f"{data_dir} holds a lake that is not the demo's; choose another folder with --data-dir")
    if data_dir.exists():
        for name in ("lake.duckdb", "lake.duckdb.wal", "translations.sqlite", ANSWERS, INSTALLED_MARKER):
            (data_dir / name).unlink(missing_ok=True)
        if (data_dir / "snapshots").is_dir():
            shutil.rmtree(data_dir / "snapshots")
    data_dir.mkdir(parents=True, exist_ok=True)
    # Claimed before anything is written: a process stopped half way leaves a folder that is installed again.
    (data_dir / INSTALLED_MARKER).write_text("{}\n", encoding="utf-8")
    ids = [sid for sid in manifest.sources if (s := catalog.get(sid)) is not None and eligible(catalog, s)]
    dropped = sorted(set(manifest.sources) - set(ids))
    if dropped:
        log.warning("demo: left out %d sources the catalog or the data policy no longer allows: %s", len(dropped), dropped)
    _copy_snapshots(demo_dir, data_dir / "snapshots", ids)
    lake = Lake(data_dir / "lake.duckdb", data_dir / "snapshots", policy=catalog.policy)
    try:
        results = restore(lake, catalog, ids)
    finally:
        lake.close()
    failed = [r for r in results if r.get("error")]
    if failed:
        raise DemoError(f"demo restore failed for {len(failed)} sources, first: {failed[0]['source_id']}: {failed[0]['error']}")
    _create_empty_tables(demo_dir, data_dir / "lake.duckdb")
    translations = _import_translations(demo_dir, data_dir / "translations.sqlite")
    _copy_answers(demo_dir, data_dir)
    (data_dir / INSTALLED_MARKER).write_text(json.dumps({"fingerprint": manifest.fingerprint(), "taken_at": manifest.taken_at()}) + "\n", encoding="utf-8")
    return {"sources": len(results), "records": sum(r["records"] for r in results), "translations": translations,
            "data_as_of": manifest.data_as_of, "skipped": False}
