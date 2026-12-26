"""OpenUA's MCP tools without a server: the bundled sample, opened inside the ``openua mcp`` process.

An assistant that starts ``openua mcp`` gets answers right after the install, with nothing else running.
A running OpenUA server always comes first, because it may hold live data; the check is made on every
call, so starting ``openua serve`` later is enough to switch.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any, BinaryIO

import httpx

from . import demo
from .catalog import Catalog
from .config import get_settings
from .mcp_server import HttpBackend, LocalBackend, build_server

try:
    import fcntl
except ImportError:  # Windows: DuckDB's own lock still keeps two processes out of one lake
    fcntl = None  # type: ignore[assignment]

log = logging.getLogger("openua.standalone")

SLOTS = 8  # assistants on one machine that can each hold the sample at the same time


def claim_folder(root: Path) -> tuple[Path, BinaryIO]:
    """A sample folder no other process is using, and the lock that keeps it ours.

    DuckDB lets one process write a lake, and every assistant starts its own ``openua mcp``. The system
    drops the lock when the process ends, however it ends, so a folder is reused and never left over.
    """
    for number in range(1, SLOTS + 1):
        folder = root / f"mcp-{number}"
        folder.mkdir(parents=True, exist_ok=True)
        lock = (folder / ".lock").open("wb")
        if fcntl is None:
            return folder, lock
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            return folder, lock
        except OSError:
            lock.close()
    raise RuntimeError(f"{SLOTS} assistants already use the OpenUA sample on this computer; close one, or run `openua demo`")


class Sample:
    """The bundled sample as a backend. It is prepared in the background, so the MCP handshake never waits for it."""

    def __init__(self, root: Path) -> None:
        self.root = root
        self._stop = asyncio.Event()
        self._ready: asyncio.Future[LocalBackend] = asyncio.get_running_loop().create_future()
        self._task = asyncio.create_task(self._run())

    async def backend(self) -> LocalBackend:
        return await asyncio.shield(self._ready)

    async def close(self) -> None:
        self._stop.set()
        await self._task

    def _install(self) -> BinaryIO:
        folder, lock = claim_folder(self.root)
        demo.use_folder(folder)
        demo.install(demo.DEMO_DIR, folder, Catalog.load(get_settings().catalog_dir))
        return lock

    async def _run(self) -> None:
        lock: BinaryIO | None = None
        try:
            lock = await asyncio.to_thread(self._install)
            from .api import create_app  # the engine is assembled in one place, with or without a web server

            app = create_app(get_settings())
            async with app.router.lifespan_context(app):
                self._ready.set_result(LocalBackend(app.state.service, app.state.views, app.state.translator))
                await self._stop.wait()
        except Exception as exc:  # handed to every tool call, which reports it in words
            log.exception("the bundled sample could not be opened")
            if not self._ready.done():
                self._ready.set_exception(exc)
                self._ready.exception()  # seen, even when no tool is ever called
        finally:
            if lock is not None:
                lock.close()


class ServerOrSample:
    """Every tool call goes to the running server when there is one, and to the bundled sample when there is not."""

    def __init__(self, api_url: str, sample: Sample) -> None:
        self._remote = HttpBackend(api_url)
        self._health = f"{api_url.rstrip('/')}/api/health"
        self._sample = sample

    async def _server_answers(self) -> bool:
        with contextlib.suppress(httpx.HTTPError):
            async with httpx.AsyncClient(timeout=1.5) as client:
                return (await client.get(self._health)).status_code == 200
        return False

    def __getattr__(self, tool: str) -> Callable[..., Awaitable[Any]]:
        if tool.startswith("_"):
            raise AttributeError(tool)

        async def call(*args: Any) -> Any:
            backend = self._remote if await self._server_answers() else await self._sample.backend()
            return await getattr(backend, tool)(*args)

        return call


def sample_note() -> str:
    taken = demo.Manifest.load(demo.DEMO_DIR).data_as_of
    return (
        f"When no OpenUA server runs on this computer, the tools read a bundled sample taken on {taken}, not live data: "
        "say that date with every number (lake_stats has demo: true then). fetch_now pulls one source live; read it back "
        "with query_sql, because the pages keep the sample's numbers. `openua serve` in a terminal gives live data."
    )


async def check() -> str:
    """Ask the tools one real question, the way an assistant would, and say in one line what came back."""
    sample = Sample(demo.DEFAULT_DATA_DIR.parent)
    try:
        server = build_server(ServerOrSample(get_settings().api_url, sample), note=sample_note())
        tools = await server.list_tools()
        backend = ServerOrSample(get_settings().api_url, sample)
        stats = await backend.lake_stats()
        page = await backend.view("economy-inflation")
    finally:
        await sample.close()
    data = f"a sample from {stats['snapshot_at'][:10]}" if stats.get("demo") else "your running server"
    head = page["headline"]
    return f"{len(tools)} tools work, reading {data}: {page['title']['en']}, {head['caption']['en'].lower()} {head['value']}%"


async def serve_stdio() -> None:
    sample = Sample(demo.DEFAULT_DATA_DIR.parent)
    try:
        await build_server(ServerOrSample(get_settings().api_url, sample), note=sample_note()).run_stdio_async()
    finally:
        await sample.close()
