# OpenUA beta analytics — contract

Who is who: every beta tester gets their own invite link (`/open/<token>`), created on `/admin`.
The tester's cookie carries their invite id, so every event, heat sample and copilot question is
tied to a named person. The owner's master link is user `owner` (recorded, hidden by default).
Testers see a one-time notice that clicks, cursor movement and copilot questions are recorded.

Storage: Cloudflare D1 `openua-analytics`, Western Europe (schema in `schema.sql`): one `batches` row
per browser batch with its events and heat as JSON (≈4 rows written per batch, so the free tier's
100k writes/day goes a long way). No IP addresses are stored; country/city come from Cloudflare's
request metadata. Data older than 180 days is deleted by a daily cron.

Public guests (only with `PUBLIC_DEMO=1`, see README "Go public"): visitors without a link are not
tracked at all. They get no `/t.js`, no cookie and no notice, and `/t/e` answers 404 to them. The Worker
counts only the reads their pages make anyway, as anonymous totals in `page_loads (day, page, loads)`:
one row per portal route per Kyiv day, without ids, addresses or times (shown on the overview as
"Public visitors"). Their copilot questions are rows with `user_id = 'guest'` and only the token counts,
model, rounds, time and error: no question, answer, tools, sources or session. The daily limit per guest
lives in `guest_quota` under a keyed, daily-salted hash of the address, deleted after its day.

Opt-out: the notice has "Don't record me". It sets `localStorage.ou_optout` and the cookie
`ou_optout=1`; `/t.js` stops, the Worker drops their batches, and their copilot questions are counted
for the daily cap but stored without text, answer or tools.

Own key: a tester who saved a key of their own in this browser (`web/js/ownkey.js`) talks to their
service directly, and `/t.js` leaves that conversation out. While a key is saved it records no ⌘K text, no
query of the `/ask` route, no click on a suggested question and no error texts (only that one happened, and
where); clicks inside `[data-private]` (the chat, the key form, the "Ask" line of the search) are never
recorded. The rest (page views, other clicks, cursor heat, the length of copied text) is recorded as usual.
With or without a saved key, `/t.js` replaces a key by `…` in every text it records: ⌘K searches, click labels and links,
page addresses and titles, error texts. It knows a key by its beginning (`sk-`, `AIza`, `AQ.`): a key that starts in
another way is not recognised.

Saved chats (`web/js/chats.js`) stay in the visitor's browser and are never recorded, with or without a key: a
chat's address `#/ask/<id>` is sent as plain `/ask`, also in click links, and chat titles, the list of chats and its
search, and every question and answer in a chat sit inside `[data-private]`. While our copilot is closed
(`data-ou-copilot="closed"`), a ⌘K search is not recorded either: its text can become a question for the visitor's
own key.

## Browser → Worker: `POST /t/e`

Sent by `/t.js` (injected into the portal) every 15 s, on page change and when the tab hides, with
`fetch(keepalive)` / `navigator.sendBeacon`, body = JSON (Content-Type text/plain), at most 64 KB:

```json
{
  "v": 1,
  "sid": "s_k3j2…",                       // session id (also in cookie ou_sid)
  "meta": { "device": "desktop", "vw": 1440, "vh": 900, "lang": "uk", "blang": "en-US", "tz": "America/Los_Angeles", "ref": "" },
  "events": [ { "t": 1761150000000, "type": "click", "route": "/v/exchange-rates", "label": "Курси валют", "target": "a.tile", "href": "#/v/exchange-rates", "x": 42.5, "y": 820, "value": null, "data": { "interactive": true } } ],
  "heat":   [ { "route": "/v/exchange-rates", "device": "desktop", "kind": "move", "page_h": 3120, "cells": [[42, 82, 3], [43, 82, 1]] } ]
}
```

Limits enforced by the Worker: ≤ 100 events and ≤ 20 heat rows per request, ≤ 2,000 heat cells per
request, each cell's count capped at 100; strings truncated (label 160, target 120, href 300, data JSON
2 KB); unknown event types dropped; timestamps outside ±1 day of server time replaced by server time.
`route` must be a real portal route (`/`, `/t|v|s/<id>`, `/data`, `/developers`, `/ask`), otherwise it is
stored as null (events) or dropped (heat), so the dashboard never frames a tester-made address.
Per visitor: 20 batches a minute and 2,000 a day (`quota` table); over that, 429 and nothing written.

