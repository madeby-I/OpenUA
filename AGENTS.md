# Working on OpenUA

If you were asked to **install or use** OpenUA, follow [docs/AI_SETUP.md](docs/AI_SETUP.md) instead. This page is
for changing the code.

OpenUA pulls public Ukrainian data on a schedule into one DuckDB file and serves it as web pages, a REST API, an
MCP server and a copilot. Python 3.12+ (FastAPI, DuckDB), a portal in plain JavaScript without a build step, and an
optional Cloudflare Worker for an online copy.

## Commands

```bash
make setup      # .venv with the dev tools
make demo       # the portal on sample data, http://127.0.0.1:8790/
make test       # Python and JavaScript tests
make lint       # ruff
.venv/bin/openua validate          # after any change in catalog/ or views/
.venv/bin/python scripts/facts.py  # after a change that moves a number the docs quote
```

One test file: `.venv/bin/python -m pytest -q tests/test_views.py`.

## Where things are

| Path | What it is |
|---|---|
| `catalog/*.json` | the sources: address, recipe, licence, refresh. `policy.json` says what may be shown |
| `views/*.json` | the pages: SQL per block, labels in both languages ([VIEWS_SCHEMA.md](docs/VIEWS_SCHEMA.md)) |
| `openua/` | the engine. `api.py` assembles it, `lake.py` owns DuckDB, `scheduler.py` pulls, `views.py` renders |
| `openua/mcp_server.py`, `standalone.py`, `connect.py` | the MCP tools, the version without a server, adding it to apps |
| `web/` | the portal. Design rules: [DESIGN.md](docs/DESIGN.md) |
| `cloudflare/` | the online copy |
| `demo/` | the bundled sample, built by `scripts/build_demo.py`. Never edit it by hand |

## Rules

- **Never go around a publisher.** `robots.txt`, a refusal or a block means the source is switched off with a reason
  in `catalog/policy.json`.
- **No personal data.** Private people, contacts and debtors stay hidden; anything that could help find troops or
  strikes stays out. Read [DATA_POLICY.md](docs/DATA_POLICY.md) before adding a source.
- **Every number has a date and a source.** A headline or block states its `as_of`.
- **Two languages.** Every label has `uk` and `en`.
- **One writer.** Only the server process opens the lake for writing. Other code goes through the API.
- **Tests come with the change.** They use no network and no keys.
- Commit messages: `type(area): what changed`, for example `fix(views): the dollar rate shows its own date`.
