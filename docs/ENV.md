# Environment variables

OpenUA reads configuration from the process environment only. Export them in your shell,
your process manager, or the container runtime.

## Core

| Variable | Default | Meaning |
| --- | --- | --- |
| `OPENUA_DATA_DIR` | `./data` in a clone, `~/.local/share/openua` when installed | Lake file and snapshots live here |
| `OPENUA_DB` | `$OPENUA_DATA_DIR/lake.duckdb` | DuckDB file |
| `OPENUA_CATALOG_DIR` | `./catalog` | Source declarations |
| `OPENUA_WEB_DIR` | `./web` | Static portal |
| `OPENUA_HOST` / `OPENUA_PORT` | `127.0.0.1` / `8790` | Bind address |
| `OPENUA_API_URL` | `http://$HOST:$PORT` | The one server `openua mcp` (stdio) may use. Unset: a server at the default address, or else the live site and the bundled sample |
| `OPENUA_LIVE` | on | `0`: `openua mcp` never asks the live site, only a server of yours or the sample |
| `OPENUA_LIVE_URL` | `https://openua.pages.dev` | The live site `openua mcp` reads when no server runs |
| `OPENUA_SCHEDULER` | `1` | Run the refresh loop inside the API process |
| `OPENUA_INCLUDE_PERSONAL_DATA` | `0` | Private installs only: show the personal data the policy hides (see docs/DATA_POLICY.md; robots and wartime rules stay) |
| `OPENUA_FETCH_CONCURRENCY` | `12` | Parallel upstream fetches (each host is also paced separately; data.gov.ua at one request per 3 s) |
| `OPENUA_HTTP_TIMEOUT` | `45` | Seconds per upstream request |
| `OPENUA_MAX_RECORDS` | `50000` | Hard cap per fetch |
| `OPENUA_SNAPSHOT_KEEP` | `60` | Snapshots kept per source: the latest few, then the last one of each day (identical pulls never add one) |
| `OPENUA_CHECK_SECONDS` | `0` | Look at every source at least this often, e.g. `900` for 15 minutes; `0` keeps each source's own `refresh_seconds`. See "Checking often" below |
| `OPENUA_CHECK_DAILY_MB` | `200` | What the repeated checks of one source may download a day when it cannot say whether it changed; `0` = no limit |
| `OPENUA_QUERY_ROW_LIMIT` | `500` | Default row cap for `/api/query` |
| `OPENUA_USER_AGENT` | `OpenUA/1.0 (open-data lake; follows robots.txt)` | Sent to every upstream. Running your own copy? Add a contact, so a publisher can reach you |
| `OPENUA_MCP_HTTP` | `1` | Mount the MCP server at `/mcp` |
| `OPENUA_VIEWS_DIR` | `./views` | Topic and page definitions |
| `OPENUA_DUCKDB_MEMORY` / `OPENUA_DUCKDB_THREADS` | half the RAM, at most 8 GB / all cores but one | Caps on the lake, e.g. `2GB` and `3` |
| `OPENUA_COPY_DIR` | — | A folder for one checked copy of the lake a day (see "A copy every day" in [SELF_HOSTING.md](SELF_HOSTING.md)). Unset: no copies. On the same disk as the lake, outside `OPENUA_DATA_DIR` |
| `OPENUA_COPY_AT` | `04:00` | From when, in the computer's local time. What is missed within 6 hours waits for the next day |
| `OPENUA_COPY_BUSY_LOCK` | — | No copy while another program holds a lock (`flock`) on this file, e.g. your release script |
| `OPENUA_DUCKDB_TEMP` | `10GB` | Most disk a query may spill to |
| `OPENUA_ALLOW_PRIVATE_FETCH` | `0` | `1` lets sources fetch addresses on this machine or your network (only for your own sources) |

### Checking often

With `OPENUA_CHECK_SECONDS=900` a source is looked at every 15 minutes unless a rule below asks for longer, and only
what changed is downloaded:

- a portal's list of changes, or the server's own "not modified" answer, costs next to nothing;
- a source that offers neither is downloaded and compared, within `OPENUA_CHECK_DAILY_MB` a day. A 10 MB file then
  comes round every 72 minutes instead of every 15;
- a publisher that answers "too many requests" is asked half as often, until it stops saying so;
- a publisher with a published limit is kept inside it (`HOST_MIN_CHECK` and `HOST_DAILY_BYTES` in `openua/checks.py`);
- a source with `min_check_seconds` in its catalog entry waits at least that long: a list read page by page
  in full on every check, such as the six big Prozorro.Sale lists and TED, is read once an hour;
- no source is ever checked less often than its own `refresh_seconds`.

The portal shows a countdown to the next round. With `0` there is no common round and no countdown.

By the catalog's rules alone, <!--fact:round_sources-->947<!--/fact--> of
the <!--fact:sources_without_key-->974<!--/fact--> sources that need no key are due in every round of 15 minutes,
and <!--fact:round_slower-->27<!--/fact--> wait longer. Refusals and big files make a real round reach a few dozen fewer.

