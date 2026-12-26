"""Shared outbound HTTP client.

Uses the operating system's trust store (via ``truststore``) so corporate or self-signed
CAs in the chain are honoured, which Python's bundled certificate store would reject.
"""

from __future__ import annotations

import asyncio
import ipaddress
import logging
import os
import socket
import ssl
import time
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import urlsplit

import httpx
import truststore

from .datasets import DatasetIndex
from .robots import RobotsCache

log = logging.getLogger("openua.http")

RETRYABLE_STATUS = {429, 500, 502, 503, 504}
RETRY_BACKOFF_SECONDS = (1.0, 3.0)
RATE_LIMIT_BACKOFF_SECONDS = 20.0
PER_HOST_CONCURRENCY = 2
PER_HOST_MIN_INTERVAL = 0.6
UTF8_MIN_GOOD_PER_BAD = 100  # decodable non-ASCII chars needed per broken one to stay UTF-8
# Hosts with published or observed limits: data.gov.ua (Cloudflare challenges at ~25 req/min), GDELT (1 req / 5 s),
# megamarket.ua (Crawl-delay: 3 in its robots.txt).
HOST_MIN_INTERVAL = {"data.gov.ua": 3.0, "api.gdeltproject.org": 6.0, "megamarket.ua": 3.0}


CONDITIONS = frozenset({"if-none-match", "if-modified-since"})  # not secret: they may follow a redirect


class HttpError(RuntimeError):
    def __init__(self, message: str, status: int = 0, url: str = "") -> None:
        super().__init__(message)
        self.status = status
        self.url = url


def decode_bytes(content: bytes, encoding: str | None = None) -> str:
    """Upstream bytes to text: the declared encoding if it exists, else UTF-8, cp1251, Latin-1.

    A big UTF-8 file with a stray broken byte (data.gov.ua's bankruptcy CSV: one truncated
    character in 32 MB) is still UTF-8: keep it, with one replacement mark, instead of garbling
    every row as cp1251/Latin-1. Real cp1251 text decodes to almost no valid non-ASCII UTF-8, so
    it fails that test and falls through.
    """
    if encoding:
        try:
            return content.decode(encoding, errors="replace")
        except LookupError:
            pass  # unknown codec name in a recipe: detect instead
    try:
        return content.decode("utf-8-sig")
    except UnicodeDecodeError:
        pass
    lenient = content.decode("utf-8-sig", errors="replace")
    bad = lenient.count("\ufffd")
    good_non_ascii = len(lenient) - len(lenient.encode("ascii", errors="ignore")) - bad
    if bad * UTF8_MIN_GOOD_PER_BAD <= good_non_ascii:
        return lenient
    try:
        return content.decode("cp1251")
    except UnicodeDecodeError:
        return content.decode("latin-1", errors="replace")


@dataclass
class HttpResponse:
    status: int
    url: str
    content: bytes
    headers: dict[str, str] = field(default_factory=dict)
    sent_bytes: int = 0  # over the wire, before unpacking

    @property
    def content_type(self) -> str:
        return self.headers.get("content-type", "").split(";")[0].strip().lower()

    def text(self, encoding: str | None = None) -> str:
        return decode_bytes(self.content, encoding)


def _private(address: str) -> bool:
    ip = ipaddress.ip_address(address.split("%", 1)[0])
    return not (getattr(ip, "ipv4_mapped", None) or ip).is_global


async def check_public_address(url: httpx.URL) -> None:
    """Refuse addresses inside this machine or network: a publisher chooses some of the URLs we fetch
    (CKAN resources, redirects). OPENUA_ALLOW_PRIVATE_FETCH=1 is for your own sources on your own network."""
    if os.environ.get("OPENUA_ALLOW_PRIVATE_FETCH", "").strip() == "1":
        return
    if url.scheme not in {"http", "https"}:
        raise HttpError(f"only http and https are fetched, not {url.scheme}", 0, str(url))
    try:
        found = await asyncio.get_running_loop().getaddrinfo(url.host, None, type=socket.SOCK_STREAM)
    except (OSError, UnicodeError):
        return  # no such name: the request itself fails
    if any(_private(info[4][0]) for info in found):
        raise HttpError(f"{url.host} is a private network address; not fetched", 0, str(url))


async def _guard_hop(request: httpx.Request) -> None:
    """Runs for the first request and every redirect."""
    await check_public_address(request.url)
    host, names = request.extensions.get("openua_origin", (request.url.host, ()))
    if request.url.host != host:  # our headers may carry a key meant for the first host only
        for name in names:
            if name.lower() not in CONDITIONS:
                request.headers.pop(name, None)


async def _read_capped(response: httpx.Response, max_bytes: int) -> bytes:
    """The decompressed body, giving up as soon as it passes ``max_bytes``."""
    chunks: list[bytes] = []
    size = 0
    async for chunk in response.aiter_bytes():
        size += len(chunk)
        if size > max_bytes:
            raise HttpError(f"response too large (over {max_bytes} bytes)", response.status_code, str(response.url))
        chunks.append(chunk)
    return b"".join(chunks)


