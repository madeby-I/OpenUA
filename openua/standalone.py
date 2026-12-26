"""OpenUA's MCP tools without a server: the public site, and the bundled sample opened inside ``openua mcp``.

An assistant that starts ``openua mcp`` gets answers right after the install, with nothing else running.
A running OpenUA server always comes first; the check is made on every call, so starting ``openua serve``
later is enough to switch. Without one the public site answers what it can (live.py), the sample the rest.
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
from .live import LiveBackend, LiveCannot, LiveDown, site_url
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
    """The bundled sample as a backend. It is prepared when a tool first needs it, so the MCP handshake never waits
    for it and a session the live site answers never unpacks it."""

    def __init__(self, root: Path) -> None:
        self.root = root
        self._stop = asyncio.Event()
        self._ready: asyncio.Future[LocalBackend] = asyncio.get_running_loop().create_future()
        self._task: asyncio.Task[None] | None = None

    async def backend(self) -> LocalBackend:
        if self._task is None:
            self._task = asyncio.create_task(self._run())
        return await asyncio.shield(self._ready)

    async def close(self) -> None:
        self._stop.set()
        if self._task is not None:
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


def _labelled(answer: Any, line: str) -> Any:
    """The answer with where it is from: a key of its own, on the first item when it is a list."""
    if isinstance(answer, dict):
        return {"answered_from": line, **answer}
    if isinstance(answer, list) and answer and isinstance(answer[0], dict):
        return [{"answered_from": line, **answer[0]}, *answer[1:]]
    return answer


class ServerOrSample:
    """Every tool call goes to the running server when there is one; if not, to the public site when it can
    answer, and to the bundled sample otherwise. One answer comes from one of the three, never a mix."""

    def __init__(self, api_url: str, sample: Sample, live: LiveBackend | None = None) -> None:
        self._remote = HttpBackend(api_url)
        self._health = f"{api_url.rstrip('/')}/api/health"
        self._sample = sample
        self._live = live
        self._pulled: list[str] = []  # sources fetch_now added to the sample

    async def _server_answers(self) -> bool:
        with contextlib.suppress(httpx.HTTPError):
            async with httpx.AsyncClient(timeout=1.5) as client:
                return (await client.get(self._health)).status_code == 200
        return False

    def _sample_line(self, why: str) -> str:
        pulled = f", plus what fetch_now pulled just now ({', '.join(self._pulled)})" if self._pulled else ""
        return f"bundled sample taken {sample_date()}{pulled}, not live data. {why}"

    def __getattr__(self, tool: str) -> Callable[..., Awaitable[Any]]:
        if tool.startswith("_"):
            raise AttributeError(tool)

        async def call(*args: Any) -> Any:
            if await self._server_answers():
                return await getattr(self._remote, tool)(*args)
            why = "For fresh numbers run `openua serve` on this computer."
            if self._live is None:
                why = "The live site is off (OPENUA_LIVE=0): remove that, or run `openua serve`, for fresh numbers."
            else:
                try:
                    return _labelled(*await self._live.answer(tool, *args))
                except LiveCannot:
                    why = "The live site cannot answer this; `openua serve` on this computer gives fresh numbers."
                except LiveDown:
                    log.warning("no answer from the live site for %s", tool)
                    why = "The live site did not answer: check the internet, or run `openua serve`, for fresh numbers."
            answer = await getattr(await self._sample.backend(), tool)(*args)
            if tool == "fetch_now":
                self._pulled.append(str(args[0]))
            return answer if tool == "catalog" else _labelled(answer, self._sample_line(why))

        return call


def sample_date() -> str:
    return demo.Manifest.load(demo.DEMO_DIR).data_as_of


def live_backend() -> LiveBackend | None:
    base = site_url()
    return LiveBackend(base) if base else None


def sample_note() -> str:
    site = site_url()
    first = (
        f"When no OpenUA server runs on this computer, the tools read the live site {site}, which checks its sources "
        "every 15 minutes; search_records, query_sql, fetch_now, get_records with q, and everything while the site cannot be reached, come from"
        if site else "When no OpenUA server runs on this computer, the tools read"
    )
    return (
        f"{first} a bundled sample taken on {sample_date()}, not live data. Every such answer has answered_from: say with "
        "each number whether it is live or from the sample and how old it is, and do not present the two as one. "
        "fetch_now pulls one source into the sample; read it back with query_sql. `openua serve` in a terminal gives "
        "full live data."
    )


async def check() -> str:
    """Ask the tools one real question, the way an assistant would, and say in one line what came back."""
    sample = Sample(demo.DEFAULT_DATA_DIR.parent)
    try:
        backend = ServerOrSample(get_settings().api_url, sample, live_backend())
        tools = await build_server(backend, note=sample_note()).list_tools()
        page = await backend.view("economy-inflation")
    finally:
        await sample.close()
    line = page.get("answered_from", "")
    if line.startswith("live site"):
        data = line.split(";")[0]
    else:
        data = f"a sample from {sample_date()}" if line else "your running server"
    head = page["headline"]
    return f"{len(tools)} tools work, reading {data}: {page['title']['en']}, {head['caption']['en'].lower()} {head['value']}%"


async def serve_stdio() -> None:
    sample = Sample(demo.DEFAULT_DATA_DIR.parent)
    try:
        backend = ServerOrSample(get_settings().api_url, sample, live_backend())
        await build_server(backend, note=sample_note()).run_stdio_async()
    finally:
        await sample.close()
