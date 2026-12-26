"""English for the Ukrainian text inside the data: tender titles, headlines, names.

Page payloads are never changed in place. In English mode the portal shows ``<field>__en`` when a
row has it and the original otherwise, so every value keeps its Ukrainian original next to it.

Where the English comes from, in order:
  1. the fixed vocabulary (regions, cities, periods; ``openua/vocab.py``),
  2. the translation store, a small SQLite file ``$OPENUA_DATA_DIR/translations.sqlite``
     (text hash -> English, engine, date), filled by a background worker or ``openua translate --import``,
  3. for names (buyer, company, address…) the official romanisation, shown until a translation lands.
Anything not found is queued for the worker. Model output is validated before it is stored.
"""

from __future__ import annotations

import asyncio
import collections
import datetime as dt
import hashlib
import logging
import re
import sqlite3
import threading
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol

from .background import in_background
from .vocab import CYRILLIC, name_fallback, normalize
from .vocab import lookup as vocab_lookup

log = logging.getLogger("openua.translate")

MAX_ATTEMPTS = 3
MAX_TEXT_CHARS = 2000
SHOWN_CHARS = 300  # the portal shows the first 240 characters; texts over MAX_TEXT_CHARS are translated this far
MACHINE_ENGINES = frozenset({"ollama", "anthropic", "claude"})
TEXT_FORMATS = frozenset({None, "text", "badge", "code"})
# Fields that hold a name: romanised by the official table until a real translation exists.
NAME_KEY = re.compile(
    r"^(?:city|address|street|owner|provider|operator|company|firm|bank|network|chain|buyer|supplier|winner|"
    r"seller|filer|applicant|maker|tenant|leader|org|grantor|outlet|issuer|person|director|author|district|"
    r"hromada|station|crossing|customer|manager|who)$"
)
DIGITS = re.compile(r"\d+")


def has_cyrillic(value: Any) -> bool:
    return isinstance(value, str) and bool(CYRILLIC.search(value))


def text_hash(text: str) -> str:
    return hashlib.sha256(normalize(text).encode("utf-8")).hexdigest()[:32]


def shown_part(text: str) -> str:
    """Texts over the store limit: the part a reader sees, cut at a word, ending in '…' (others unchanged)."""
    if len(text) <= MAX_TEXT_CHARS:
        return text
    cut = text[:SHOWN_CHARS].rsplit(" ", 1)[0].rstrip(" ,;:—-")
    return f"{cut}…"


def kind_of(key: str) -> str:
    return "name" if NAME_KEY.match(key or "") else "text"


def validate(source: str, english: str | None) -> str | None:
    """Why an English text can't stand in for the original, or None when it can."""
    text = (english or "").strip()
    if not text:
        return "empty"
    if CYRILLIC.search(text):
        return "cyrillic"
    # every number in the original must survive: "2026", "150 т", "№3"
    missing = collections.Counter(DIGITS.findall(source)) - collections.Counter(DIGITS.findall(text))
    if missing:
        return "numbers"
    n = len(normalize(source))
    if len(text) > 3 * n + 30 or len(text) < 0.25 * n - 2:
        return "length"
    return None


def _now() -> str:
    return dt.datetime.now(dt.UTC).replace(microsecond=0).isoformat().replace("+00:00", "Z")


@dataclass(frozen=True)
class Pending:
    text: str
    kind: str
    attempts: int


# Which queued text the engine takes first: what a curated page shows, then the source previews.
PAGE, PREVIEW = 1, 0

SCHEMA = """
CREATE TABLE IF NOT EXISTS translations (
    hash TEXT PRIMARY KEY,
    source TEXT NOT NULL,
    kind TEXT NOT NULL DEFAULT 'text',
    english TEXT,
    engine TEXT,
    status TEXT NOT NULL,          -- queued | done | flagged
    attempts INTEGER NOT NULL DEFAULT 0,
    priority INTEGER NOT NULL DEFAULT 0,
    note TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS translations_status ON translations(status, created_at);
"""