def make_ssl_context() -> ssl.SSLContext:
    return truststore.SSLContext(ssl.PROTOCOL_TLS_CLIENT)


class Http:
    """A small wrapper over ``httpx.AsyncClient`` with retries and system trust."""

    def __init__(
        self,
        timeout: float = 45.0,
        user_agent: str = "OpenUA/0.1",
        retries: int = 2,
        min_interval: float = PER_HOST_MIN_INTERVAL,
        host_intervals: dict[str, float] | None = None,
    ) -> None:
        self._timeout = timeout
        self._user_agent = user_agent
        self._retries = max(0, retries)
        self._min_interval = max(0.0, min_interval)
        self._host_intervals = dict(HOST_MIN_INTERVAL if host_intervals is None else host_intervals)
        self._client: httpx.AsyncClient | None = None
        self._lock = asyncio.Lock()
        self._host_slots: dict[str, asyncio.Semaphore] = {}
        self._host_last: dict[str, float] = {}
        self.robots = RobotsCache()  # read by recipes that crawl pages (see openua/robots.py)
        self.datasets = DatasetIndex()  # when each CKAN dataset last changed (see openua/datasets.py)

    def _host_slot(self, url: str) -> asyncio.Semaphore:
        host = urlsplit(url).hostname or "?"
        slot = self._host_slots.get(host)
        if slot is None:
            slot = self._host_slots[host] = asyncio.Semaphore(PER_HOST_CONCURRENCY)
        return slot

    async def _pace(self, url: str) -> None:
        """Space request starts to one host; the slot is reserved before sleeping so waiters never collide."""
        host = urlsplit(url).hostname or "?"
        interval = self._host_intervals.get(host, self._min_interval)
        if interval <= 0:
            return
        now = time.monotonic()
        start = max(now, self._host_last.get(host, 0.0) + interval)
        self._host_last[host] = start
        if start > now:
            await asyncio.sleep(start - now)

    async def _get_client(self) -> httpx.AsyncClient:
        async with self._lock:
            if self._client is None:
                self._client = httpx.AsyncClient(
                    verify=make_ssl_context(),
                    timeout=httpx.Timeout(self._timeout, connect=30.0),
                    headers={"User-Agent": self._user_agent, "Accept": "*/*", "Accept-Language": "uk,en;q=0.8"},
                    follow_redirects=True,
                    event_hooks={"request": [_guard_hop]},
                )
            return self._client

    async def aclose(self) -> None:
        if self._client is not None:
            await self._client.aclose()
            self._client = None

    async def request(
        self,
        method: str,
        url: str,
        *,
        params: dict[str, Any] | None = None,
        headers: dict[str, str] | None = None,
        json_body: Any = None,
        data: Any = None,
        content: bytes | None = None,
        max_bytes: int = 200 * 1024 * 1024,
        lookup: bool = False,
    ) -> HttpResponse:
        client = await self._get_client()
        last_error: Exception | None = None
        for attempt in range(self._retries + 1):
            try:
                async with self._host_slot(url):
                    await self._pace(url)
                    request = client.build_request(
                        method, url, params=params or None, headers=headers or None, json=json_body, data=data, content=content
                    )
                    request.extensions["openua_origin"] = (request.url.host, tuple(headers or ()))
                    response = await client.send(request, stream=True)
                    try:
                        received = await _read_capped(response, max_bytes)
                    finally:
                        await response.aclose()
                if response.status_code in RETRYABLE_STATUS and attempt < self._retries:
                    delay = RETRY_BACKOFF_SECONDS[min(attempt, len(RETRY_BACKOFF_SECONDS) - 1)]
                    if response.status_code == 429:
                        delay = RATE_LIMIT_BACKOFF_SECONDS
                    log.info("retrying %s %s after HTTP %s in %.0fs", method, url, response.status_code, delay)
                    await asyncio.sleep(delay)
                    continue
                return HttpResponse(
                    status=response.status_code,
                    url=str(response.url),
                    content=received,
                    headers={k.lower(): v for k, v in response.headers.items()},
                    sent_bytes=response.num_bytes_downloaded,
                )
            except httpx.TransportError as exc:
                last_error = exc
                if attempt < self._retries:
                    delay = RETRY_BACKOFF_SECONDS[min(attempt, len(RETRY_BACKOFF_SECONDS) - 1)]
                    log.info("retrying %s %s after %s in %.0fs", method, url, type(exc).__name__, delay)
                    await asyncio.sleep(delay)
                    continue
        raise HttpError(f"{type(last_error).__name__}: {last_error}", 0, url)

    # Change marks a recipe reads: a plain pull ignores them, openua.checks.ChangeCheck may end the pull there.
    def stop_if(self, mark: str) -> None: ...
    def mark(self, value: str) -> None: ...

    async def get(self, url: str, **kwargs: Any) -> HttpResponse:
        return await self.request("GET", url, **kwargs)

    async def post(self, url: str, **kwargs: Any) -> HttpResponse:
        return await self.request("POST", url, **kwargs)
