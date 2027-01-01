# Architecture

OpenUA is one Python process (FastAPI + an asyncio scheduler) over one DuckDB file, plus a static
portal with no build step. This page explains how the parts fit and why they are built the way they are.

![How OpenUA works](images/architecture.svg)

## A pull, step by step

1. **The catalog says what exists.** Each file in `catalog/` lists sources as JSON: where the data is,
   which recipe reads it, how often it changes, its licence ([ADDING_A_SOURCE.md](ADDING_A_SOURCE.md)).
   Pydantic models in `openua/catalog.py` validate every entry at start-up.
2. **The scheduler decides what is due** (`openua/scheduler.py`).
   Every <!--fact:scheduler_tick_seconds-->20<!--/fact--> seconds it picks sources whose next pull time has passed.
3. **A recipe fetches and parses** (`openua/recipes/`): JSON APIs with pagination, CSV and Excel
   (encodings and delimiters sniffed, zip archives opened), RSS, XML, GeoJSON, CKAN portals, HTML tables,
   tools on an MCP server, or a custom Python function: <!--fact:recipe_kinds-->10<!--/fact--> kinds in all.
4. **The lake stores it** (`openua/lake.py`): first as a gzip'd JSON-lines snapshot in
   `data/snapshots/<source>/`, then into DuckDB.
5. **Pages, the API, the MCP server and the copilot read it**, always through the data policy.

## The lake: one writer, two layers

**One writer.** DuckDB allows one writing process per file, so exactly one process owns the lake: the
server. The CLI checks whether a server is running; if so, `openua fetch`, `list` and `query` go through
its HTTP API instead of opening the file (`openua/cli.py`, `Remote` and `Local`). Inside the server,
writes take a lock and each reading thread has its own cursor.

**A small log.** DuckDB writes changes to a log first and folds it into the lake file when no read is open.
So every read ends as soon as its rows are taken, and when the log still passes 64 MB, new reads wait a moment
until the running ones finish and it is folded (`openua/folding.py`). The fold cancels nothing: if a read takes
too long, the engine logs a warning with the size of the log and tries again later. No read lasts longer than
30 seconds, so past 256 MB waiting that long always finds the moment.

**Two layers per source.**

- `records(source_id, record_key, first_seen, last_seen, fetched_at, data JSON)` holds every record of
  every source, keyed by the fields the catalog names (or a hash of the record). Upserts keep
  `first_seen`, so "new since yesterday" is a query, not a feature.
- `t_<source_id>` is a **typed table** rebuilt from the latest snapshot with DuckDB's JSON type
  detection, so SQL users get real columns (`rate DOUBLE`, `exchangedate VARCHAR`) instead of JSON paths.
  If detection fails on a messy source, the next attempt relaxes it, and the last one stores the JSON as
  a single column. A failed typed table never loses the records.

**The archive is the source of truth.** Every snapshot can rebuild the lake: `openua restore` ingests
the newest snapshot of each source on a new machine without touching any publisher. Each source keeps its
newest <!--fact:snapshot_keep-->60<!--/fact--> snapshots.

## Change guards

Publishers change formats without notice, and an empty or broken pull should never overwrite good data.

- **Identical pulls write nothing.** Each snapshot's SHA-256 is compared with the previous one; the same
  bytes only bump `last_seen`, with no new file and no table rebuild.
- **The shrink guard** keeps the last good table when a pull comes back with far fewer rows than the
  previous one, empty, or without a column a page uses. The pull is logged and reported as held; sources
  whose size swings by nature are marked `volatile` in the catalog.
- **The live copy gets only changes.** The push hashes every rendered page and sends only rows whose hash
  changed (see below).

## A check is not a download

