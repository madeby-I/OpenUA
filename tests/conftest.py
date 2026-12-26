from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from openua.catalog import Catalog, Source
from openua.config import Settings
from openua.lake import Lake

TEST_SOURCES: list[dict[str, Any]] = [
    {
        "id": "test-json",
        "name": "Test JSON",
        "category": "finance",
        "website": "https://example.test/",
        "license": "CC BY 4.0",  # no stated licence would mean "unofficial": no records in the public copy
        "business_value": "test",
        "refresh_seconds": 60,
        "recipe": {"kind": "http_json", "url": "https://example.test/data.json", "records_path": "items", "key": ["id"]},
    },
    {
        "id": "test-keyed",
        "name": "Needs a key",
        "category": "security",
        "website": "https://example.test/",
        "business_value": "test",
        "status": "needs-key",
        "auth": {"type": "free-key", "env": "OPENUA_TEST_KEY", "header": "Authorization", "prefix": "Bearer "},
        "recipe": {"kind": "http_json", "url": "https://example.test/keyed.json", "key": ["id"]},
    },
    {
        "id": "test-docs",
        "name": "Docs only",
        "category": "legal",
        "website": "https://example.test/",
        "business_value": "test",
        "status": "docs-only",
        "recipe": {"kind": "html", "url": "https://example.test/page"},
    },
]


def make_source(source_id: str = "src-a", **overrides: Any) -> Source:
    base: dict[str, Any] = {
        "id": source_id,
        "name": "Source A",
        "category": "finance",
        "website": "https://example.test/",
        "business_value": "test",
        "recipe": {"kind": "http_json", "url": "https://example.test/a.json", "key": ["id"]},
    }
    base.update(overrides)
    return Source.model_validate(base)


@pytest.fixture
def catalog_dir(tmp_path: Path) -> Path:
    folder = tmp_path / "catalog"
    folder.mkdir()
    (folder / "00-test.json").write_text(json.dumps({"sources": TEST_SOURCES}), encoding="utf-8")
    return folder


@pytest.fixture
def catalog(catalog_dir: Path) -> Catalog:
    return Catalog.load(catalog_dir)


@pytest.fixture
def lake(tmp_path: Path) -> Lake:
    instance = Lake(tmp_path / "lake.duckdb", tmp_path / "snapshots")
    yield instance
    instance.close()


@pytest.fixture
def settings(tmp_path: Path, catalog_dir: Path) -> Settings:
    data_dir = tmp_path / "data"
    return Settings(
        data_dir=data_dir,
        db_path=data_dir / "lake.duckdb",
        snapshots_dir=data_dir / "snapshots",
        snapshot_keep=60,
        catalog_dir=catalog_dir,
        views_dir=tmp_path / "views",
        web_dir=tmp_path / "no-web",
        host="127.0.0.1",
        port=8799,
        api_url="http://127.0.0.1:8799",
        model="claude-opus-5-5",
        user_agent="OpenUA-test",
        http_timeout=5.0,
        fetch_concurrency=12,
        max_records_per_fetch=1000,
        query_row_limit=100,
        scheduler_enabled=False,
        copilot_enabled=True,
        fallbacks_enabled=False,
        mcp_http_enabled=True,
    )
