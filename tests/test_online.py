from __future__ import annotations

import json

import httpx
import respx
from fastapi.testclient import TestClient

from openua.api import create_app
from openua.config import Settings
from openua.online import HttpReader, LocalReader, render_site, source_row, without_check_times
from openua.translate import Store

HUB = {
    "id": "places", "title": {"uk": "Міста", "en": "Cities"}, "summary": {"uk": "м", "en": "c"}, "icon": "city",
    "categories": ["finance"],
    "views": [{"id": "biggest", "title": {"uk": "Найбільші", "en": "Biggest"}, "summary": {"uk": "н", "en": "b"},
               "sources": ["test-json"],
               "headline": {"sql": "SELECT max(n) AS top FROM t_test_json", "value": {"key": "top", "format": "number"}},
               "blocks": [{"type": "bars", "sql": "SELECT city, n FROM t_test_json ORDER BY n DESC",
                           "fields": [{"key": "city"}, {"key": "n", "format": "number"}]},
                          {"type": "list", "sql": "SELECT 'Хліб пшеничний' AS item", "fields": [{"key": "item"}]}]}],
}


class ClientReader(HttpReader):
    """HttpReader over the in-memory test client instead of a socket."""

    def __init__(self, client: TestClient) -> None:
        super().__init__("")
        self.client = client

    def get(self, path: str):
        response = self.client.get(path)
        response.raise_for_status()
        return response.json()


@respx.mock
def test_in_process_rows_match_what_the_http_api_renders(settings: Settings) -> None:
    respx.get("https://example.test/data.json").mock(
        return_value=httpx.Response(200, json={"items": [{"id": 1, "city": "Київ", "n": 10}, {"id": 2, "city": "Львів", "n": 5}]})
    )
    settings.views_dir.mkdir(exist_ok=True)
    (settings.views_dir / "10-places.json").write_text(json.dumps(HUB), encoding="utf-8")
    seed = Store(settings.translations_path)
    seed.save("Хліб пшеничний", "Wheat bread", engine="claude")
    seed.close()
    with TestClient(create_app(settings)) as client:
        client.post("/api/sources/test-json/fetch")
        local = LocalReader(client.app.state.service, client.app.state.views, client.app.state.translator)
        remote = ClientReader(client)
        over_http, in_process = render_site(remote), render_site(local)
        assert [r.key for r in over_http.rows] == ["stats", "hubs", "hub:places", "view:biggest", "checks", "sources",
                                                   "c:sources", "c:digest", "c:views_index", "c:meta"]
        by_key = {r.key: r for r in in_process.rows}
        for row in over_http.rows:
            if row.key != "stats":  # stats carry the scheduler's clock
                assert by_key[row.key] == row, row.key
        assert "copilot" not in json.loads(by_key["stats"].body)  # the Worker reports its own copilot
        page = by_key["view:biggest"]
        assert json.loads(page.body)["blocks"][1]["rows"][0]["item__en"] == "Wheat bread"  # the online copy reads English
        assert "Wheat bread" not in page.copilot and "Хліб пшеничний" in page.copilot  # its copilot, the originals
        assert source_row(remote, "test-json") == source_row(local, "test-json")
        records = json.loads(source_row(local, "test-json").records)
        assert records["records"][0]["first_seen"].endswith("Kyiv")  # copilot data is already in Kyiv time


@respx.mock
def test_the_online_copy_carries_family_pages_that_are_not_tiles(settings: Settings) -> None:
    respx.get("https://example.test/data.json").mock(return_value=httpx.Response(200, json={"items": [{"id": 1, "city": "Київ", "n": 10}]}))
    settings.views_dir.mkdir(exist_ok=True)
    (settings.views_dir / "10-places.json").write_text(json.dumps(HUB), encoding="utf-8")
    (settings.views_dir / "families").mkdir()
    template = {**HUB["views"][0], "id": "city-{{id}}", "title": {"uk": "{{uk}}", "en": "{{en}}"}}
    template.pop("headline")
    family = {"hub": "places", "parent": "biggest", "template": template, "members": [{"id": "kyiv", "uk": "Київ", "en": "Kyiv"}]}
    (settings.views_dir / "families" / "cities.json").write_text(json.dumps(family), encoding="utf-8")
    with TestClient(create_app(settings)) as client:
        client.post("/api/sources/test-json/fetch")
        site = render_site(ClientReader(client))
        keys = [r.key for r in site.rows]
        assert "view:city-kyiv" in keys and keys.index("view:city-kyiv") == keys.index("view:biggest") + 1
        index = json.loads(next(r.body for r in site.rows if r.key == "c:views_index"))
        assert [p["id"] for p in index[0]["pages"]] == ["biggest"]  # the copilot's map lists the parent only


