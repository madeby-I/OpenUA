import dataclasses

import pytest
from fastapi.testclient import TestClient

from openua.api import create_app
from openua.config import Settings

OWNER = {"Tailscale-User-Login": "Owner@Example.com"}
STRANGER = {"Tailscale-User-Login": "someone@example.org"}


@pytest.fixture
def locked(settings: Settings):
    app = create_app(dataclasses.replace(settings, allowed_users=frozenset({"owner@example.com"})))
    with TestClient(app) as client:
        yield client


def test_reading_stays_open_but_costly_endpoints_need_the_owner(locked: TestClient) -> None:
    assert locked.get("/api/health").status_code == 200
    assert locked.get("/api/sources").status_code == 200
    body = {"sql": "SELECT 1 AS x", "limit": 1}
    assert locked.post("/api/query", json=body).status_code == 403
    assert locked.post("/api/query", json=body, headers=STRANGER).status_code == 403
    assert locked.post("/api/query", json=body, headers=OWNER).json()["rows"] == [[1]]
    assert locked.post("/api/reload").status_code == 403
    assert locked.post("/api/sources/test-json/fetch").status_code == 403
    assert locked.get("/api/search", params={"q": "x"}).status_code == 403
    assert locked.post("/api/copilot/chat", json={"message": "hi"}).status_code == 403
    assert locked.post("/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"}).status_code == 403


def test_stats_tells_the_portal_who_may_use_the_copilot(locked: TestClient) -> None:
    assert locked.get("/api/stats").json()["copilot"]["allowed"] is False
    assert locked.get("/api/stats", headers=OWNER).json()["copilot"]["allowed"] is True


def test_open_mode_without_a_list_and_no_wildcard_cors(client_open: TestClient) -> None:
    assert client_open.post("/api/query", json={"sql": "SELECT 1 AS x", "limit": 1}).status_code == 200
    assert client_open.get("/api/stats").json()["copilot"]["allowed"] is True
    pre = client_open.options("/api/copilot/chat", headers={"Origin": "https://evil.example", "Access-Control-Request-Method": "POST"})
    assert "access-control-allow-origin" not in {k.lower() for k in pre.headers}


def test_chat_history_size_is_capped(client_open: TestClient) -> None:
    history = [{"role": "user", "content": "x" * 20_000}] * 3
    response = client_open.post("/api/copilot/chat", json={"message": "hi", "history": history})
    assert response.status_code == 422


@pytest.fixture
def client_open(settings: Settings):
    with TestClient(create_app(settings)) as client:
        yield client
