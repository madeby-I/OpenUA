"""A tiny stdio MCP server used by tests/test_connectors.py to exercise the ``mcp`` recipe end to end."""

from __future__ import annotations

from mcp.server.mcpserver import MCPServer

server = MCPServer("fake-shop")
STATE: dict[str, str] = {}


@server.tool(name="choose_store", description="Select a store (setup call, returns text).")
async def choose_store(city: str) -> str:
    STATE["store"] = city
    return f"store set to {city}"


@server.tool(name="get_price", description="Price of one product in the chosen store.")
async def get_price(slug: str) -> dict:
    if "store" not in STATE:
        raise ValueError("choose_store first")
    return {"id": slug, "store": STATE["store"], "price": 10.5 if slug == "milk" else 20.0}


if __name__ == "__main__":
    server.run("stdio")
