"""``openua mcp`` without a server: a real MCP client over stdio, and which backend answers when."""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path

import pytest
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

from openua import standalone
from openua.config import PROJECT_ROOT
from openua.demo import DEMO_DIR, Manifest


def test_two_processes_never_share_a_folder(tmp_path: Path) -> None:
    first, lock_one = standalone.claim_folder(tmp_path)
    second, lock_two = standalone.claim_folder(tmp_path)
    assert (first.name, second.name) == ("mcp-1", "mcp-2")
    lock_one.close()  # the process ended
    again, lock_three = standalone.claim_folder(tmp_path)
    assert again == first
    lock_two.close()
    lock_three.close()


class Answers:
    def __init__(self, name: str) -> None:
        self.name = name

    async def backend(self) -> Answers:
        return self

    async def lake_stats(self) -> str:
        return self.name


async def test_a_running_server_wins_and_the_choice_is_made_on_every_call(monkeypatch: pytest.MonkeyPatch) -> None:
    chooser = standalone.ServerOrSample("http://127.0.0.1:1", Answers("sample"))
    chooser._remote = Answers("server")
    assert await chooser.lake_stats() == "sample"

    async def up(_: standalone.ServerOrSample) -> bool:
        return True

    monkeypatch.setattr(standalone.ServerOrSample, "_server_answers", up)
    assert await chooser.lake_stats() == "server"


async def test_an_assistant_can_read_the_sample_right_after_the_install(tmp_path: Path) -> None:
    code = (
        "from pathlib import Path; from openua import demo; from openua.mcp_server import main; "
        f"demo.DEFAULT_DATA_DIR = Path({str(tmp_path)!r}) / 'demo'; main()"
    )
    env = {k: v for k, v in os.environ.items() if not k.startswith("OPENUA_")} | {"OPENUA_PORT": "1", "OPENUA_LIVE": "0"}
    server = StdioServerParameters(command=sys.executable, args=["-c", code], env=env, cwd=str(PROJECT_ROOT))
    async with stdio_client(server) as (read, write), ClientSession(read, write) as session:
        hello = await session.initialize()
        taken = Manifest.load(DEMO_DIR).data_as_of
        assert f"bundled sample taken on {taken}" in (hello.instructions or "")
        stats = json.loads((await session.call_tool("lake_stats", {})).content[0].text)
        assert stats["demo"] is True
        page = json.loads((await session.call_tool("read_view", {"view_id": "economy-inflation", "lang": "en"})).content[0].text)
        assert page["headline"]["value"] and page["headline"]["as_of"]
        # The README's moving pictures show this very answer: scripts/readme_art.py draws them again.
        inflation, pages = f"{page['headline']['value']:.1f}%", len((await session.call_tool("list_views", {})).content)
        for picture in ("assistant.svg", "terminal.svg"):
            assert inflation in (PROJECT_ROOT / "docs" / "images" / picture).read_text(encoding="utf-8"), picture
        assert f"{pages} pages, one line each" in (PROJECT_ROOT / "docs" / "images" / "assistant.svg").read_text(encoding="utf-8")
        rates = json.loads((await session.call_tool("query_sql", {"sql": "SELECT rate FROM t_nbu_exchange_rates WHERE cc = 'USD'"})).content[0].text)
        assert rates["row_count"] == 1
