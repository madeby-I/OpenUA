# MCP server

OpenUA is also a [Model Context Protocol](https://modelcontextprotocol.io/) server, so Claude Desktop,
Claude Code or any MCP client can read Ukrainian public data through it, with the same data policy as
the portal.

## Connect

[Install OpenUA](../README.md#install), then run the line for your app:

```bash
openua connect claude-code      # or codex, claude-desktop, cursor, vscode
```

`openua connect` alone lists the apps it finds. `--show` prints what would change, `--remove` undoes it. Claude
Code and Codex also get a [skill](../plugin/skills/openua/SKILL.md): which tool to start with, and to state the
date and source of every number. For Claude Desktop and Cursor it edits their JSON settings, keeps everything
else in them and saves the old file next to it as `.before-openua`.

The apps start `openua mcp`, which talks over stdio. It looks for data on every call:

1. a running `openua serve` or `openua demo` on this computer, if one answers;
2. otherwise the live site, https://openua.pages.dev (it checks its sources every 15 minutes), for pages, sources, categories, statistics and a source's newest
   records;
3. otherwise the bundled sample, which it unpacks once: `search_records`, `query_sql`, `fetch_now`, `get_records`
   with `q`, and every tool while the site cannot be reached.

Answers from the site or the sample carry `answered_from`: which of the two, and how old (a list carries it on its
first item). For a page or a source the site's time is when it last checked, and, for a source, when the data last
changed. One answer never mixes them. The site gives only a handful of records per source.

What the site is sent: only the id of a page or a source, in a fixed address, plus what any web request shows (your
IP address, the time, OpenUA's User-Agent). No search words, no SQL. Answers are kept in memory for a minute.
`OPENUA_LIVE=0` switches the site off; `OPENUA_LIVE_URL` points at another copy of it.

With `OPENUA_API_URL` set, it uses that server and nothing else. `openua mcp --check` tries the tools and prints
one line, naming what it read. With `OPENUA_LIVE=0`:

```
10 tools work, reading a sample from <!--fact:demo_date-->2026-12-25<!--/fact-->: Inflation and prices, annual inflation 12.0%
```

### By hand

Any client that starts a command can run `openua mcp`:

```json
{
  "mcpServers": {
    "openua": {"command": "/full/path/to/openua", "args": ["mcp"]}
  }
}
```

A running server also speaks **Streamable HTTP** at `/mcp` (`OPENUA_MCP_HTTP=0` turns it off):

```bash
claude mcp add --transport http openua http://127.0.0.1:8790/mcp
```

## Tools

| tool | what it does |
|---|---|
| `list_views` | the portal's pages by topic, with one-line summaries; the best first step |
| `read_view` | one page exactly as people see it: headline number and every block |
| `list_sources` | sources with their fetch state; optional words and category |
| `list_categories` | categories with source counts |
| `describe_source` | one source in full: fields, columns, sample records, recent pulls |
| `get_records` | the latest records of one source, optionally filtered by text |
| `query_sql` | read-only DuckDB SQL; each source has a typed table `t_<id with underscores>` |
| `search_records` | full-text search across every record |
| `fetch_now` | pull one source from its publisher now |
| `lake_stats` | lake totals and scheduler state |

The resource `openua://catalog` is the whole catalog as JSON.

## Real answers

From `openua demo` (data from <!--fact:demo_date-->2026-12-25<!--/fact-->), with the official MCP Python
client over Streamable HTTP:

```python
import asyncio, json
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client

async def main():
    async with streamable_http_client("http://127.0.0.1:8790/mcp") as (read, write), ClientSession(read, write) as s:
        await s.initialize()
        rates = await s.call_tool("query_sql", {"sql": "SELECT cc, rate, exchangedate FROM t_nbu_exchange_rates "
                                                       "WHERE cc IN ('USD','EUR') ORDER BY cc", "limit": 5})
        print(rates.content[0].text)
        page = json.loads((await s.call_tool("read_view", {"view_id": "economy-inflation"})).content[0].text)
        print(page["title"]["en"], page["headline"]["value"], page["headline"]["caption"]["en"])

asyncio.run(main())
```

```
{"columns":["cc","rate","exchangedate"],"rows":[["EUR",48.0318,"25.12.2026"],["USD",44.9557,"25.12.2026"]],"row_count":2,"truncated":false}
Inflation and prices 12.0 Annual inflation
```

Ask Claude something like "What was annual inflation in Ukraine in the latest month, and how does the
key policy rate compare?" and it will call `list_views`, then `read_view`, and answer from the page.

## Limits

`query_sql` follows the same rules as the REST API: one read statement, the data policy's views, a time
limit, no files outside the data folder, no network. On an install with `OPENUA_ALLOWED_USERS`, `/mcp`
needs the same signed-in identity as the other costly endpoints ([SELF_HOSTING.md](SELF_HOSTING.md)).
