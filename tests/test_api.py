from __future__ import annotations

import httpx
import pytest
import respx
from fastapi.testclient import TestClient

from openua.api import create_app
from openua.config import Settings

from .conftest import TEST_SOURCES


@pytest.fixture
def client(settings: Settings):
    app = create_app(settings)
    with TestClient(app) as test_client:
        yield test_client


def test_health_and_stats(client: TestClient) -> None:
    assert client.get("/api/health").json()["ok"] is True
    stats = client.get("/api/stats").json()
    assert stats["sources"] == 3 and stats["fetchable"] == 1
    assert stats["lake"]["records"] == 0
    assert stats["scheduler"]["enabled"] is False


def test_sources_listing_and_detail(client: TestClient) -> None:
    rows = client.get("/api/sources").json()
    assert {r["id"] for r in rows} == {"test-json", "test-keyed", "test-docs"}
    keyed = next(r for r in rows if r["id"] == "test-keyed")
    assert keyed["fetchable"] is False and keyed["auth"]["key_present"] is False
    assert client.get("/api/sources", params={"category": "legal"}).json()[0]["id"] == "test-docs"
    detail = client.get("/api/sources/test-json").json()
    assert detail["typed_table"] == "t_test_json" and detail["sample"] == []
    assert client.get("/api/sources/nope").status_code == 404
    assert len(client.get("/api/catalog.json").json()) == 3
    assert client.get("/api/categories").json()[0]["category"] == "finance"


@respx.mock
def test_fetch_then_records_query_and_search(client: TestClient) -> None:
    respx.get("https://example.test/data.json").mock(
        return_value=httpx.Response(200, json={"items": [{"id": 1, "city": "Київ", "n": 10}, {"id": 2, "city": "Львів", "n": 5}]})
    )
    fetched = client.post("/api/sources/test-json/fetch").json()
    assert fetched["status"] == "ok" and fetched["records"] == 2 and fetched["new"] == 2

    records = client.get("/api/sources/test-json/records", params={"q": "львів"}).json()
    assert records["total"] == 2 and records["records"][0]["data"]["city"] == "Львів"

    query = client.post("/api/query", json={"sql": "SELECT city, n FROM t_test_json ORDER BY n DESC"}).json()
    assert query["columns"] == ["city", "n"] and query["rows"][0] == ["Київ", 10]

    schema = client.get("/api/sources/test-json/schema").json()
    assert {c["column"] for c in schema["columns"]} >= {"id", "city", "n"}

    search = client.get("/api/search", params={"q": "Київ"}).json()
    assert search["per_source"] == [{"source_id": "test-json", "matches": 1}]
    assert client.get("/api/fetches").json()[0]["status"] == "ok"
    assert client.get("/api/stats").json()["lake"]["records"] == 2


def test_query_guard_and_validation(client: TestClient) -> None:
    assert client.post("/api/query", json={"sql": "DROP TABLE records"}).status_code == 400
    bad = client.post("/api/query", json={"sql": "SELECT nope FROM records"})
    assert bad.status_code == 400 and "nope" in bad.json()["detail"]
    assert client.post("/api/query", json={"sql": ""}).status_code == 422
    assert client.post("/api/query", json={"sql": "SELECT 1", "limit": 0}).status_code == 422


def test_skipped_fetch_for_keyed_source(client: TestClient) -> None:
    result = client.post("/api/sources/test-keyed/fetch").json()
    assert result["status"] == "error" or result["status"] == "skipped"


def test_reload_picks_up_new_catalog_files(client: TestClient, settings: Settings) -> None:
    import json

    extra = dict(TEST_SOURCES[0], id="test-added", name="Added later")
    (settings.catalog_dir / "01-extra.json").write_text(json.dumps([extra]), encoding="utf-8")
    result = client.post("/api/reload").json()
    assert result["added"] == ["test-added"] and result["sources"] == 4
    assert client.get("/api/sources/test-added").json()["name"] == "Added later"
    (settings.catalog_dir / "01-extra.json").write_text("{broken", encoding="utf-8")
    assert client.post("/api/reload").status_code == 400
    assert client.get("/api/stats").json()["sources"] == 4  # the last good catalog stays active


