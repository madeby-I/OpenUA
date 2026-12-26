"""The API adds `<field>__en` keys to pages; the copilot keeps reading the Ukrainian originals."""

from __future__ import annotations

import dataclasses
import json
from pathlib import Path

from fastapi.testclient import TestClient

from openua.api import create_app
from openua.config import Settings
from openua.translate import Store

TEXT = {"uk": "Тест", "en": "Test"}
HUB = {
    "id": "prices", "title": TEXT, "summary": TEXT, "icon": "coins", "categories": ["finance"],
    "views": [{
        "id": "bread", "title": TEXT, "summary": TEXT, "sources": ["test-json"],
        "headline": {"sql": "SELECT 'Хліб пшеничний' AS what", "value": {"key": "what"}},
        "blocks": [{"type": "table", "sql": "SELECT 'Хліб пшеничний' AS name, 'Донецька обл.' AS region, 25.5 AS price",
                    "fields": [{"key": "name", "label": TEXT}, {"key": "region", "label": TEXT},
                               {"key": "price", "label": TEXT, "format": "money"}]}],
    }],
}


def _settings(settings: Settings, tmp_path: Path) -> Settings:
    views = tmp_path / "views"
    views.mkdir()
    (views / "10-prices.json").write_text(json.dumps(HUB, ensure_ascii=False), encoding="utf-8")
    return dataclasses.replace(settings, views_dir=views)


def test_view_hub_and_headline_payloads_carry_english(settings: Settings, tmp_path: Path) -> None:
    settings = _settings(settings, tmp_path)
    seed = Store(settings.translations_path)
    seed.save("Хліб пшеничний", "Wheat bread", engine="claude")
    seed.close()
    with TestClient(create_app(settings)) as client:
        view = client.get("/api/views/bread").json()
        row = view["blocks"][0]["rows"][0]
        assert row["name"] == "Хліб пшеничний" and row["name__en"] == "Wheat bread"
        assert row["region__en"] == "Donetsk region"
        assert view["headline"]["value__en"] == "Wheat bread"
        assert view["machine_translated"] is True
        assert client.get("/api/hubs").json()[0]["headline"]["value__en"] == "Wheat bread"
        assert client.get("/api/hubs/prices").json()["tiles"][0]["headline"]["value__en"] == "Wheat bread"
        # the copilot reads the same pages through ViewService: originals only, no English keys
        direct = client.app.state.views.view("bread")
        assert "name__en" not in direct["blocks"][0]["rows"][0]


def test_untranslated_text_is_queued_for_the_worker(settings: Settings, tmp_path: Path) -> None:
    settings = _settings(settings, tmp_path)
    with TestClient(create_app(settings)) as client:
        row = client.get("/api/views/bread").json()["blocks"][0]["rows"][0]
        assert "name__en" not in row
    store = Store(settings.translations_path)
    assert [p.text for p in store.pending(10)] == ["Хліб пшеничний"]
    store.close()
