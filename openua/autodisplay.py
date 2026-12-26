"""Pick readable fields for a source that has no curated ``display`` spec.

Works on the typed table's schema (nested STRUCT columns are flattened to dotted paths) and a
small sample of values, so ids, hashes and codes never become a card title.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

from .presentation import Display, Text, ValueField

MAX_DEPTH = 3
MAX_TEXT_CANDIDATES = 24
SAMPLE_ROWS = 40
NUMERIC_TYPES = ("DOUBLE", "FLOAT", "REAL", "BIGINT", "INTEGER", "SMALLINT", "TINYINT", "HUGEINT", "DECIMAL", "UBIGINT", "UINTEGER", "USMALLINT")

TITLE_RE = re.compile(r"(title|name|назв|найменуван|subject|headline|label|product|company|organi[sz]ation|entity|description|text|опис|тема|summary)", re.I)
PARTY_RE = re.compile(r"(buyer|seller|customer|procuring|entity|owner|author|publisher|company|organi[sz]ation|region|oblast|city|address|bidder|participant|contact|representative|identifier|legalName|область|місто|адреса|замовник|продавець|виконавець)", re.I)
EXACT_TITLE_RE = re.compile(r"^(title|name|назва|найменування|headline|subject|product_?name|full_?name)$", re.I)
PLACE_RE = re.compile(r"(region|oblast|city|address|locality|country|street|область|місто|адреса)", re.I)
DATE_RE = re.compile(r"(date|time|_at$|^at$|дата|updated|published|modified|created|pubdate|timestamp)", re.I)
DATE_PREFER_RE = re.compile(r"(modified|updated|published|pubdate|created|date$|^date|дата)", re.I)
VALUE_RE = re.compile(r"(amount|price|value|rate|sum|total|cost|obs_value|сума|ціна|вартість|qty|quantity|volume|balance|budget|salary|зарплат)", re.I)
STATUS_RE = re.compile(r"^(status|state|стан|статус|stage|type|category|kind)$", re.I)
ID_PATH_RE = re.compile(r"(^id$|_id$|[a-z]Id$|^id_|uuid|hash|^r030$|^key$|_key$|code$|Code$|koatuu|katottg|^_|guid|edrpou|єдрпоу|^lat|^lon|^lng|_lat$|_lon$|_lng$|latitude|longitude|scheme$|^x_|^meta|[a-z]Num$|_num$|^num$|number$|^geometry|^bbox)", re.I)
LINK_PATH_RE = re.compile(r"(^link$|^url$|_url$|url$|href|website|^web$)", re.I)
UK_LEAF = re.compile(r"^(uk_UA|uk|ua|ukr)$", re.I)
EN_LEAF = re.compile(r"^(en_US|en|en_GB)$", re.I)
ID_VALUE_RE = re.compile(r"^([0-9a-f]{12,}|[0-9a-f-]{32,36}|(?=\S*\d)[\w\-/.:#]{5,}|[\d\s\-/.:,+]+|https?://\S+)$", re.I)
URL_RE = re.compile(r"^https?://\S+$", re.I)
NULLISH = {"null", "none", "n/a", "na", "-", "—", "nan", "undefined"}

UK_WORDS = {
    "title": "Назва", "name": "Назва", "description": "Опис", "status": "Статус", "state": "Стан", "type": "Тип",
    "category": "Категорія", "date": "Дата", "date modified": "Змінено", "date published": "Опубліковано",
    "published": "Опубліковано", "updated": "Оновлено", "created": "Створено", "amount": "Сума", "value": "Сума",
    "price": "Ціна", "region": "Регіон", "city": "Місто", "address": "Адреса", "quantity": "Кількість",
    "count": "Кількість", "author": "Автор", "salary": "Зарплата", "company": "Компанія", "buyer": "Замовник",
    "seller": "Продавець", "total": "Разом", "rate": "Ставка", "unit": "Одиниця", "period": "Період",
    "published at": "Опубліковано", "pub date": "Опубліковано", "link": "Посилання", "url": "Посилання",
    "summary": "Коротко", "headline": "Заголовок", "source": "Джерело", "oblast": "Область",
    "phone": "Телефон", "email": "Пошта", "website": "Сайт", "start date": "Початок", "end date": "Кінець",
}


@dataclass(frozen=True)
class Column:
    path: str
    type: str

    @property
    def leaf(self) -> str:
        return self.path.rsplit(".", 1)[-1]

    @property
    def meaning(self) -> str:
        """The path without a trailing language leaf: 'title.uk_UA' -> 'title'."""
        parts = self.path.split(".")
        if len(parts) > 1 and (UK_LEAF.match(parts[-1]) or EN_LEAF.match(parts[-1])):
            parts = parts[:-1]
        return ".".join(parts)

    def is_text(self) -> bool:
        return self.type.startswith("VARCHAR")

    def is_number(self) -> bool:
        return self.type.startswith(NUMERIC_TYPES)

    def is_time(self) -> bool:
        return self.type.startswith(("TIMESTAMP", "DATE"))

    def id_like(self) -> bool:
        return any(ID_PATH_RE.search(part) for part in self.meaning.split("."))


def _split_top(text: str) -> list[str]:
    parts, depth, quoted, start = [], 0, False, 0
    for i, ch in enumerate(text):
        if ch == '"':
            quoted = not quoted
        elif not quoted and ch == "(":
            depth += 1
        elif not quoted and ch == ")":
            depth -= 1
        elif not quoted and depth == 0 and ch == ",":
            parts.append(text[start:i])
            start = i + 1
    parts.append(text[start:])
    return [p.strip() for p in parts if p.strip()]


def struct_fields(type_str: str) -> list[tuple[str, str]]:
    """'STRUCT(a VARCHAR, "b c" STRUCT(x INT))' -> [('a', 'VARCHAR'), ('b c', 'STRUCT(x INT)')]."""
    text = type_str.strip()
    if not text.upper().startswith("STRUCT(") or not text.endswith(")"):
        return []
    out = []
    for part in _split_top(text[7:-1]):
        if part.startswith('"'):
            end = part.find('"', 1)
            name, typ = part[1:end], part[end + 1:]
        else:
            name, _, typ = part.partition(" ")
        out.append((name, typ.strip()))
    return out


def flatten(schema: Sequence[dict[str, str]]) -> list[Column]:
    """Scalar leaves of a typed table, nested structs as dotted paths (lists, maps and JSON skipped)."""
    out: list[Column] = []

    def walk(path: str, typ: str, depth: int) -> None:
        upper = typ.upper()
        if upper.startswith("STRUCT(") and depth < MAX_DEPTH:
            for name, sub in struct_fields(typ):
                if "." not in name:
                    walk(f"{path}.{name}", sub, depth + 1)
        elif not upper.startswith(("STRUCT", "MAP", "JSON", "UNION")) and not upper.endswith("]"):
            out.append(Column(path, upper))

    for col in schema:
        name = col["column"]
        if name != "_fetched_at" and "." not in name:
            walk(name, col["type"], 0)
    return out


def human_value(value: Any) -> float:
    """1.0 for a phrase, ~0.6 for a word, 0 for ids, codes, numbers and URLs."""
    text = str(value).strip()
    if not text or text.lower() in NULLISH or len(text) < 3 or ID_VALUE_RE.match(text):
        return 0.0
    letters = sum(ch.isalpha() for ch in text)
    if letters / len(text) < 0.4:
        return 0.1
    return 1.0 if " " in text else 0.6


@dataclass(frozen=True)
class TextStats:
    score: float
    avg_len: float
    distinct: int
    urls: float


def text_stats(values: Sequence[Any]) -> TextStats:
    present = [v for v in values if v not in (None, "") and str(v).strip().lower() not in NULLISH]
    if not present:
        return TextStats(0.0, 0.0, 0, 0.0)
    coverage = len(present) / max(len(values), 1)
    score = sum(human_value(v) for v in present) / len(present) * coverage ** 0.5
    avg_len = sum(len(str(v)) for v in present) / len(present)
    urls = sum(bool(URL_RE.match(str(v).strip())) for v in present) / len(present)
    return TextStats(score, avg_len, len({str(v) for v in present}), urls)


def label_for(column: Column) -> Text:
    meaning = column.meaning.split(".")
    words = " ".join(meaning[-2:]) if len(meaning) > 1 and meaning[-1].lower() in {"name", "amount", "value"} else meaning[-1]
    spaced = re.sub(r"([a-zа-яії])([A-ZА-ЯІЇ])", r"\1 \2", words.replace("_", " ")).strip()
    english = (spaced[:1].upper() + spaced[1:].lower()) if spaced else column.path
    return Text(uk=UK_WORDS.get(english.lower(), UK_WORDS.get(meaning[-1].lower(), english)), en=english)


def field(column: Column, fmt: str = "text") -> ValueField:
    return ValueField(key=column.path, label=label_for(column), format=fmt)  # type: ignore[arg-type]


def text_candidates(columns: Sequence[Column]) -> list[Column]:
    texts = [c for c in columns if c.is_text() and not c.id_like() and not EN_LEAF.match(c.leaf)]
    texts.sort(key=lambda c: (not TITLE_RE.search(c.meaning), not UK_LEAF.match(c.leaf), c.path.count(".")))
    return texts[:MAX_TEXT_CANDIDATES]


def _title_rank(column: Column, stats: TextStats, rows: int) -> float:
    last = column.meaning.rsplit(".", 1)[-1]
    exact = bool(EXACT_TITLE_RE.match(last))
    rank = stats.score + (0.35 if TITLE_RE.search(column.meaning) else 0.0) + (0.45 if exact else 0.0)
    rank += (0.1 if UK_LEAF.match(column.leaf) else 0.0) - 0.07 * column.meaning.count(".")
    if STATUS_RE.match(column.leaf) or PARTY_RE.search(column.meaning):
        rank -= 0.25
    if stats.avg_len > 300:
        rank -= 0.1 if exact else 0.3
    if stats.avg_len < 4 or (rows > 3 and stats.distinct <= 1):
        rank -= 0.5
    return rank


def _same_values(a: list[Any], b: list[Any]) -> bool:
    pairs = [(x, y) for x, y in zip(a, b) if x not in (None, "")]
    return bool(pairs) and sum(str(x) == str(y) for x, y in pairs) / len(pairs) >= 0.8


def _pick_subtitle(readable: Sequence[Column], stats: dict[str, TextStats], title: Column) -> Column | None:
    parties = [c for c in readable if c.path != title.path and PARTY_RE.search(c.meaning) and stats[c.path].avg_len < 200 and stats[c.path].distinct > 1]
    parties.sort(key=lambda c: (bool(PLACE_RE.search(c.meaning)), not TITLE_RE.search(c.meaning), c.meaning.count(".")))
    return parties[0] if parties else None


def _pick_time(columns: Sequence[Column], used: set[str]) -> Column | None:
    times = [c for c in columns if c.path not in used and not c.id_like() and (c.is_time() or (c.is_text() and DATE_RE.search(c.leaf)))]
    times.sort(key=lambda c: (not c.is_time(), not DATE_PREFER_RE.search(c.leaf), c.path.count(".")))
    return times[0] if times else None


def _pick_number(columns: Sequence[Column], used: set[str]) -> Column | None:
    numbers = [c for c in columns if c.path not in used and c.is_number() and not c.id_like() and not re.search(r"(year|рік|^min|^max|number of|attempt|version|order|index|rank|page)", c.meaning, re.I)]
    numbers.sort(key=lambda c: (not VALUE_RE.search(c.meaning), c.path.count(".")))
    return numbers[0] if numbers else None


def choose_display(columns: Sequence[Column], sample: dict[str, list[Any]]) -> Display | None:
    """A readable card spec from flattened columns and a value sample keyed by path."""
    if not columns:
        return None
    rows = max((len(v) for v in sample.values()), default=0)
    stats = {path: text_stats(values) for path, values in sample.items()}
    by_path = {c.path: c for c in columns}
    readable = [by_path[p] for p, s in stats.items() if p in by_path and s.score >= 0.3 and s.urls < 0.5]
    readable.sort(key=lambda c: _title_rank(c, stats[c.path], rows), reverse=True)
    title = readable[0] if readable else next((c for c in columns if c.is_text() and not c.id_like()), columns[0])
    used = {title.path}
    subtitle = _pick_subtitle(readable, stats, title)
    used |= {subtitle.path} if subtitle else set()
    badge = next((c for p, s in stats.items() if (c := by_path.get(p)) and p not in used and not c.id_like() and STATUS_RE.match(c.leaf) and 1 <= s.distinct <= 15 and s.avg_len < 40), None)
    used |= {badge.path} if badge else set()
    date = _pick_time(columns, used)
    used |= {date.path} if date else set()
    value = _pick_number(columns, used)
    used |= {value.path} if value else set()
    link = next((by_path[p] for p, s in stats.items() if p in by_path and s.urls >= 0.8), None) or next((c for c in columns if LINK_PATH_RE.search(c.leaf) and c.is_text()), None)
    used |= {link.path} if link else set()
    shown = [sample.get(c.path, []) for c in (title, subtitle) if c]
    meta = [c for c in readable if c.path not in used and stats[c.path].avg_len < 120 and stats[c.path].distinct > 1
            and not any(_same_values(sample[c.path], other) for other in shown)][:3]
    return Display(
        title=field(title),
        subtitle=field(subtitle) if subtitle else None,
        value=field(value, "number") if value else None,
        date=field(date, "date") if date else None,
        badge=field(badge, "code") if badge else None,
        link=field(link, "link") if link else None,
        meta=[field(c) for c in meta],
        order_by=None,
    )