def test_copilot_needs_key(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    monkeypatch.delenv("ANTHROPIC_AUTH_TOKEN", raising=False)
    response = client.post("/api/copilot/chat", json={"message": "hi"})
    assert response.status_code == 503


def test_mcp_endpoint_lists_tools(client: TestClient) -> None:
    headers = {"Accept": "application/json, text/event-stream", "Content-Type": "application/json"}
    init = client.post(
        "/mcp",
        headers=headers,
        json={"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "t", "version": "0"}}},
    )
    assert init.status_code == 200, init.text
    listed = client.post("/mcp", headers=headers, json={"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}})
    assert listed.status_code == 200, listed.text
    names = {t["name"] for t in listed.json()["result"]["tools"]}
    assert {"list_views", "read_view", "list_sources", "query_sql", "search_records", "fetch_now", "describe_source"} <= names


def test_brief_listing_caps_and_hints(client: TestClient) -> None:
    service = client.app.state.service
    brief = service.list_sources_brief(limit=2)
    assert brief["total"] == 3 and brief["shown"] == 2 and "hint" in brief
    assert set(brief["sources"][0]) >= {"id", "name", "category", "records", "typed_table"}
    assert "hint" not in service.list_sources_brief(category="legal")


def test_brief_listing_ranks_by_words_not_substrings(client: TestClient) -> None:
    service = client.app.state.service
    # "keys" (plural, English) finds "Needs a key" by its stem; "докс" finds nothing, "zzz" too.
    found = service.list_sources_brief(q="keys")
    assert [s["id"] for s in found["sources"]] == ["test-keyed"]
    assert found["total"] == 1
    assert service.list_sources_brief(q="zzz")["total"] == 0
    both = service.list_sources_brief(q="test docs")
    assert both["sources"][0]["id"] == "test-docs", "the source matching both words comes first"
    assert service.list_sources_brief(q="key", category="legal")["total"] == 0


def test_mcp_list_sources_returns_brief(client: TestClient) -> None:
    headers = {"Accept": "application/json, text/event-stream", "Content-Type": "application/json"}
    client.post("/mcp", headers=headers, json={"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "t", "version": "0"}}})
    called = client.post("/mcp", headers=headers, json={"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {"name": "list_sources", "arguments": {}}})
    assert called.status_code == 200, called.text
    payload = called.json()["result"]["structuredContent"]
    assert payload["total"] == 3 and payload["shown"] == 3


@respx.mock
def test_human_endpoints(client: TestClient, settings: Settings) -> None:
    import json

    respx.get("https://example.test/data.json").mock(
        return_value=httpx.Response(200, json={"items": [{"id": 1, "city": "Київ", "n": 10}, {"id": 2, "city": "Львів", "n": 5}]})
    )
    client.post("/api/sources/test-json/fetch")
    settings.views_dir.mkdir(exist_ok=True)
    hub = {
        "id": "places", "title": {"uk": "Міста", "en": "Cities"}, "summary": {"uk": "м", "en": "c"}, "icon": "city",
        "categories": ["finance"],
        "views": [{"id": "biggest", "title": {"uk": "Найбільші", "en": "Biggest"}, "summary": {"uk": "н", "en": "b"},
                   "sources": ["test-json"],
                   "headline": {"sql": "SELECT max(n) AS top FROM t_test_json", "value": {"key": "top", "format": "number"}},
                   "blocks": [{"type": "bars", "sql": "SELECT city, n FROM t_test_json ORDER BY n DESC",
                               "fields": [{"key": "city"}, {"key": "n", "format": "number"}]}]}],
    }
    (settings.views_dir / "10-places.json").write_text(json.dumps(hub), encoding="utf-8")
    assert client.post("/api/reload").json()["views"] == 1
    hubs = client.get("/api/hubs").json()
    assert hubs[0]["id"] == "places" and hubs[0]["headline"]["value"] == 10
    assert client.get("/api/hubs/places").json()["tiles"][0]["id"] == "biggest"
    view = client.get("/api/views/biggest").json()
    assert view["blocks"][0]["rows"][0] == {"city": "Київ", "city__en": "Kyiv", "n": 10}  # English next to the original
    assert client.get("/api/views/nope").status_code == 404

    preview = client.get("/api/sources/test-json/preview").json()
    assert preview["auto"] is True and {i["title"] for i in preview["items"]} == {"Київ", "Львів"}
    dry = client.post("/api/sources/test-json/preview", json={"display": {"title": {"key": "city"}, "value": {"key": "n", "format": "number"}, "order_by": "n"}}).json()
    assert [i["title"] for i in dry["items"]] == ["Київ", "Львів"] and dry["auto"] is False
    bad = client.post("/api/sources/test-json/preview", json={"display": {"title": {"key": "nope"}}})
    assert bad.status_code == 400


@respx.mock
def test_shrunken_pull_is_held_until_the_owner_accepts_it(client: TestClient) -> None:
    many = [{"id": i, "n": i} for i in range(40)]
    route = respx.get("https://example.test/data.json")
    route.mock(return_value=httpx.Response(200, json={"items": many}))
    assert client.post("/api/sources/test-json/fetch").json()["status"] == "ok"

    route.mock(return_value=httpx.Response(200, json={"items": many[:3]}))
    held = client.post("/api/sources/test-json/fetch").json()
    assert held["status"] == "held"
    assert client.post("/api/query", json={"sql": "SELECT count(*) FROM t_test_json"}).json()["rows"] == [[40]]
    assert client.get("/api/stats").json()["held"][0]["source_id"] == "test-json"

    assert client.post("/api/sources/test-json/fetch", params={"accept": "true"}).json()["status"] == "ok"
    assert client.post("/api/query", json={"sql": "SELECT count(*) FROM t_test_json"}).json()["rows"] == [[3]]
    assert client.get("/api/stats").json()["held"] == []


def test_portal_gets_a_slim_source_list_and_api_users_the_full_one(client: TestClient) -> None:
    full = client.get("/api/sources").json()
    assert isinstance(full, list) and "auth" in full[0]  # unchanged for API users
    brief = client.get("/api/sources", params={"fields": "brief"}).json()
    assert brief["fields"] == ["id", "name", "name_uk", "publisher", "category", "tags", "off", "records", "updated"]
    rows = {row[0]: dict(zip(brief["fields"], row)) for row in brief["rows"]}
    assert set(rows) == {"test-json", "test-keyed", "test-docs"}
    assert rows["test-json"]["records"] == 0 and rows["test-json"]["updated"] is None
    assert brief["publishers"][rows["test-json"]["publisher"]] == ["", ""]  # publishers listed once, by index
    assert rows["test-json"]["off"] is None and brief["reasons"] == []  # nothing switched off here
    assert client.get("/api/sources", params={"fields": "brief", "category": "legal"}).json()["rows"][0][0] == "test-docs"
    assert client.get("/api/sources", params={"fields": "everything"}).status_code == 422


@respx.mock
def test_stats_say_when_any_data_was_last_checked(client: TestClient) -> None:
    assert client.get("/api/stats").json()["updated"] is None
    respx.get("https://example.test/data.json").mock(return_value=httpx.Response(200, json={"items": [{"id": 1}]}))
    client.post("/api/sources/test-json/fetch")
    assert client.get("/api/stats").json()["updated"].startswith("20")


def test_portal_reads_answer_304_when_nothing_changed(client: TestClient) -> None:
    first = client.get("/api/hubs")
    tag = first.headers["ETag"]
    again = client.get("/api/hubs", headers={"If-None-Match": tag})
    assert again.status_code == 304 and again.content == b""
    assert client.get("/api/hubs", headers={"If-None-Match": '"other"'}).status_code == 200
    assert client.get("/api/sources/test-json", headers={"If-None-Match": client.get("/api/sources/test-json").headers["ETag"]}).status_code == 304


def test_api_docs_is_a_self_contained_page(client: TestClient) -> None:
    response = client.get("/api/docs")
    assert response.status_code == 200 and response.headers["content-type"].startswith("text/html")
    page = response.text
    assert "/api/views/{view_id}" in page and "/api/sources/{source_id}/preview" in page
    assert "<script" not in page and "cdn" not in page.lower() and "https://" not in page  # nothing from outside
    assert "/api/copilot/chat" not in page  # GET routes only


def test_online_copy_reference_lists_only_what_the_copy_serves(client: TestClient) -> None:
    from openua.apidocs import ONLINE_COPY_PATHS, render_reference

    page = render_reference(client.get("/api/openapi.json").json(), only=ONLINE_COPY_PATHS, openapi_link=False)
    assert "/api/views/{view_id}" in page and "/api/search" not in page and "/api/sources/{source_id}/records" not in page
    assert "openapi.json" not in page


def test_stats_name_the_code_address(client: TestClient) -> None:
    assert client.get("/api/stats").json()["repo_url"] == ""
