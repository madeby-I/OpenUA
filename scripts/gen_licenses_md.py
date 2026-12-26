"""Generate docs/DATA_LICENSES.md from the catalog and catalog/policy.json (never edit it by hand).

Run:  .venv/bin/python scripts/gen_licenses_md.py
"""

from __future__ import annotations

import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from openua.catalog import Catalog  # noqa: E402
from openua.policy import REDISTRIBUTION as POLICY_REDISTRIBUTION  # noqa: E402

CLASSES = {
    "open": ("Open licence", "An explicit open licence (CC BY, CC0, ODbL, open government data)."),
    "public": ("Public information", "Published by a public body for everyone, without an explicit licence."),
    "noncommercial": ("Non-commercial", "Free to reuse, but not for commercial purposes."),
    "unofficial": ("Unofficial or proprietary", "A company's site or an undocumented endpoint, or terms that are not stated."),
}
REDISTRIBUTION = {
    "full": "records may be republished, with attribution",
    "noncommercial": "records may be republished for non-commercial use, with attribution",
    "figures-only": "only small figures with attribution and a link to the origin; no bulk records or downloads",
}
OFF = {
    "personal": "off: personal data",
    "robots": "off: robots.txt",
    "refused": "off: the site refuses automated requests",
    "wartime": "off: wartime safety",
}


def cell(text: str) -> str:
    return (text or "").replace("|", "/").replace("\n", " ").strip()


def main() -> None:
    catalog = Catalog.load(ROOT / "catalog")
    verdicts = {s.id: catalog.verdict(s) for s in catalog}
    counts = Counter(v.licence for v in verdicts.values())
    lines = [
        "# Data licences",
        "",
        f"Generated from `catalog/*.json` and `catalog/policy.json` by `scripts/gen_licenses_md.py`. "
        f"{len(catalog)} sources. See [DATA_POLICY.md](DATA_POLICY.md) for what OpenUA shows and why.",
        "",
        "| class | sources | what a public copy of OpenUA may carry |",
        "|---|---|---|",
    ]
    for key, (title, meaning) in CLASSES.items():
        rule = REDISTRIBUTION[POLICY_REDISTRIBUTION[key]]
        lines.append(f"| **{title}** — {meaning} | {counts.get(key, 0)} | {rule} |")
    lines += ["", "The class comes from the source's own licence text, the host, or a per-source decision in "
              "`catalog/policy.json`; unknown terms get the cautious class (unofficial).", ""]
    for key, (title, _) in CLASSES.items():
        rows = [s for s in catalog if verdicts[s.id].licence == key]
        if not rows:
            continue
        lines += [f"## {title} ({len(rows)})", "", "| source | publisher | licence as stated | note |", "|---|---|---|---|"]
        for source in sorted(rows, key=lambda s: s.id):
            verdict = verdicts[source.id]
            note = OFF.get(verdict.off or "", "personal details hidden" if verdict.masks else "")
            link = f"[{cell(source.name)}]({source.website})" if source.website else cell(source.name)
            lines.append(f"| {link} | {cell(source.publisher)} | {cell(source.license) or 'not stated'} | {note} |")
        lines.append("")
    (ROOT / "docs" / "DATA_LICENSES.md").write_text("\n".join(lines), encoding="utf-8")
    print(f"docs/DATA_LICENSES.md: {len(catalog)} sources, {dict(counts)}")


if __name__ == "__main__":
    main()
