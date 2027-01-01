# Changelog

All notable changes. The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and the
project uses [Semantic Versioning](https://semver.org/).

## 1.1.4 (2027-01-01)

- The server can copy its database once a day and check every copy by reading all of it. The three newest good copies are
  kept. It is off until you set `OPENUA_COPY_DIR`, and the disk must be able to clone files (APFS, btrfs or XFS).
- `openua copies` lists them, and `openua copies --restore` goes back to one. How: docs/SELF_HOSTING.md, "A copy every day".
- With copies on, `GET /api/health` says how they are, and `GET /api/stats` has `copy_late`: `true` when there was no good
  copy for 30 hours. The online copy shows that one answer too.

## 1.1.3 (2027-01-01)

- The contact details of a tender's funders (`funders[].contactPoint`) are hidden, like those of buyers and bidders. The
  stored copy is rebuilt at the next start; until then these records are not shown.
- So are the further contacts of organisations in Prozorro tenders, contracts, framework agreements and Prozorro.Sale
  auctions (`contactPoint`, `organizationEntity.contactPoint`, `additionalContactPoints`).
- One damaged record in the database no longer stops its whole source, nor the other sources at the start. It is left
  out, the log names its source and key, and it is back once the publisher sends it again.
- Hiding fields in the largest sources needs about a fifth less memory, so saving new tenders fails less often on a
  server with a 4 GB limit. The stored data is the same.

## 1.1.2 (2027-01-01)

- When DuckDB gives up on the database file ("database has been invalidated"), the server says so once in its log and
  ends, so that launchd or systemd starts it again. Before, it ran on without one new number. `GET /api/health` answers
  503 meanwhile. If it keeps happening, the server waits 5 to 60 minutes before it ends and asks no publisher.
- The page "Who wins tenders" reads each tender once instead of once per field. It needed more than 5 GB of memory, now
  about 1 GB, so its numbers no longer go missing on a server with a 4 GB limit. The figures are the same.
- When a part of a page cannot be read, the log names the page and the part.

## 1.1.1 (2026-12-27)

- AI assistants (`openua mcp` on the live site, and the copilot with your own key) are now told when a source was
  really last checked, not the older time a page or source was last sent with.

## 1.1.0 (2026-12-27)

- `openua mcp` without a server of your own now reads the live site, https://openua.pages.dev, which checks its sources
  every 15 minutes. Searching all records, SQL, `fetch_now` and `get_records` with `q` still use the bundled sample, as does everything when the site cannot be
  reached.
- Every such answer says where it is from and how old it is (`answered_from`).
- `lake_stats` over MCP gives the totals without the two long per-source lists, so an assistant can read it.
- `OPENUA_LIVE=0` switches the site off; `OPENUA_LIVE_URL` points at another copy.

## 1.0.0 (2026-12-26)

The first version.

- A catalog of public Ukrainian data sources, an engine that pulls them into one DuckDB file, and pages, a portal,
  a REST API, an MCP server and a copilot on top. Data is shown in Ukrainian and English.
- The live site is open to everyone at https://openua.pages.dev.
- Checks as often as every 15 minutes (`OPENUA_CHECK_SECONDS`) that download only what changed. The rounds keep to the
  clock: a countdown on the pages ends when the new data arrives, and every number says when it was last checked.
- One data policy on every read surface: sources switched off for personal data, robots.txt or wartime safety,
  personal fields blanked, licence classes.
- One-line install (`install.sh`): the package carries the catalog, the pages, the portal and the sample, so no
  clone is needed.
- `openua connect` adds the MCP server to Claude Code, Codex, Claude Desktop, Cursor and VS Code, and takes it out.
- `openua mcp` works without a running server: it reads the bundled sample until one answers.
- For assistants: `docs/AI_SETUP.md`, `AGENTS.md`, a Claude Code plugin with a skill, and a "Copy for your AI"
  button in the portal.
- The copilot works with a visitor's own key for Claude, OpenAI, Gemini or OpenRouter. The key stays in their browser
  and the questions go straight to that service. An answer links only to addresses from the data and to OpenUA's own
  pages.
- Saved chats with the copilot, kept only in the visitor's browser, with a full window, search, rename and delete,
  and a temporary chat that is not kept. A Stop button ends an answer that is being written.
- `openua demo` and a bundled, dated sample of <!--fact:demo_sources-->122<!--/fact--> openly licensed
  sources (`demo/`, built by `scripts/build_demo.py`), so a fresh clone runs without keys or pulls.
  The demo blanks contact details and leaves out rows that name sole traders.
- A page with one button that copies the setup for an AI (`docs/index.html`).
- Moving pictures in the README, drawn from the repository's own data (`scripts/readme_art.py`) or recorded from
  the portal (`scripts/record_tour.mjs`).
- Every push is tested on Python 3.12 to 3.14, and the one-line install on a clean Linux machine (weekly on macOS).
  `uv.lock` pins the exact versions the tests use.
- `make setup`, `make demo`, `make test`, `make lint`, `make coverage`, `make check-public`, `make docs`.
- `scripts/check_public.py`: scans the tree and the git history for secrets and private strings.
- `scripts/facts.py`: every number the docs state is computed from the repository and checked by a test.
- `scripts/check_pages.py`: how many pages of a running install show data.
- Documentation: architecture, self-hosting, API, MCP, adding a source, design; community files (licence,
  contributing, security, code of conduct, citation).
