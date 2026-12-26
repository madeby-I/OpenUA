"""The own-key copilot from the server's side: the browser may reach four services, and nothing else changes.

The conversation itself never touches a server of ours; its tests are in ``tests/js/ownkey_*.test.mjs``.
"""

from __future__ import annotations

import asyncio
import dataclasses
import json
import re
import socket
from pathlib import Path
from types import SimpleNamespace as NS

import pytest
import uvicorn
from fastapi.testclient import TestClient

from openua.api import create_app
from openua.config import Settings

ROOT = Path(__file__).resolve().parents[1]
SERVICES = ["https://api.anthropic.com", "https://api.openai.com", "https://generativelanguage.googleapis.com", "https://openrouter.ai"]


def policy_of(text: str) -> dict[str, list[str]]:
    return {name: rest for name, *rest in (part.split() for part in text.split(";"))}


def test_the_browser_may_reach_the_portal_and_four_services(settings: Settings) -> None:
    with TestClient(create_app(settings)) as client:
        policy = policy_of(client.get("/").headers["content-security-policy"])
    assert policy["connect-src"] == ["'self'", *SERVICES]
    assert policy["default-src"] == policy["script-src"] == policy["font-src"] == ["'self'"]
    assert policy["img-src"] == ["'self'", "data:"]


def test_the_online_copy_allows_the_same_services() -> None:
    worker = (ROOT / "cloudflare/src/worker.js").read_text(encoding="utf-8")
    listed = re.search(r"const OWN_KEY_SERVICES = '([^']+)'", worker)
    assert listed and listed.group(1).split() == SERVICES
    called = set(re.findall(r"https://[\w.]+", (ROOT / "web/js/ownkey/providers.js").read_text(encoding="utf-8")))
    assert called == set(SERVICES), "the code calls nothing the header does not list"


def test_the_engine_serves_the_modules(settings: Settings) -> None:
    with TestClient(create_app(dataclasses.replace(settings, web_dir=ROOT / "web"))) as client:
        for name in ("ownkey.js", "ownkey/form.js", "ownkey/agent.js", "ownkey/providers.js", "ownkey/tools.js"):
            assert client.get(f"/js/{name}").status_code == 200, name


class EndlessAnswer:
    """The Anthropic client's stream: words without an end. Remembers that it was closed."""

    def __init__(self) -> None:
        self.words = 0
        self.closed = asyncio.Event()

    async def __aenter__(self) -> EndlessAnswer:
        return self

    async def __aexit__(self, *_: object) -> None:
        self.closed.set()

    async def __aiter__(self):
        while True:
            await asyncio.sleep(0.005)
            self.words += 1
            yield NS(type="content_block_delta", delta=NS(type="text_delta", text="word "))


async def test_stop_closes_the_request_to_the_model(settings: Settings, monkeypatch: pytest.MonkeyPatch) -> None:
    """The browser's Stop button closes the connection; over a real socket, as uvicorn serves it."""
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test-not-a-key")
    app = create_app(settings)
    server = uvicorn.Server(uvicorn.Config(app, log_level="error"))
    listener = socket.create_server(("127.0.0.1", 0))
    port = listener.getsockname()[1]
    serving = asyncio.create_task(server.serve(sockets=[listener]))
    try:
        while not server.started:
            await asyncio.sleep(0.02)
        answer = EndlessAnswer()
        app.state.copilot._client = NS(beta=NS(messages=NS(stream=lambda **_: answer)))
        body = json.dumps({"message": "Hi", "history": [], "lang": "en"}).encode()
        reader, writer = await asyncio.open_connection("127.0.0.1", port)
        writer.write(b"POST /api/copilot/chat HTTP/1.1\r\nHost: 127.0.0.1\r\nContent-Type: application/json\r\n"
                     + f"Content-Length: {len(body)}\r\n\r\n".encode() + body)
        await asyncio.wait_for(reader.readuntil(b"word "), 5)
        assert not answer.closed.is_set()
        writer.close()
        await asyncio.wait_for(answer.closed.wait(), 5)
        said = answer.words
        await asyncio.sleep(0.05)
        assert answer.words == said, "and nothing more is written"
    finally:
        server.should_exit = True
        await asyncio.wait_for(serving, 10)


def readme_section(name: str, heading: str) -> str:
    text = (ROOT / name).read_text(encoding="utf-8")
    start = text.index(heading)
    end = text.find("\n## ", start + len(heading))
    return " ".join(text[start:end if end > 0 else None].split())


def test_the_readmes_say_where_the_offer_is_and_when_an_answer_shows_its_tokens() -> None:
    en = readme_section("README.md", "## Ask with your own key")
    uk = readme_section("README.uk.md", "## Запитати зі своїм ключем")
    # The offer is where the site's own copilot is closed (web/js/pages.js), not on every install.
    assert "On the live site, and on an install without a server key" in en
    assert "The offer to use your own key is then hidden, as it is for testers of the live site" in en
    assert "на власному встановленні без серверного ключа" in uk
    assert "Якщо сервер має власний ключ або ви тестувальник, у якого вже є копілот, цієї кнопки немає" in uk
    # A stopped answer may end before the service counts its tokens; closing the chat ends an answer too.
    assert "every answer shows" not in en
    assert "A finished answer shows how many it took; a stopped one may not. **Stop**, or closing the chat, ends an answer." in en
    assert "під кожною відповіддю" not in uk
    assert "під завершеною відповіддю видно, скільки їх пішло, а під зупиненою — не завжди" in uk
