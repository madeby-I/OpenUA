"""Look for personal data that the data policy still lets through, source by source.

Usage:  .venv/bin/python scripts/scan_personal.py --lake COPY_OF/lake.duckdb [--rows 2000] [--json out.json]

For every source the policy shows, a sample of its records (at most --rows, the same sample each run) is
masked exactly as the API masks it, and every text value is checked for: names of people (a surname,
first name and patronymic, or a surname with initials), sole traders ("ФОП …"), e-mail addresses at
personal mail services, and mobile phone numbers. Hits are reported per source and field with a count
and a shortened example, so a person can decide what goes into catalog/policy.json. Officials named in
their public role and an institution's own contacts may stay; that judgement is not automated.

Open a copy of the lake: the file is opened read-only, but DuckDB allows one process per file.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from collections import defaultdict
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import duckdb  # noqa: E402
import orjson  # noqa: E402

from openua.catalog import Catalog  # noqa: E402

_LETTER = "а-яіїєґ'’ʼ-"
CHECKS: dict[str, re.Pattern[str]] = {
    "full name": re.compile(
        rf"(?i)(?<![{_LETTER}])[{_LETTER}]{{2,}}\s+[{_LETTER}]{{2,}}\s+[{_LETTER}]+(ович|евич|йович|івна|ївна|овна|ївич|ьович)(?![{_LETTER}])"
    ),
    # "of Ivan Petrenko": names change their endings inside a sentence. Capitals are required, since many
    # ordinary adjectives end the same way.
    "full name, declined": re.compile(
        rf"(?:[А-ЯІЇЄҐ][а-яіїєґ'’ʼ-]+\s+){{2}}[А-ЯІЇЄҐ][а-яіїєґ'’ʼ-]*"
        rf"(?:(?:ович|евич|йович|ївич|ьович)(?:а|у|ем|ові)|(?:івн|ївн|овн)(?:и|і|у|ою))(?![{_LETTER}])"
    ),
    "surname and initials": re.compile(r"(?<![А-ЯІЇЄҐа-яіїєґ])[А-ЯІЇЄҐ][а-яіїєґ'’-]{2,}\s+[А-ЯІЇЄҐ]\.\s?[А-ЯІЇЄҐ]\.(?![А-ЯІЇЄҐа-яіїєґ])"),
    "sole trader": re.compile(r"(?i)(?<![а-яіїєґ])(фоп|флп|ф\.о\.п\.?|фізичн(?:а|ої|ій|ою) особ(?:а|и|і|ою)[\s-]*підприєм(?:ець|ця|цю|цем))(?![а-яіїєґ])"),
    "personal e-mail": re.compile(
        r"(?i)[\w.%+-]+@(gmail|googlemail|ukr|i|meta|bigmir|yahoo|hotmail|outlook|icloud|live|mail|yandex|rambler|email|online)"
        r"\.(com|net|ua|ru|com\.ua)\b"
    ),
    "mobile phone": re.compile(r"(?<!\d)(\+?38)?[\s(-]*0(39|50|63|66|67|68|73|9[1-9])[\s)-]*\d{3}[\s-]?\d{2}[\s-]?\d{2}(?!\d)"),
}


def walk(value: Any, path: str = "") -> list[tuple[str, str]]:
    """(field path, text) for every string in a record; list items share their list's path."""
    if isinstance(value, dict):
        return [hit for key, item in value.items() for hit in walk(item, f"{path}.{key}" if path else str(key))]
    if isinstance(value, list):
        return [hit for item in value for hit in walk(item, f"{path}[]")]
    return [(path, value)] if isinstance(value, str) and value.strip() else []


def shorten(text: str) -> str:
    """Enough of a hit to judge it, not enough to repeat it: the first letters of each word."""
    return " ".join(word[:3] + "…" if len(word) > 3 else word for word in text.split())[:60]


def scan_source(con: duckdb.DuckDBPyConnection, catalog: Catalog, source_id: str, rows: int) -> dict[str, dict[str, Any]]:
    found: dict[str, dict[str, Any]] = defaultdict(lambda: {"count": 0, "examples": []})
    cursor = con.execute(
        f"SELECT data FROM (SELECT data FROM records WHERE source_id = ?) USING SAMPLE reservoir({int(rows)} ROWS) REPEATABLE (7)",
        [source_id],
    )
    while batch := cursor.fetchmany(500):
        for (data,) in batch:
            for path, text in walk(catalog.policy.mask(source_id, orjson.loads(data))):
                for check, pattern in CHECKS.items():
                    match = pattern.search(text)
                    if match:
                        entry = found[f"{path} · {check}"]
                        entry["count"] += 1
                        if len(entry["examples"]) < 2:
                            entry["examples"].append(shorten(match.group(0)))
    return dict(found)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--lake", type=Path, required=True, help="a copy of a lake file")
    parser.add_argument("--rows", type=int, default=2000, help="records sampled per source")
    parser.add_argument("--json", type=Path, help="also write the findings here")
    parser.add_argument("--only", nargs="*", help="only these sources")
    args = parser.parse_args(argv)
    catalog = Catalog.load(ROOT / "catalog")
    con = duckdb.connect(str(args.lake), read_only=True)
    con.execute("SET memory_limit = '2GB'")
    con.execute("SET threads = 3")
    report: dict[str, dict[str, Any]] = {}
    try:
        for source in catalog:
            if (args.only and source.id not in args.only) or not catalog.verdict(source).shown:
                continue
            hits = scan_source(con, catalog, source.id, args.rows)
            if hits:
                report[source.id] = hits
                for field, entry in sorted(hits.items(), key=lambda item: -item[1]["count"]):
                    print(f"{source.id:<48} {field:<50} {entry['count']:>5}  {' | '.join(entry['examples'])}")
    finally:
        con.close()
    if args.json:
        args.json.write_text(json.dumps(report, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    print(f"{len(report)} sources with possible personal data", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
