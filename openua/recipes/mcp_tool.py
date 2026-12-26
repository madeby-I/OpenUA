"""MCP recipe: spawn an external MCP server (stdio) and call one or more of its tools.

Example (community Silpo grocery server; the first call only selects a store):
    "mcp": {"command": "npx", "args": ["-y", "silpo-mcp@2.0.0"],
            "calls": [{"tool": "set_delivery_address", "arguments": {"latitude": 50.45, "longitude": 30.52}, "record": false},
                      {"tool": "get_product", "arguments": {"slug": "..."}, "label": "milk"}]}
Calls run in order inside one MCP session. A call with ``"record": false`` is executed but not stored.
"""

from __future__ import annotations

import asyncio
import json
import logging
from typing import Any

from mcp import ClientSession
from mcp.client.stdio import StdioServerParameters, get_default_environment, stdio_client

from ..catalog import Source, substitute_env
from ..config import Settings
from ..http import Http
from .base import FetchResult, RecipeError
from .common import extract_records

log = logging.getLogger("openua.recipes.mcp")

STARTUP_GRACE_SECONDS = 60


def _leaf_exceptions(group: BaseExceptionGroup) -> list[BaseException]:
    leaves: list[BaseException] = []
    for exc in group.exceptions:
        leaves.extend(_leaf_exceptions(exc) if isinstance(exc, BaseExceptionGroup) else [exc])
    return leaves


def _payload_from_result(result: Any) -> Any:
    structured = getattr(result, "structured_content", None)
    if structured:
        return structured
    texts: list[str] = []
    for block in getattr(result, "content", None) or []:
        text = getattr(block, "text", None)
        if isinstance(text, str):
            texts.append(text)
    joined = "\n".join(texts).strip()
    if not joined:
        return []
    try:
        return json.loads(joined)
    except json.JSONDecodeError:
        return [{"text": joined}]


async def fetch(source: Source, http: Http, settings: Settings) -> FetchResult:
    conf = source.recipe.mcp
    command = conf.get("command")
    if not command:
        raise RecipeError(f"{source.id}: recipe.mcp.command is required")
    calls = conf.get("calls") or ([{"tool": conf["tool"], "arguments": conf.get("arguments") or {}}] if conf.get("tool") else [])
    if not calls:
        raise RecipeError(f"{source.id}: recipe.mcp needs 'tool' or 'calls'")
    env = dict(get_default_environment())
    for key, value in (conf.get("env") or {}).items():
        env[key] = substitute_env(str(value), source)
    params = StdioServerParameters(command=command, args=list(conf.get("args") or []), env=env, cwd=conf.get("cwd"))
    records: list[dict[str, Any]] = []
    raw_bytes = 0

    async def _run() -> None:
        nonlocal raw_bytes
        async with stdio_client(params) as (read, write), ClientSession(read, write) as session:
            await session.initialize()
            for index, call in enumerate(calls):
                tool = call.get("tool")
                if not tool:
                    raise RecipeError(f"{source.id}: call #{index} has no tool name")
                arguments = {k: (substitute_env(v, source) if isinstance(v, str) else v) for k, v in (call.get("arguments") or {}).items()}
                result = await session.call_tool(tool, arguments, read_timeout_seconds=settings.http_timeout)
                if getattr(result, "is_error", False):
                    raise RecipeError(f"{source.id}: MCP tool {tool} returned an error: {_payload_from_result(result)}")
                payload = _payload_from_result(result)
                raw_bytes += len(json.dumps(payload, ensure_ascii=False, default=str))
                if call.get("record") is False:  # setup call (e.g. choose a store), not data
                    continue
                chunk = extract_records(payload, call.get("records_path", source.recipe.records_path))
                label = call.get("label") or tool
                records.extend({**r, "_call": label} for r in chunk)

    try:
        await asyncio.wait_for(_run(), timeout=settings.http_timeout * len(calls) + STARTUP_GRACE_SECONDS)
    except TimeoutError as exc:
        raise RecipeError(f"{source.id}: MCP server {command} timed out") from exc
    except FileNotFoundError as exc:
        raise RecipeError(f"{source.id}: MCP command not found: {command}") from exc
    except BaseExceptionGroup as group:  # anyio task groups wrap the real error
        leaves = _leaf_exceptions(group)
        recipe_errors = [e for e in leaves if isinstance(e, RecipeError)]
        if recipe_errors:
            raise recipe_errors[0] from group
        detail = "; ".join(f"{type(e).__name__}: {e}" for e in leaves[:3])
        raise RecipeError(f"{source.id}: MCP session failed: {detail}") from group
    return FetchResult(records=records, raw_bytes=raw_bytes, meta={"calls": len(calls), "command": command})
