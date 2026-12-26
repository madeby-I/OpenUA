"""Who may use the endpoints that cost money or change state: copilot, SQL, search, fetch, reload, MCP.

``Shield`` runs before everything else: it refuses unknown Host names (DNS rebinding), writes that come from
another site, and, on a non-loopback connection, the identity header and (with no owner list) the request.

Behind ``tailscale serve`` every request from a person's device carries ``Tailscale-User-Login``
(serve sets it and drops any copy the client sent). With ``OPENUA_ALLOWED_USERS`` set, only those
logins pass; reading the portal stays open. Without it (local development) everything is open.
"""

from __future__ import annotations

import ipaddress
import json
from collections.abc import Callable, Mapping
from typing import Any
from urllib.parse import urlsplit

from fastapi import HTTPException, Request

IDENTITY_HEADER = "tailscale-user-login"
DENIED = "Only the owner's Tailscale sign-in can use this."


LOCAL_HOSTS = frozenset({"localhost", "127.0.0.1", "[::1]", "testserver"})
TAILNET_SUFFIX = ".ts.net"
READ_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})
# The visitor's own-key copilot (web/js/ownkey/) talks to these four services straight from the browser.
OWN_KEY_SERVICES = (
    b"https://api.anthropic.com https://api.openai.com https://generativelanguage.googleapis.com https://openrouter.ai"
)
SECURITY_HEADERS = (
    (b"x-content-type-options", b"nosniff"),
    (b"x-frame-options", b"SAMEORIGIN"),
    (b"referrer-policy", b"no-referrer"),
    (b"content-security-policy", b"default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; "
     b"font-src 'self'; img-src 'self' data:; connect-src 'self' " + OWN_KEY_SERVICES + b"; "
     b"frame-ancestors 'self'; base-uri 'none'; "
     b"form-action 'self'"),
)


def host_name(value: str) -> str:
    """The Host header without its port: 'Example.com:443' -> 'example.com', '[::1]:8790' -> '[::1]'."""
    value = value.strip().lower()
    if value.startswith("["):
        return value.split("]", 1)[0] + "]"
    return value.split(":", 1)[0].rstrip(".")


def is_loopback(address: str) -> bool | None:
    """None when ``address`` is not an IP address (a unix socket, the test client)."""
    try:
        ip = ipaddress.ip_address(address.strip("[]"))
    except ValueError:
        return True if address == "localhost" else None
    return (getattr(ip, "ipv4_mapped", None) or ip).is_loopback


async def _refuse(send: Any, status: int, detail: str) -> None:
    body = json.dumps({"detail": detail}).encode()
    await send({"type": "http.response.start", "status": status,
                "headers": [(b"content-type", b"application/json"), (b"content-length", str(len(body)).encode())]})
    await send({"type": "http.response.body", "body": body})


class Shield:
    """ASGI middleware for the whole app."""

    def __init__(self, app: Any, hosts: frozenset[str], tailnet: bool, origins: tuple[str, ...], open_network: bool) -> None:
        self.app = app
        self.hosts = hosts
        self.tailnet = tailnet  # accept *.ts.net names (an owner list is set)
        self.origins = frozenset(origins)
        self.open_network = open_network  # non-loopback connections are allowed

    def _host_ok(self, host: str) -> bool:
        name = host_name(host)
        return name in self.hosts or (self.tailnet and name.endswith(TAILNET_SUFFIX))

    def _same_site(self, headers: dict[str, str]) -> bool:
        origin, site = headers.get("origin"), headers.get("sec-fetch-site")
        if origin and origin in self.origins:
            return True
        if site:
            return site in {"same-origin", "none"}
        return not origin or urlsplit(origin).netloc.lower() == headers.get("host", "").lower()

    async def __call__(self, scope: dict[str, Any], receive: Any, send: Any) -> None:
        if scope.get("type") != "http":
            await self.app(scope, receive, send)
            return
        headers: dict[str, str] = {}
        for key, value in scope.get("headers", []):
            headers.setdefault(key.decode("latin-1").lower(), value.decode("latin-1"))
        if not self._host_ok(headers.get("host", "")):
            await _refuse(send, 400, "Unknown host name. Add it to OPENUA_ALLOWED_HOSTS.")
            return
        # The local address the connection arrived on; a proxy on this machine arrives on loopback.
        server = scope.get("server") or ("", 0)
        if is_loopback(str(server[0])) is False:
            if not self.open_network:
                await _refuse(send, 403, "Open to this machine only. See OPENUA_ALLOWED_USERS in docs/SELF_HOSTING.md.")
                return
            # Anyone on the network can type the identity header; only a local proxy may vouch for a person.
            scope = {**scope, "headers": [(k, v) for k, v in scope["headers"] if k.decode("latin-1").lower() != IDENTITY_HEADER]}
        if scope.get("method") not in READ_METHODS and not self._same_site(headers):
            await _refuse(send, 403, "Cross-site request refused.")
            return

        async def secured(message: dict[str, Any]) -> None:
            if message["type"] == "http.response.start":
                present = {k.lower() for k, _ in message.get("headers", [])}
                extra = [h for h in SECURITY_HEADERS if h[0] not in present]
                message = {**message, "headers": [*message.get("headers", []), *extra]}
            await send(message)

        await self.app(scope, receive, secured)


def viewer_login(headers: Mapping[str, str]) -> str:
    return (headers.get(IDENTITY_HEADER) or "").strip().lower()


def is_allowed(allowed_users: frozenset[str], headers: Mapping[str, str]) -> bool:
    if not allowed_users:
        return True
    return viewer_login(headers) in allowed_users


def owner_guard(allowed_users: frozenset[str]) -> Callable[[Request], None]:
    """FastAPI dependency: 403 unless the caller is an allowed tailnet user (or no list is set)."""

    def require_owner(request: Request) -> None:
        if not is_allowed(allowed_users, request.headers):
            raise HTTPException(status_code=403, detail=DENIED)

    return require_owner


class OwnerOnly:
    """ASGI wrapper with the same rule (and a rate limit), for sub-apps such as the MCP endpoint."""

    def __init__(self, app: Any, allowed_users: frozenset[str], limit: Callable[[Request], None] | None = None) -> None:
        self.app = app
        self.allowed_users = allowed_users
        self.limit = limit

    async def __call__(self, scope: dict[str, Any], receive: Any, send: Any) -> None:
        if scope.get("type") == "http":
            request = Request(scope)
            if not is_allowed(self.allowed_users, request.headers):
                await _refuse(send, 403, DENIED)
                return
            if self.limit is not None:
                try:
                    self.limit(request)
                except HTTPException as exc:
                    await _refuse(send, exc.status_code, str(exc.detail))
                    return
        await self.app(scope, receive, send)
