from __future__ import annotations

import json
from pathlib import Path

import pytest
from pydantic import ValidationError

from openua.catalog import Catalog, CatalogError, MissingSecret, load_catalog, substitute_env

from .conftest import TEST_SOURCES, make_source


def test_load_catalog_sorts_and_validates(catalog_dir: Path) -> None:
    sources = load_catalog(catalog_dir)
    assert [s.id for s in sources] == ["test-json", "test-docs", "test-keyed"]  # sorted by category then id
    assert sources[0].typed_table == "t_test_json"


def test_duplicate_ids_are_rejected(catalog_dir: Path) -> None:
    (catalog_dir / "01-dup.json").write_text(json.dumps([TEST_SOURCES[0]]), encoding="utf-8")
    with pytest.raises(CatalogError, match="duplicate source id"):
        load_catalog(catalog_dir)


def test_bad_id_and_unknown_field_are_rejected(catalog_dir: Path) -> None:
    bad = dict(TEST_SOURCES[0], id="Bad_ID")
    (catalog_dir / "00-test.json").write_text(json.dumps([bad]), encoding="utf-8")
    with pytest.raises(CatalogError, match="kebab-case"):
        load_catalog(catalog_dir)
    extra = dict(TEST_SOURCES[0], unknown_field=1)
    (catalog_dir / "00-test.json").write_text(json.dumps([extra]), encoding="utf-8")
    with pytest.raises(CatalogError):
        load_catalog(catalog_dir)


def test_invalid_json_reports_file(catalog_dir: Path) -> None:
    (catalog_dir / "00-test.json").write_text("{not json", encoding="utf-8")
    with pytest.raises(CatalogError, match=r"00-test\.json"):
        load_catalog(catalog_dir)


def test_fetchability_depends_on_status_and_secret(catalog: Catalog, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("OPENUA_TEST_KEY", raising=False)
    ok, reason = catalog.require("test-json").fetchability()
    assert ok and reason == "ok"
    ok, reason = catalog.require("test-keyed").fetchability()
    assert not ok and "OPENUA_TEST_KEY" in reason
    monkeypatch.setenv("OPENUA_TEST_KEY", "abc")
    assert catalog.require("test-keyed").fetchability()[0]
    ok, reason = catalog.require("test-docs").fetchability()
    assert not ok and "docs-only" in reason


def test_substitute_env(monkeypatch: pytest.MonkeyPatch) -> None:
    source = make_source()
    monkeypatch.setenv("OPENUA_X", "42")
    assert substitute_env("https://h/?k=${OPENUA_X}", source) == "https://h/?k=42"
    monkeypatch.delenv("OPENUA_MISSING", raising=False)
    with pytest.raises(MissingSecret) as info:
        substitute_env("${OPENUA_MISSING}", source)
    assert info.value.env_name == "OPENUA_MISSING"


def test_catalog_search_and_categories(catalog: Catalog) -> None:
    assert catalog.categories() == {"finance": 1, "legal": 1, "security": 1}
    assert [s.id for s in catalog.search("key")] == ["test-keyed"]
    assert [s.id for s in catalog.search(category="legal")] == ["test-docs"]
    assert [s.id for s in catalog.search(status="needs-key")] == ["test-keyed"]
    with pytest.raises(KeyError):
        catalog.require("nope")


def test_geo_blocked_sources_are_still_attempted() -> None:
    source = make_source(status="geo-blocked")
    fetchable, reason = source.fetchability()
    assert fetchable and "outside Ukraine" in reason


@pytest.mark.parametrize("agent", [
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/128.0 Safari/537.36",
    "Mozilla/5.0 OpenUA",
    "Opera/9.80",
])
def test_a_recipe_may_not_pretend_to_be_a_browser(agent: str) -> None:
    with pytest.raises(ValidationError, match="browser"):
        make_source("x", recipe={"kind": "http_json", "url": "https://x/", "headers": {"User-Agent": agent}})


def test_a_recipe_may_name_its_client_honestly() -> None:
    source = make_source("x", recipe={"kind": "http_json", "url": "https://x/", "headers": {"user-agent": "OpenUA/1.0 (open-data lake)"}})
    assert source.recipe.headers["user-agent"].startswith("OpenUA")


def test_no_source_in_the_catalog_sends_a_browser_user_agent() -> None:
    catalog = Catalog.load(Path(__file__).resolve().parent.parent / "catalog")
    agents = {s.id: v for s in catalog for k, v in s.recipe.headers.items() if k.lower() == "user-agent"}
    assert all(not v.lower().startswith(("mozilla", "python-httpx")) for v in agents.values()), agents


def test_a_source_may_wait_longer_between_checks_but_not_past_its_own_interval() -> None:
    assert make_source(refresh_seconds=3_600, min_check_seconds=3_600).min_check_seconds == 3_600
    assert make_source().min_check_seconds == 0
    with pytest.raises(ValidationError, match="late before its next check"):
        make_source(refresh_seconds=3_600, min_check_seconds=7_200)


def test_validate_rejects_a_wait_between_checks_longer_than_the_interval(catalog_dir: Path) -> None:
    raw = {**TEST_SOURCES[0], "refresh_seconds": 900, "min_check_seconds": 3_600}
    (catalog_dir / "00-test.json").write_text(json.dumps({"sources": [raw]}), encoding="utf-8")
    with pytest.raises((CatalogError, ValidationError), match="min_check_seconds"):
        Catalog.load(catalog_dir)
