# The online copy (Cloudflare Workers)

An optional, read-only copy of the portal and the copilot on Cloudflare Workers, for opening OpenUA
from anywhere while the engine runs at home or on a small server. The lake itself is too big for
Workers, so the engine sends the copy what the portal shows, already rendered, and the copy follows
it within about ten minutes. No deploy is needed for fresh numbers.

- **Private by default.** Nothing loads until you open your personal link (`/open/<key>`) once; it
  stores a cookie. Everyone else sees "private copy". One switch makes it public ("Go public").
- **Live pages.** The engine pushes the topics, pages and sources that changed (`openua push`, or
  every 10 minutes from the API process). Pages refresh themselves; if the engine goes quiet for
  hours they show the date of their data instead of "updated 4 min ago".
- **Static fallback.** `export.py` snapshots everything into `dist/` at deploy time; the Worker serves
  those files for anything not pushed yet.
- **The copilot works** on the same pages and the latest records per source. SQL, full-text search
  and MCP stay in the full install.

## Set up

```bash
cd cloudflare
npm install
npx wrangler d1 create openua-analytics            # prints the database id
cp wrangler.example.jsonc wrangler.jsonc           # git-ignored: put the database id in it
npx wrangler d1 execute openua-analytics --remote --file schema.sql
OPENUA_KEY_FILE=/path/to/file-with-ANTHROPIC_API_KEY ./publish.sh --secrets   # first deploy + secrets
```

Settings that are yours alone (`OPENUA_CF_URL`, `OPENUA_KEY_FILE`, `OPENUA_API_URL`) can live in
`config.local.sh` at the repository root, which is git-ignored and read by `publish.sh` and
`scripts/dev_serve.sh`. Secrets are piped from files into `wrangler secret put`, never typed, echoed
or passed as arguments; the access key is generated into `~/.config/openua/cloudflare-access-key`.

```bash
./publish.sh              # snapshot the running local OpenUA and deploy
./publish.sh --no-export  # redeploy the code only
./publish.sh --rotate     # a new personal link; the old one and its cookies stop working
./publish.sh --link       # print the personal link (it carries the key: keep it out of shared logs)
./publish.sh --no-undo    # deploy without the check and the automatic undo
npm test                  # the Worker's tests
```

## Automatic undo

`publish.sh` notes the live version right before `wrangler deploy` (after any secret change: each one makes a
new version, and an older one would bring the old secret back) and looks at the public address, `vars.PUBLIC_URL`
or else `OPENUA_CF_URL`, with `site-check.mjs`: both start pages with their security headers, every script, module,
style sheet and font they name and every module those import, `/api/health`, `/api/stats`, `/api/checks`,
`/api/hubs` and the first hub, and that `/ingest/live` still asks for the engine's push key. An answer that fails
is asked once more after 2 s before it counts. After the deploy it looks again for about 90 seconds. Two clean
looks in a row, the later one after the 60-second guest cache, keep the new version; the time never runs out on a
clean look, one more look decides. Anything broken that was not broken before, or fewer than 90 % of the sources
with data (one source may always go), means `wrangler rollback` to the noted version (without questions: wrangler's own `--yes` does not
cover them) and a check that it is live again, with one more try if it is not.

- It refuses to deploy when no single version gets 100 % of the traffic: there would be nothing clear to go back to.
- Code, settings and page files go back together. D1 data and secrets do not, and `dist/` on your computer still
  holds the files of the version that was taken back.
- Exit codes: 0 deployed, 1 nothing deployed, 3 deployed and taken back, 4 taken back but the site still does not
  work, the undo itself failed, the checker itself broke (then nothing is taken back), or the script was stopped
  during the check (the message says the command to run by hand); 5 wrangler reported an error, but the site was
  checked and works (the message names the live version).
- Not guarded: two deploys at the same time, from here or anywhere else. The undo goes back to the version noted
  before its own deploy, so it would also take back a deploy made in between.
- It does not see what needs a key or a later round: the copilot, the owner's pages, and whether the engine's next
  push is stored. A private copy (`PUBLIC_DEMO` "0") shows guests only the locked page, so the check keeps any
  deploy there.