The live site looks at most of its sources every 15 minutes (`OPENUA_CHECK_SECONDS`), far more often than most of
them change ([which ones, and which wait longer](../README.md#what-every-15-minutes-means)). `openua/checks.py` stands in for the HTTP client during a pull and ends it as soon as the answer is known:
an open-data portal lists when each of its datasets changed, all in one request (`openua/datasets.py`); a server
that sent an `ETag` or `Last-Modified` answers "304 Not Modified"; otherwise the same bytes are not parsed or
stored again. What it remembers is a few hashes per source (`source_checks`), never an address or a key. The data is
still read in full at the source's own interval (at least a day apart), and always when its recipe changes or a
person asks for a pull.

The statistics office gets one more question, "what changed since?" (`updatedAfter`), so a table without news is never sent.

The rounds keep to the clock, so the portal can count down to the next one (`web/js/pulse.js`). In each quarter of an
hour the sources outside the pages come first, spread over the first half; those behind a figure on a page follow at
minute 9; the push starts two minutes before the quarter ends. A page is sent only when a figure on it changed; the
times of the checks travel separately in one small list (`/api/checks`), which is what "checked 4 min ago" reads.

## The scheduler is fair to publishers

- A big file that cannot say whether it changed has a daily download allowance, and a publisher that answers "too
  many requests" is asked half as often until it stops saying so. Volunteer-run and metered services, and sites
  that refused a faster pace, have a slower pace of their own (`HOST_MIN_CHECK`): no check and no retry comes sooner,
  whatever the catalog says.
- At most <!--fact:per_host_pulls-->2<!--/fact--> pulls run against the same host at once, and at
  most <!--fact:fetch_concurrency-->12<!--/fact--> in total, so one portal with hundreds of datasets cannot
  crowd out the rest or get us blocked.
- A failing source is retried after a few minutes, then exponentially less often, but never less often
  than its normal refresh interval and never more than <!--fact:max_backoff_days-->3<!--/fact--> days apart.
  A source whose publisher keeps answering "400 Bad Request" is the exception: from the second such answer in a row
  it backs off past its own interval, to once a day.
- Before fetching a web page or an unofficial endpoint the engine reads that host's `robots.txt`
  (`openua/robots.py`) and stops if it disallows us. Requests carry a User-Agent with a link to this
  repository.
- On shutdown, pulls in flight are cancelled; their state is untouched, so they are simply due again.

## The data policy is applied when data is read

`catalog/policy.json` holds every decision about what may be shown: sources switched off (personal data,
robots.txt, wartime safety), fields blanked (a contact person's phone), rows about private people in
sources that mix them with companies, and the licence class of each source
([DATA_POLICY.md](DATA_POLICY.md)). The rules apply on read, never on write, so a policy change takes
effect at once for data already stored.

- Records and search are masked in Python (`openua/policy.py`, `openua/policy_search.py`).
- **SQL goes through the same rules.** Each reading connection gets temporary views with the same names
  as the real tables, built from the policy (`openua/policy_sql.py`), and a query that tries to reach the
  real tables by their full name is refused. If a view cannot be built, the table is served empty, never
  raw.
- Masked raw JSON for SQL lives in a separate table built per source in Python (`openua/public_records.py`),
  because masking large JSON inside SQL ran out of memory.

## Pages are SQL that never reaches the browser

A topic (`views/*.json`) is a set of pages; a page is a few blocks (big numbers, a table, cards, bars).
Every block carries its SQL and labels in Ukrainian and English. The server runs the SQL, caches the
result for <!--fact:page_cache_seconds-->60<!--/fact--> seconds, and returns labelled values only: the portal
(`web/`, vanilla JavaScript modules, no build step) never sees SQL, table names or record ids. Each page
also reports how fresh its sources are, so it can say "updated 4 minutes ago" or that its data is old.

## English

The interface is bilingual and so is the data. Regions, cities, periods and company forms come from a fixed
vocabulary (`openua/vocab.py`); names of people and places are romanised by the official 2010 rules
(`openua/romanize.py`); other text is translated once, checked (every number kept, no Cyrillic left, a
sane length) and stored (`openua/translate.py`). A text without a translation is shown in the original,
never half-translated.

## The live layer

The full engine needs a real machine; an online copy does not. `openua/online.py` renders exactly what
the portal shows (pages, topics, source previews, copilot indexes) and `openua/push.py` sends the rows
that changed to a Cloudflare Worker every <!--fact:push_minutes-->10<!--/fact--> minutes, within a daily
budget of <!--fact:push_daily_rows-->25,000<!--/fact--> rows. After a restart the pusher asks the Worker
which hashes it holds and sends only the difference. Details: [`cloudflare/README.md`](../cloudflare/README.md).

## How the copilot is kept honest

The copilot (`openua/copilot.py`) is Claude with tools over the lake, streamed to the browser.

- **Pages first.** It reads the curated pages before raw tables, so its numbers match what the person
  sees on screen.
- **Never invent.** The instructions say to answer only from tool results and to say what is missing when
  the lake cannot answer. The sources it used appear under the answer, so every number can be checked.
- **Data is data.** Text inside records, titles and earlier turns is never treated as instructions.
- **Read-only tools.** SQL must be a single `SELECT`/`WITH`-style statement, passes the same policy views,
  stops after <!--fact:query_timeout_seconds-->30<!--/fact--> seconds, and runs in a DuckDB with external
  access off and file access limited to OpenUA's own folder. At
  most <!--fact:copilot_tool_rounds-->8<!--/fact--> tool rounds per question.
- **On topic.** It answers questions about Ukrainian public data and politely declines the rest.

### With the visitor's own key

A visitor can also bring a key for Claude, OpenAI, Gemini or OpenRouter. Then the same loop runs in their
browser (`web/js/ownkey/`), with the same rules, tool names and limits; tests compare the texts.

- **The key** is kept in `sessionStorage`, or in `localStorage` when they tick "Remember on this device"
  (`web/js/ownkey.js`), and is sent only as a header to its own service. Its first letters choose the service; a key
  whose letters name none goes only where the visitor chose to send it. A key pasted into a question by mistake is
  taken out of it.
- **The question** goes to that service directly. The tools read the public JSON every page reads
  (`/api/views/…`, `/api/sources/…`), so our server sees page reads and never the question. The model
  names the page: a name that is not in the lists the browser already holds is not asked for. There is no SQL.
- **The limits.** 8 tool rounds, as above, and 72,000 characters of data per
  question. Then the tools are off for one last round, so the visitor gets an answer for what they paid.
- **The security header** (`connect-src` in `openua/access.py` and `cloudflare/src/worker.js`) lets the page
  call those four services and nothing else. The online copy's dashboard (`/admin`) may call only its own site.
- **What a service returns is untrusted**: answers are escaped like any data, and its error texts, which can
  repeat part of a key, are replaced by our own sentences (`web/js/ownkey/words.js`). An answer links only to
  addresses the data gave and to pages of this site; any other address stays text.
- **The conversation** is a saved chat (below) that follows the key: with a key for this tab only it is kept in
  `sessionStorage` and goes with the tab; with "Remember on this device" it is kept with the other chats. A chat is
  answered one way from its first question, so it never mixes with one held with the site's own copilot. Removing
  the key ends an answer that is being written, in every tab, and asks whether the chats held with it go too
  ("Keep the chats" is the second button). When they go, they go in every tab: the time of the removal stays on the
  device, and a tab that still holds an older key (duplicated, asleep, reopened) wipes them. Each chat knows its key
  by the moment the key was saved (`keyAt`, nothing of the key itself), so chats kept from an earlier key are never
  counted, moved or deleted with a later one, and another key, also of another service, starts a new chat: earlier
  answers never go to another company. Stop, or
  closing the chat, ends the answer and keeps what was written; the site's own copilot finishes its answer instead.
  Beta analytics leave it out ([`ANALYTICS.md`](../cloudflare/ANALYTICS.md)).

### Saved chats

Every chat with the copilot, with either kind of key, is kept in the visitor's browser (`web/js/chats.js`) and
nowhere else: the module makes no request. The list of chats, its search and the full window (`#/ask`) read
from there.

- **Where.** IndexedDB, which has room for hundreds of long chats and changes one chat in one step, so two
  tabs cannot undo each other. A chat with a key that is not remembered lives in `sessionStorage`. A temporary
  chat, or one the browser refuses to store, lives only in the page, and the page says so. When the browser
  is full, the oldest tenth of the chats makes room, up to three times; a chat that still does not fit lives in
  the page and tries again at its next question or finished answer, with old chats making room again, so the
  newest is never the one lost while old ones stay. The page says each of these once. Safari
  may clear a site's storage after seven days without a visit, so nothing promises "forever".
- **The address** of a chat is `#/ask/<id>` with a random id that says nothing about it, so reload, Back and
  a bookmark open the same chat. The page title never names a chat. The testers' script sends every such
  address as plain `/ask`, and titles, the list and the search sit inside `[data-private]`.
- **Deleting is final.** Every change reads the saved chat first, so a chat deleted in one tab is never written
  back by another; open tabs hear of it at once. "Delete all" is there only without a search, counts the chats
  again when pressed, and deletes exactly those: what another tab keeps for its own key alone stays with that tab.
  A damaged entry is skipped or repaired, and only the browser's own refusal is called "blocked". A delete the
  browser refuses is said, and no tab treats that chat as gone; a chat that cannot follow its key when "Remember"
  is switched stays where it was, whole, and that is said too.
- **One writer per answer.** Only the tab that asked writes the answer, about once a second; another tab on
  the same chat redraws when it changes. While it writes, it holds a Web Lock named after the chat, so another tab
  shows "Being written in another tab" only while that is true. Leaving the page stops the answer first (also in
  Safari, which ends a page's requests before it goes), so after a reload or a closed tab the unfinished answer
  reads "Stopped." with "Ask again", and a stopped or broken-off answer shows no token count. A chat deleted, or changed, in another tab while its answer is written
  stops the answer and says which.

## Code map

| module | does |
|---|---|
| `catalog.py`, `policy.py` | load and validate sources and the data policy |
| `scheduler.py`, `checks.py`, `datasets.py`, `http.py`, `robots.py`, `recipes/`, `connectors/` | decide, check, fetch, parse |
| `lake.py`, `folding.py`, `restore.py`, `lake_copy.py`, `copy_check.py`, `public_records.py`, `policy_sql.py`, `policy_search.py` | store and read |
| `views.py`, `display.py`, `autodisplay.py`, `presentation.py` | pages and source previews |
| `vocab.py`, `romanize.py`, `translate.py`, `translate_engines.py` | English |
| `api.py`, `service.py`, `access.py` | the HTTP API and who may call what |
| `mcp_server.py`, `copilot.py`, `copilot_map.py`, `search.py` | MCP and the copilot |
| `web/js/ownkey.js`, `web/js/ownkey/` | the copilot with a visitor's own key |
| `web/js/chats.js`, `chatlist.js`, `askwin.js`, `dock.js`, `chatview.js` | saved chats, their list, the full window, the side panel |
| `online.py`, `push.py` | the live copy |
| `demo.py`, `cli.py`, `config.py` | the demo, the command line, settings |