class Store:
    """Thread-safe SQLite store: one row per distinct source text."""

    def __init__(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        self.path = path
        self._db = sqlite3.connect(str(path), check_same_thread=False, isolation_level=None)
        self._db.execute("PRAGMA journal_mode=WAL")
        self._db.executescript(SCHEMA)
        if "priority" not in {row[1] for row in self._db.execute("PRAGMA table_info(translations)")}:  # older store
            self._db.execute("ALTER TABLE translations ADD COLUMN priority INTEGER NOT NULL DEFAULT 0")
        self._lock = threading.Lock()

    def close(self) -> None:
        with self._lock:
            self._db.close()

    def lookup(self, texts: Iterable[str]) -> dict[str, tuple[str, str]]:
        """{original text: (English, engine)} for the texts that have a finished translation."""
        by_hash: dict[str, list[str]] = {}
        for text in texts:
            by_hash.setdefault(text_hash(text), []).append(text)
        found: dict[str, tuple[str, str]] = {}
        hashes = list(by_hash)
        with self._lock:
            for i in range(0, len(hashes), 500):
                chunk = hashes[i:i + 500]
                marks = ",".join("?" * len(chunk))
                for h, english, engine in self._db.execute(
                    f"SELECT hash, english, engine FROM translations WHERE status = 'done' AND hash IN ({marks})", chunk
                ):
                    for text in by_hash[h]:
                        found[text] = (english, engine)
        return found

    def enqueue(self, items: Iterable[tuple[str, str]], priority: int = PREVIEW) -> None:
        """Queue texts; one that waits already keeps its place unless ``priority`` moves it forward."""
        now = _now()
        rows = {text_hash(t): (text_hash(t), normalize(t), kind, priority, now, now) for t, kind in items if 0 < len(t) <= MAX_TEXT_CHARS}
        if not rows:
            return
        with self._lock:
            self._db.executemany(
                """INSERT INTO translations (hash, source, kind, status, priority, created_at, updated_at)
                   VALUES (?, ?, ?, 'queued', ?, ?, ?)
                   ON CONFLICT(hash) DO UPDATE SET priority = excluded.priority, created_at = excluded.created_at
                   WHERE status = 'queued' AND excluded.priority > priority""",
                list(rows.values()),
            )

    def pending(self, limit: int) -> list[Pending]:
        with self._lock:
            rows = self._db.execute(
                "SELECT source, kind, attempts FROM translations WHERE status = 'queued' "
                "ORDER BY priority DESC, attempts, created_at DESC LIMIT ?", (limit,)
            ).fetchall()
        return [Pending(*row) for row in rows]

    def pages_waiting(self) -> int:
        """Texts on curated pages that nobody has tried to translate yet."""
        with self._lock:
            return int(self._db.execute(
                "SELECT count(*) FROM translations WHERE status = 'queued' AND priority = ? AND attempts = 0", (PAGE,)
            ).fetchone()[0])

    def save(self, text: str, english: str, engine: str, kind: str = "text") -> None:
        reason = validate(text, english)
        if reason:
            raise ValueError(f"translation rejected ({reason}): {text[:80]!r}")
        now = _now()
        with self._lock:
            self._db.execute(
                """INSERT INTO translations (hash, source, kind, english, engine, status, created_at, updated_at)
                   VALUES (?, ?, ?, ?, ?, 'done', ?, ?)
                   ON CONFLICT(hash) DO UPDATE SET english = excluded.english, engine = excluded.engine,
                       status = 'done', note = NULL, updated_at = excluded.updated_at""",
                (text_hash(text), normalize(text), kind, english.strip(), engine, now, now),
            )

    def reject(self, text: str, reason: str) -> None:
        """One failed try; after MAX_ATTEMPTS the item is flagged and the original stays on the page."""
        with self._lock:
            self._db.execute(
                """UPDATE translations SET attempts = attempts + 1, note = ?, updated_at = ?,
                       status = CASE WHEN attempts + 1 >= ? THEN 'flagged' ELSE status END
                   WHERE hash = ? AND status = 'queued'""",
                (reason, _now(), MAX_ATTEMPTS, text_hash(text)),
            )

    def counts(self) -> dict[str, int]:
        out = {"queued": 0, "done": 0, "flagged": 0}
        with self._lock:
            for status, n in self._db.execute("SELECT status, COUNT(*) FROM translations GROUP BY status"):
                out[status] = n
        return out

    def engines(self) -> dict[str, int]:
        with self._lock:
            return dict(self._db.execute("SELECT engine, COUNT(*) FROM translations WHERE status = 'done' GROUP BY engine"))

    def export(self, status: str | None = None) -> list[dict[str, Any]]:
        sql = "SELECT source, kind, english, engine, status, note, updated_at FROM translations"
        params: tuple[Any, ...] = ()
        if status:
            sql += " WHERE status = ?"
            params = (status,)
        with self._lock:
            rows = self._db.execute(sql + " ORDER BY source", params).fetchall()
        keys = ("source", "kind", "english", "engine", "status", "note", "updated_at")
        return [dict(zip(keys, row)) for row in rows]

    def import_rows(self, rows: Iterable[dict[str, Any]], engine: str) -> tuple[int, list[tuple[str, str]]]:
        """Store every valid {source, english[, engine, kind]}; return (saved, [(source, reason)])."""
        saved, rejected = 0, []
        for row in rows:
            source, english = str(row.get("source") or ""), row.get("english")
            if not source or english is None:
                continue
            reason = validate(source, str(english))
            if reason:
                rejected.append((source, reason))
                continue
            self.save(source, str(english), engine=str(row.get("engine") or engine), kind=str(row.get("kind") or "text"))
            saved += 1
        return saved, rejected


# ------------------------------------------------------------------ payload annotation
class _Pass:
    """One payload: collect every Cyrillic text first, look them all up at once, then copy rows."""

    def __init__(self, store: Store | None, priority: int = PAGE) -> None:
        self.store = store
        self.priority = priority
        self.wanted: dict[str, str] = {}
        self.key_of: dict[str, str] = {}  # the value in the row -> the text that gets translated
        self.found: dict[str, tuple[str, str]] = {}
        self.machine = False

    def want(self, value: Any, kind: str) -> None:
        if has_cyrillic(value):
            key = self.key_of.setdefault(value, shown_part(value))
            self.wanted.setdefault(key, kind)

    def resolve(self) -> None:
        missing: dict[str, str] = {}
        for text, kind in self.wanted.items():
            english = vocab_lookup(text)
            if english is not None:
                self.found[text] = (english, "vocab")
            else:
                missing[text] = kind
        if self.store is not None and missing:
            try:
                stored = self.store.lookup(missing)
                self.found.update(stored)
                self.store.enqueue(((t, k) for t, k in missing.items() if t not in stored), self.priority)
            except sqlite3.Error as exc:  # a broken store must never break a page
                log.warning("translation store unavailable: %s", exc)
        for text, kind in missing.items():
            if text not in self.found and kind == "name":
                self.found[text] = (name_fallback(text), "romanize")

    def english(self, value: Any) -> str | None:
        hit = self.found.get(self.key_of.get(value, value)) if isinstance(value, str) else None
        if hit is None:
            return None
        if hit[1] in MACHINE_ENGINES:
            self.machine = True
        return hit[0]

    def add(self, row: dict[str, Any], keys: Iterable[str]) -> dict[str, Any]:
        """The row with English beside its texts; English the query itself wrote (``name AS crossing__en``) stays."""
        extra = {f"{k}__en": en for k in keys if not row.get(f"{k}__en") and (en := self.english(row.get(k))) is not None}
        return {**row, **extra} if extra else row


def _shows_text(field: dict[str, Any] | None, value: Any) -> bool:
    if not field or field.get("format") not in TEXT_FORMATS:
        return False
    mapped = field.get("map") or {}
    return str(value) not in mapped  # a map already has the English word


def _block_keys(block: dict[str, Any]) -> list[tuple[str, dict[str, Any]]]:
    keys = [(f["key"], f) for f in block.get("fields") or [] if f]
    card = block.get("card")
    if card:
        keys += [(card["title"], {"format": "text"})]
        if card.get("subtitle"):
            keys.append((card["subtitle"], {"format": "text"}))
        keys += [(f["key"], f) for f in [card.get("value"), card.get("date"), card.get("badge"), *(card.get("meta") or [])] if f]
    return keys


PREVIEW_SLOTS = ("subtitle", "value", "date", "badge")


class Translator:
    """Adds ``__en`` keys to API payloads (copies; cached payloads stay untouched)."""

    def __init__(self, store: Store | None) -> None:
        self.store = store

    def pages_waiting(self) -> int:
        return 0 if self.store is None else self.store.pages_waiting()

    # -------------------------------------------------- views
    def view(self, payload: dict[str, Any]) -> dict[str, Any]:
        p = _Pass(self.store)
        blocks = payload.get("blocks") or []
        for block in blocks:
            for row in block.get("rows") or []:
                for key, field in _block_keys(block):
                    if _shows_text(field, row.get(key)):
                        p.want(row.get(key), kind_of(key))
        self._want_headline(p, payload.get("headline"))
        p.resolve()
        out_blocks = []
        for block in blocks:
            keys = [k for k, f in _block_keys(block) if _shows_text(f, "\0")]
            out_blocks.append({**block, "rows": [p.add(row, keys) for row in block.get("rows") or []]})
        result = {**payload, "blocks": out_blocks, "headline": self._headline(p, payload.get("headline"))}
        return {**result, "machine_translated": p.machine}

    def hubs(self, hubs: list[dict[str, Any]]) -> list[dict[str, Any]]:
        p = _Pass(self.store)
        for hub in hubs:
            self._want_headline(p, hub.get("headline"))
        p.resolve()
        return [{**hub, "headline": self._headline(p, hub.get("headline"))} for hub in hubs]

    def hub(self, payload: dict[str, Any]) -> dict[str, Any]:
        p = _Pass(self.store)
        tiles = payload.get("tiles") or []
        for tile in tiles:
            self._want_headline(p, tile.get("headline"))
        p.resolve()
        return {**payload, "tiles": [{**tile, "headline": self._headline(p, tile.get("headline"))} for tile in tiles]}

    @staticmethod
    def _want_headline(p: _Pass, head: dict[str, Any] | None) -> None:
        if head and _shows_text(head.get("field"), head.get("value")):
            p.want(head.get("value"), kind_of((head.get("field") or {}).get("key", "")))

    @staticmethod
    def _headline(p: _Pass, head: dict[str, Any] | None) -> dict[str, Any] | None:
        if not head or not _shows_text(head.get("field"), head.get("value")):
            return head
        return p.add(head, ["value"])

    # -------------------------------------------------- source previews
    def preview(self, payload: dict[str, Any]) -> dict[str, Any]:
        p = _Pass(self.store, PREVIEW)
        items = payload.get("items") or []
        title_field = payload.get("title_field") or {"format": "text"}
        for item in items:
            if _shows_text(title_field, item.get("title")):
                p.want(item.get("title"), "text")
            for part in self._parts(item):
                if _shows_text(part, part.get("value")):
                    p.want(part.get("value"), "text")
        p.resolve()
        out = []
        for item in items:
            new = p.add(item, ["title"]) if _shows_text(title_field, item.get("title")) else dict(item)
            for slot in PREVIEW_SLOTS:
                if isinstance(item.get(slot), dict):
                    new[slot] = self._part(p, item[slot])
            if item.get("meta"):
                new["meta"] = [self._part(p, m) for m in item["meta"]]
            out.append(new)
        return {**payload, "items": out, "machine_translated": p.machine}

    @staticmethod
    def _parts(item: dict[str, Any]) -> list[dict[str, Any]]:
        return [item[s] for s in PREVIEW_SLOTS if isinstance(item.get(s), dict)] + list(item.get("meta") or [])

    @staticmethod
    def _part(p: _Pass, part: dict[str, Any]) -> dict[str, Any]:
        return p.add(part, ["value"]) if _shows_text(part, part.get("value")) else part


# ------------------------------------------------------------------ background worker
class Engine(Protocol):
    name: str

    def translate(self, items: list[Pending]) -> list[str | None]: ...


class TranslationWorker:
    """Drains the queue in small batches through one engine. Off unless OPENUA_TRANSLATE is set."""

    def __init__(self, store: Store, engine: Engine, batch: int = 6, idle_seconds: float = 60.0) -> None:
        self.store = store
        self.engine = engine
        self.batch = batch
        self.idle_seconds = idle_seconds

    def run_once(self) -> tuple[int, int]:
        """Translate one batch; returns (saved, rejected). An engine failure leaves the batch queued."""
        queued = self.store.pending(self.batch)
        if not queued:
            return 0, 0
        # One bad text can spoil a whole batch, so a text that failed before gets the model to itself.
        queued = queued[:1] if queued[0].attempts else [item for item in queued if not item.attempts]
        settled = self._settle_from_vocabulary(queued)
        items = [item for item in queued if item.text not in settled]
        if not items:
            return len(settled), 0
        try:
            answers = self.engine.translate(items)
        except Exception as exc:  # noqa: BLE001 — the engine is an external process; try again later
            log.warning("translation engine %s failed: %s", self.engine.name, exc)
            return len(settled), 0
        saved, rejected = len(settled), 0
        for item, english in zip(items, answers):
            reason = validate(item.text, english)
            if reason:
                self.store.reject(item.text, reason)
                rejected += 1
                continue
            self.store.save(item.text, str(english), engine=self.engine.name, kind=item.kind)
            saved += 1
        return saved, rejected

    def _settle_from_vocabulary(self, items: list[Pending]) -> set[str]:
        """Items queued before the vocabulary learned them need no model."""
        settled = set()
        for item in items:
            english = vocab_lookup(item.text)
            if english is None:
                continue
            try:
                self.store.save(item.text, english, engine="vocab", kind=item.kind)
                settled.add(item.text)
            except ValueError:
                pass  # the model gets it instead
        return settled

    def drain(self, limit: int | None = None) -> tuple[int, int]:
        """Run batches until the queue is empty (or ``limit`` items were tried)."""
        total_saved = total_rejected = 0
        while limit is None or total_saved + total_rejected < limit:
            if not self.store.pending(1):
                break
            saved, rejected = self.run_once()
            if saved == rejected == 0:
                break  # engine down: stop instead of spinning
            total_saved, total_rejected = total_saved + saved, total_rejected + rejected
        return total_saved, total_rejected

    async def run_forever(self) -> None:
        while True:
            saved, rejected = await in_background(self.run_once)
            if saved or rejected:
                log.info("translated %d, rejected %d", saved, rejected)
                continue
            await asyncio.sleep(self.idle_seconds)


def originals(payload: Any) -> Any:
    """A copy without the English keys: what the copilot reads (it answers in English itself)."""
    if isinstance(payload, dict):
        return {k: originals(v) for k, v in payload.items() if not k.endswith("__en") and k != "machine_translated"}
    if isinstance(payload, list):
        return [originals(v) for v in payload]
    return payload