def test_a_page_changes_with_its_figures_not_with_its_check_times() -> None:
    def page(checked: str, value: int = 5, updated: str = "2026-11") -> dict:
        return {"id": "p", "updated": checked, "behind": {"id": "s", "updated": checked, "every": 60},
                "headline": {"value": value, "checked": checked, "as_of": {"value": checked, "precision": "live"}},
                "blocks": [{"checked": checked, "as_of": {"value": "2026-11", "precision": "month"},
                            "rows": [{"updated": updated, "n": 1}]}]}
    before = without_check_times(page("2026-12-25T14:00"))
    assert before == without_check_times(page("2026-12-25T14:15"))
    assert before != without_check_times(page("2026-12-25T14:00", value=6))
    assert before != without_check_times(page("2026-12-25T14:00", updated="2026-12"))  # a data column of that name
    assert before["blocks"][0]["as_of"]["value"] == "2026-11"


def test_the_online_chat_gets_the_publisher_with_each_name() -> None:
    from openua.online import chip_names

    source = {"name": "Fuel prices", "name_uk": "Ціни на пальне", "publisher": "Minfin.com.ua (aggregator)", "publisher_uk": "Мінфін (сайт)"}
    assert chip_names(source) == ["Fuel prices", "Ціни на пальне", "Minfin.com.ua", "Мінфін"]
    assert chip_names({"name": "Fuel prices", "publisher": "Minfin"}) == ["Fuel prices", "Fuel prices", "Minfin", "Minfin"]


# ---------------------------------------------------------------- the online copilot's list of sources
def _every_source() -> list[dict]:
    """Every catalog source as /api/sources gives it, with the longest values a live lake has."""
    from pathlib import Path

    from openua.catalog import Catalog

    catalog = Catalog.load(Path(__file__).resolve().parent.parent / "catalog")
    off = catalog.policy.off_ids
    return [{
        **source.model_dump(mode="json"), "status": "live",
        "state": {"total_records": 1_234_567, "last_fetch_at": "2026-12-26T07:22:21.152970"},
        "policy": {"shown": False, "reason": {"en": "The site refuses automated requests (robots.txt)."}} if source.id in off else {},
    } for source in catalog]


def test_the_copilots_list_of_sources_fits_in_one_push() -> None:
    """It went out with every push since the first one, and the Worker never got it: too big for one request."""
    from openua.online import index_rows
    from openua.push import MAX_REQUEST_BYTES, wire_size

    [row] = [r for r in index_rows(_every_source(), {"rows": []}, [], {}) if r.key == "c:sources"]
    assert wire_size(row) < 0.95 * MAX_REQUEST_BYTES, wire_size(row)  # with room for the catalog to grow


def test_the_online_list_ranks_every_search_like_the_full_texts() -> None:
    from openua.online import brief
    from openua.search import SOURCE_FIELDS, index, rank, source_doc

    sources = _every_source()
    full = index([{**source_doc(s), "_id": s["id"]} for s in sources], SOURCE_FIELDS)
    lean = [brief(s) for s in sources]
    # what the Worker searches (cloudflare/src/search.js sourceDoc)
    online = index([{"id": b["id"], "name": b["name"], "name_uk": b["name_uk"], "category": b["category"],
                     "tags": b["_tags"], "about": b["_about"], "_id": b["id"]} for b in lean], SOURCE_FIELDS)
    for query in ["курс долара", "кукурудза експорт", "Державна служба статистики", "Prozorro tenders", "відключення світла Львів",
                  "fuel prices", "пенсії", "war damage", "НБУ", "дороги ремонт", "grain", "населення", "аптеки ліки", "budget"]:
        assert [d["_id"] for d in rank(online, query)] == [d["_id"] for d in rank(full, query)], query