### Event types

| type | when | label | value | data |
|---|---|---|---|---|
| `session_start` | first event of a session | — | — | `{dpr, touch}` |
| `pageview` | load and every route change | page title | — | `{query}` (hash query string) |
| `leave` | leaving a route | page title | visible ms on that route | `{scroll}` max scroll depth % |
| `click` | any click/tap | element text or aria-label | — | `{interactive, fixed, external}` |
| `rage` | ≥ 3 clicks in 800 ms within 24 px | element label | click count | — |
| `search` | ⌘K query settled (1.2 s idle) or Enter | the query | result count | — |
| `copy` | text copied | — (the text is not kept) | length | — |
| `error` | JS error / unhandled rejection | message | — | `{source, line}` |
| `perf` | page load | — | load ms | `{ttfb, dcl}` |
| `hidden` / `visible` | tab hidden / shown | — | — | — |
| `notice` | notice shown / accepted / opted out | `shown` / `accepted` / `opted_out` | — | — |

Copilot questions are logged by the Worker itself (table `copilot`), not by `/t.js`: each question
reserves its row before the model runs (atomic insert that enforces 60 questions per tester per 24 h),
and the answer, tools, sources, tokens and time are filled in when the stream ends.

## Worker → dashboard: `/admin/api/*` (owner only, JSON)

Every list excludes the owner unless `?owner=1`. `days` defaults to 30.

- `GET /admin/api/overview?days=7`
  `{ from, to, users, sessions, pageviews, clicks, questions, errors, avg_session_s,
     daily: [{day, users, sessions, pageviews, questions}],
     top_pages: [{route, views, users, avg_ms}],
     top_clicks: [{label, target, route, clicks, users}],
     dead_clicks: [{label, target, route, clicks}],      // clicks on non-interactive things
     rage: [{label, route, count}],
     searches: [{query, count, results}],
     devices: [{device, sessions}], countries: [{country, sessions}] }`
- `GET /admin/api/users`
  `[{id, name, note, created_at, revoked_at, first_seen_at, last_seen_at, sessions, pageviews, clicks, questions, last_device}]`
  (includes invites never opened; `id: "owner"` row only with `?owner=1`)
- `GET /admin/api/sessions?user=<id>&limit=50`
  `[{id, user_id, name, started_at, last_at, duration_s, device, viewport_w, viewport_h, lang, country, city, events, pageviews, questions}]`
- `GET /admin/api/sessions/<id>`
  `{ session: {…as above, ua, tz, browser_lang, referrer},
     events: [{ts, type, route, label, target, href, x, y, value, data}],     // oldest first
     copilot: [{ts, question, answer, error, tools, sources, model, ms, input_tokens, output_tokens}] }`
- `GET /admin/api/heat-routes?days=30`
  `[{route, device, kind, samples, sessions}]` — what has heat data
- `GET /admin/api/heatmap?route=/v/exchange-rates&device=desktop&kind=move&days=30`
  `{ route, device, kind, page_h, sessions, max, cells: [[xPct, yRow, count], …] }`
  xPct = % of the portal's content column (`#view` box: max-width column incl. gutters);
  yRow = page y / 10 px. To draw: load `/?notrack=1#<route>` in an iframe of the device width
  (desktop 1280, tablet 820, mobile 390), read `#view.getBoundingClientRect()` inside it, then
  x = left + xPct/100 × width, y = yRow × 10.
- `GET /admin/api/copilot?limit=100&user=<id>`
  `[{id, ts, user_id, name, session_id, lang, question, answer, error, tools, sources, model,
     input_tokens, output_tokens, cache_read, cache_write, rounds, ms, cost_usd}]`
- `GET /admin/api/errors?limit=100` → `[{ts, user_id, name, session_id, route, label, data}]`
- `GET /admin/api/export?days=30` → everything above as one JSON download.
- `POST /admin/api/invites` body `{name, note}` → `{id, name, note, link}` — the link is shown once.
- `POST /admin/api/invites/<id>/revoke` → `{ok: true}` (their cookie stops working within a minute)

POSTs must come from the same origin (the Worker checks `Origin`).