Leave it at `0` unless many people read your copy: a public portal should not answer the same question for
everyone who tries OpenUA at home.

## Access

| Variable | Default | Meaning |
| --- | --- | --- |
| `OPENUA_ALLOWED_USERS` | — | Comma-separated sign-ins allowed to use SQL, search, fetch, reload, the copilot and MCP; the identity comes from the `Tailscale-User-Login` header set by your proxy (docs/SELF_HOSTING.md). Unset: everything is open, for a machine only you can reach |
| `OPENUA_ALLOWED_HOSTS` | — | Comma-separated host names to answer to besides `localhost`, `127.0.0.1` and `[::1]`, e.g. your proxy's domain. `*.ts.net` names are accepted whenever `OPENUA_ALLOWED_USERS` is set |
| `OPENUA_ALLOW_OPEN` | `0` | `1` serves other machines with no owner list: everyone who can reach the port can use SQL, fetch and the copilot |
| `OPENUA_CORS_ORIGINS` | — | Comma-separated origins allowed to call the API from a browser |
| `OPENUA_RATE_SCALE` | `1` | Multiplies every per-client rate limit (e.g. `20` on a development machine where many tools share one address) |

## Copilot

| Variable | Default | Meaning |
| --- | --- | --- |
| `ANTHROPIC_API_KEY` | — | Required for the copilot (`/api/copilot/chat`) |
| `OPENUA_MODEL` | `claude-opus-5-5` | Any current Claude model id, e.g. `claude-sonnet-5-5` |
| `OPENUA_COPILOT` | `1` | Disable with `0` |
| `OPENUA_FALLBACKS` | `1` | Server-side refusal fallbacks (dropped automatically if the API rejects the beta) |

## English translation of the data

Page data (tender titles, headlines, names) is Ukrainian. In English mode the portal shows a stored
English version next to each original (`<field>__en` in the API); regions, cities, periods and legal
forms come from a fixed vocabulary (`openua/data/vocab_en.json`), names fall back to the official
romanisation, everything else is queued in `$OPENUA_DATA_DIR/translations.sqlite`.

| Variable | Default | Meaning |
| --- | --- | --- |
| `OPENUA_TRANSLATE` | off | `ollama` runs a background worker that translates the queue with a local model; `anthropic` uses the Anthropic API instead (paid, only when set explicitly) |
| `OPENUA_TRANSLATE_MODEL` | `qwen3.5:9b` | Ollama model (or a `claude-…` id with `anthropic`) |
| `OPENUA_OLLAMA_URL` | `http://127.0.0.1:11434` | Where Ollama listens |

`openua translate --status | --run | --import FILE | --export FILE` manages the store by hand. Every
answer must keep every number, contain no Cyrillic and have a sane length; otherwise the text stays
queued (flagged after three tries) and the page shows the original.

Default model, measured on 60 real texts from the pages (Ollama 0.24 on the development machine, December 2026),
graded 1–5 against a careful reference translation: `qwen3.5:9b` 4.2 on average at 2.0 s per text in
batches of 6 (3.3 s one at a time, 4.23); all 60 passed validation. `gemma4:12b` does not load on Ollama
0.24.

## Online copy (Cloudflare)

The engine keeps the private Cloudflare copy fresh by pushing the pages and sources that changed
(`openua/push.py`, details in `cloudflare/README.md`). With both `OPENUA_PUSH_URL` and a key set, the
API process pushes every `OPENUA_PUSH_INTERVAL` seconds next to the scheduler; `openua push` does one
push by hand. Without them nothing is sent.

| Variable | Default | Meaning |
| --- | --- | --- |
| `OPENUA_REPO_URL` | — | The public source-code address, linked from the About page; empty hides the link |
| `OPENUA_PUSH_URL` | — | The online copy, e.g. `https://openua.example.workers.dev` (the push goes to `/ingest/live`) |
| `OPENUA_PUSH_KEY` | — | The Worker's `OPENUA_PUSH_KEY` secret. Never printed or logged |
| `OPENUA_PUSH_KEY_FILE` | — | Read the key from the first line of this file instead (mode 600) |
| `OPENUA_PUSH_INTERVAL` | `600` | Seconds between pushes (at least 60) |
| `OPENUA_PUSH_DAILY_ROWS` | `25000` | D1 rows the push may write per UTC day. Pages count but always go; sources wait for the next day once it is used up. The free tier's 100k a day is shared by the whole Cloudflare account |

## Source keys

A source whose `auth.env` variable is unset is skipped by the scheduler and shown as
"needs key" in the portal. Set the variable and it starts pulling on the next tick.

| Variable | Source(s) | Where to get it |
| --- | --- | --- |
| `ALERTS_IN_UA_TOKEN` | alerts.in.ua active alerts | https://devs.alerts.in.ua/ |
| `UKRAINEALARM_TOKEN` | ukrainealarm.com alerts | https://api.ukrainealarm.com/ |

The full list of keyed sources, their variables and signup links is generated into `docs/KEYS.md`
(`scripts/gen_sources_md.py`). `openua list` shows which ones are still missing a key.
