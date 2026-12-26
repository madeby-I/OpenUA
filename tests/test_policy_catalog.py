"""The real catalog/policy.json: valid, consistent with the catalog, the robots report and the pages."""

from __future__ import annotations

import json
import re
from pathlib import Path

import duckdb
import pytest

from openua.catalog import Catalog

ROOT = Path(__file__).resolve().parent.parent
POLICY = json.loads((ROOT / "catalog" / "policy.json").read_text(encoding="utf-8"))


@pytest.fixture(scope="module")
def catalog() -> Catalog:
    return Catalog.load(ROOT / "catalog")


def patterns() -> list[str]:
    found = [rule["pattern"] for rule in POLICY["licence_rules"]]
    for spec in POLICY["sources"].values():
        found += [h["if"] for h in spec.get("hide", []) if isinstance(h, dict) and "if" in h]
        people = spec.get("people") or {}
        found += [*people.get("when", {}).values(), *people.get("when_not", {}).values()]
    return sorted(set(found))


def test_every_policy_entry_names_a_catalog_source(catalog: Catalog) -> None:
    assert catalog.policy.unknown_ids({s.id for s in catalog}) == []


def test_every_regex_runs_in_duckdb_and_python() -> None:
    con = duckdb.connect()
    for pattern in patterns():
        re.compile(pattern)
        con.execute("SELECT regexp_full_match('ФОП Петренко Іван Іванович', ?)", [pattern]).fetchone()


def test_person_patterns_agree_between_python_and_duckdb() -> None:
    con = duckdb.connect()
    samples = ["ФОП Петренко Іван Іванович", "ТОВ «Ромашка»", "ІВАНЕНКО ПЕТРО СТЕПАНОВИЧ", "1234567890", "12345678", "",
               "Приватне акціонерне товариство", "Фізична особа - підприємець", "x@example.com", "a\nФОП b"]
    for pattern in patterns():
        for text in samples:
            python = bool(re.fullmatch(pattern, text))
            sql = con.execute("SELECT regexp_full_match(?, ?)", [text, pattern]).fetchone()[0]
            assert python == sql, (pattern, text)


def test_every_source_has_a_licence_class(catalog: Catalog) -> None:
    classes = {catalog.verdict(s).licence for s in catalog}
    assert classes <= {"open", "public", "noncommercial", "unofficial"}


def test_crawling_sources_disallowed_by_robots_are_off(catalog: Catalog) -> None:
    report = json.loads((ROOT / "docs" / "robots-report.json").read_text(encoding="utf-8"))
    must = {d["id"] for d in report["disallowed"] if d["crawls"] and d["robots"] == "ok"}
    known = {s.id for s in catalog}
    assert must & known, "the report should list some (smida.gov.ua is known to disallow us)"
    assert {sid for sid in must & known if catalog.policy.off_reason(sid) is None} == set()
    assert catalog.policy.off_reason("smida-stake-acquisition-notices") == "robots"


def test_pages_never_show_switched_off_sources(catalog: Catalog, tmp_path: Path) -> None:
    """Pages keep working when a source is off: its blocks go, its name leaves the page's source list."""
    from openua.lake import Lake
    from openua.policy import reads_only_off
    from openua.views import ViewService

    lake = Lake(tmp_path / "v.duckdb", tmp_path / "vs", policy=catalog.policy)
    try:
        service = ViewService(ROOT / "views", lake, lambda: catalog)
        off = catalog.policy.off_ids
        shown = [s for hub in service.hubs for v in hub.views if (s := service._shown(v)) is not None]  # tiles and family pages
        assert len(shown) >= len(service.all_view_ids()) - 5  # only pages built on switched-off data go
        for view in shown:
            assert not set(view.sources) & off, view.id
            assert not any(reads_only_off(b.sql, off) for b in view.blocks), view.id
    finally:
        lake.close()


def test_pages_and_previews_name_only_sources_that_are_pulled(catalog: Catalog) -> None:
    """On a fresh install a switched-off source never gets a table, and a query naming a missing table fails whole."""
    from openua.policy import TYPED_TABLE_RE
    from openua.views import load_hubs

    off = catalog.policy.off_ids
    pulled, never = ({s.id.replace("-", "_") for s in catalog if (s.id in off) == gone} for gone in (False, True))
    named = {(view.id, m.group(1)) for hub in load_hubs(ROOT / "views") for view in hub.views
             for m in TYPED_TABLE_RE.finditer(view.model_dump_json())}
    assert {pair for pair in named if pair[1] not in pulled} == set()
    looked_up = {(s.id, m.group(1)) for s in catalog if s.display and s.id not in off
                 for m in TYPED_TABLE_RE.finditer(s.display.model_dump_json())}
    assert {pair for pair in looked_up if pair[1] in never} == set()  # t_rish and the like are columns


def test_displays_of_masked_sources_do_not_use_rowid(catalog: Catalog) -> None:
    """SQL reads a masked table through a view, which has no rowid: the source's page would be empty."""
    using = [s.id for s in catalog if s.id in catalog.policy.masked_ids and s.display and "rowid" in s.display.model_dump_json()]
    assert using == []
