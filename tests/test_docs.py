"""The documentation stays true to the code: every setting documented, every relative link alive."""

from __future__ import annotations

import re

from openua.config import PROJECT_ROOT

LINK = re.compile(r"""(?:\]\(|(?:src|srcset|href)=")([^)#\s"]+)(?:#[^)"]*)?[)"]""")
DOCS = [*PROJECT_ROOT.glob("*.md"), *PROJECT_ROOT.glob("docs/*.md"), PROJECT_ROOT / "cloudflare" / "README.md",
        PROJECT_ROOT / "demo" / "README.md"]


def test_every_openua_setting_in_the_code_is_in_env_md() -> None:
    code = "\n".join(p.read_text(encoding="utf-8") for p in (PROJECT_ROOT / "openua").rglob("*.py"))
    used = set(re.findall(r"\bOPENUA_[A-Z_]+[A-Z]\b", code))
    documented = set(re.findall(r"`(OPENUA_[A-Z_]+)`", (PROJECT_ROOT / "docs" / "ENV.md").read_text(encoding="utf-8")))
    assert used - documented == set()


def test_relative_links_in_the_docs_point_at_files_that_exist() -> None:
    broken = []
    for doc in DOCS:
        for target in LINK.findall(doc.read_text(encoding="utf-8")):
            if "://" in target or target.startswith("mailto:"):
                continue
            if not (doc.parent / target).resolve().exists():
                broken.append(f"{doc.relative_to(PROJECT_ROOT)} -> {target}")
    assert broken == []


def test_no_line_starts_with_a_number_marker() -> None:
    """Markdown reads such a line as raw HTML, and GitHub then shows the links after it as plain text.

    Also an indented line or a list item: a comment may begin an HTML block there too."""
    start = re.compile(r"^\s*(?:[-*+]\s+|\d+\.\s+)?<!--fact:", re.MULTILINE)
    assert [doc.name for doc in DOCS if start.search(doc.read_text(encoding="utf-8"))] == []


def test_generated_docs_say_how_they_are_made() -> None:
    for name, script in [("SOURCES.md", "gen_sources_md.py"), ("KEYS.md", "gen_sources_md.py"),
                         ("DATA_LICENSES.md", "gen_licenses_md.py")]:
        assert script in (PROJECT_ROOT / "docs" / name).read_text(encoding="utf-8")


def test_the_readme_quick_start_uses_make_targets_that_exist() -> None:
    makefile = (PROJECT_ROOT / "Makefile").read_text(encoding="utf-8")
    readme = (PROJECT_ROOT / "README.md").read_text(encoding="utf-8")
    for target in set(re.findall(r"^make (\w[\w-]*)", readme, re.MULTILINE)):
        assert re.search(rf"^[\w -]*\b{target}\b[\w -]*:", makefile, re.MULTILINE), target


def ukrainian_sources_word(n: int) -> str:
    """1 джерело, 3 джерела, 105 джерел, 11 джерел, 21 джерело."""
    if n % 10 == 1 and n % 100 != 11:
        return "джерело"
    if 2 <= n % 10 <= 4 and not 12 <= n % 100 <= 14:
        return "джерела"
    return "джерел"


def test_a_counted_word_in_ukrainian_agrees_with_the_number_facts_put_before_it() -> None:
    counted = re.compile(r"<!--fact:[a-z_]+-->([\d,]+)<!--/fact-->\s+(джерел[оа]?)\b")
    wrong = [f"{doc.name}: {number} {word}" for doc in DOCS for number, word in counted.findall(doc.read_text(encoding="utf-8"))
             if word != ukrainian_sources_word(int(number.replace(",", "")))]
    assert wrong == []