- `--no-undo` deploys as before, without looking. `npm test` runs it against a pretend wrangler.

## Live layer

```
engine  --changed rows only-->  POST /ingest/live  -->  D1 table `live` (one row per page or source)
openua/push.py                  src/live.js
portal + copilot  <--  /api/... reads the D1 row (ETag, 304), else the dist/ file
```

- **Rows:** `stats`, `hubs`, `hub:<id>`, `view:<id>`, `source:<id>`, `sources` and the copilot's
  indexes, rendered by `openua/online.py` (the code `export.py` uses too). A row that does not fit in
  one push is skipped and its static file stays.
- **What goes when:** pages first and whenever they change; a source when it was fetched and its data
  changed. Every row counts against `OPENUA_PUSH_DAILY_ROWS` per UTC day; pages are never held back.
  After a restart the pusher asks the Worker for its hashes and sends only the difference.
- **Security:** `/ingest/live` accepts only `Authorization: Bearer <OPENUA_PUSH_KEY>` (constant-time
  compare; no secret set means 404), size and row limits, and a per-address rate limit. It never logs
  keys or bodies. The push key does not open the portal, and the visitor key does not push.
- **Turning it on:** store a push key as the `OPENUA_PUSH_KEY` secret, then give the engine
  `OPENUA_PUSH_URL` and `OPENUA_PUSH_KEY_FILE` ([docs/ENV.md](../docs/ENV.md)). To try it without
  Cloudflare: `OPENUA_ACCESS_KEY=a OPENUA_PUSH_KEY=b node dev/local.js 8898` runs the Worker on Node
  with an in-memory D1.

## Go public

`"PUBLIC_DEMO": "1"` in `wrangler.jsonc`, then `./publish.sh --no-export`. Back: `"0"` and the same
command; nothing to clean up.

- Visitors without a link get the portal. Your link and testers' invites work as before; `/admin`
  stays yours. `/robots.txt` and `/sitemap.xml` let search engines in; pages get a description and a
  sharing preview (`public/og/`, made from real screenshots by `dev/og.js`).
- **Guests are not tracked:** no tracker, no cookie, no notice; only anonymous page-load totals per
  page per day.
- **Copilot limits for guests**, checked in D1 before the model runs: questions per guest per Kyiv day
  (a guest is a salted daily hash of the address, deleted after the day), questions for all guests
  together, and a daily cost ceiling (`COPILOT_GUEST_DAILY`, `COPILOT_SITE_DAILY`,
  `COPILOT_SITE_DAILY_USD`). Any of them at `"0"` closes the copilot to guests, and the page
  says so. Questions from other sites' pages are refused. Guests' questions are not stored, only their
  token counts.

### A shorter address

A Worker's free address carries your account name (`openua.<account>.workers.dev`). A Cloudflare Pages
project has a free one without it. `address/` is such a project: one file that hands every request to the
Worker.

```bash
cd address                                         # set "name" in wrangler.jsonc: <name>.pages.dev
npx wrangler pages project create <name> --production-branch main --force   # --force: a Pages project, not a Worker
npx wrangler pages deploy --branch main
```

Then put `"PUBLIC_URL": "https://<name>.pages.dev"` in the Worker's `wrangler.jsonc` and publish: guests
who open the old address move to the new one, and personal links work at both.

## Beta testers and analytics

Invite each tester by name on `/admin`; each gets their own link, shown once, revocable. What is
recorded for testers (never for guests) is listed in [ANALYTICS.md](ANALYTICS.md) and shown to them in
a one-time notice with "Don't record me"; no IP addresses are stored, and data older than 180 days is
deleted by a daily job. `/admin/?mock=1` shows the dashboard with generated data.

## Limits and costs

Static files are free on Workers; the Worker counts toward the plan's daily requests, and D1 writes
are one row per changed page or source. The copilot uses your Anthropic key; give it a key with its
own spend limit. Per-request logs are off, because they would record the `/open/<key>` address.

`npx wrangler delete openua` removes the Worker and its files. Nothing else depends on it.
