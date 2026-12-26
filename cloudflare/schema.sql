-- OpenUA beta analytics and the live layer (Cloudflare D1, database "openua-analytics").
-- Apply: npx wrangler d1 execute openua-analytics --remote --file schema.sql   (idempotent)
-- user_id is an invite id, or 'owner' for the personal master link. Rows older than 180 days are
-- deleted by the Worker's daily cron (worker.js scheduled()).

CREATE TABLE IF NOT EXISTS invites (
  id TEXT PRIMARY KEY,               -- short public id, also inside the tester's cookie
  token_hash TEXT NOT NULL UNIQUE,   -- sha256 of the invite token; the token itself is never stored
  name TEXT NOT NULL,
  note TEXT,
  created_at TEXT NOT NULL,
  revoked_at TEXT,
  first_seen_at TEXT,
  last_seen_at TEXT
);

CREATE TABLE IF NOT EXISTS sessions (
  id TEXT PRIMARY KEY,               -- generated in the browser (30 min idle = new session)
  user_id TEXT NOT NULL,
  started_at TEXT NOT NULL,
  last_at TEXT NOT NULL,
  device TEXT,                       -- desktop | tablet | mobile
  viewport_w INTEGER,
  viewport_h INTEGER,
  lang TEXT,                         -- portal language at session start (uk | en)
  browser_lang TEXT,
  tz TEXT,
  ua TEXT,
  country TEXT,                      -- from Cloudflare, coarse; no IP address is stored
  city TEXT,
  referrer TEXT,
  events INTEGER NOT NULL DEFAULT 0
);

-- One row per browser batch (~every 15 s): events and heat as JSON. One row instead of one per
-- click keeps D1 writes ~4 per batch (free tier: 100k rows written a day). Query with json_each.
CREATE TABLE IF NOT EXISTS batches (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  ts TEXT NOT NULL,                  -- when the Worker received it
  user_id TEXT NOT NULL,
  session_id TEXT NOT NULL,
  n INTEGER NOT NULL,                -- number of events
  events TEXT NOT NULL,              -- JSON [{ts, type, route, label, target, href, x, y, value, data}] (types: ANALYTICS.md)
  heat TEXT                          -- JSON [{route, device, kind (move|click), page_h, cells: [[xPct 0..99, yRow (10 px), count]]}] or NULL
);
CREATE INDEX IF NOT EXISTS batches_session ON batches(session_id, id);

-- Per-tester daily batch budget (protects the D1 write quota from one runaway or hostile tab).
CREATE TABLE IF NOT EXISTS quota (
  user_id TEXT NOT NULL,
  day TEXT NOT NULL,                 -- UTC date
  batches INTEGER NOT NULL DEFAULT 0,
  PRIMARY KEY (user_id, day)
) WITHOUT ROWID;

CREATE TABLE IF NOT EXISTS copilot (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  ts TEXT NOT NULL,
  user_id TEXT NOT NULL,
  session_id TEXT,
  lang TEXT,
  question TEXT NOT NULL,
  answer TEXT,
  error TEXT,
  tools TEXT,                        -- JSON [{name, input}]
  sources TEXT,                      -- JSON [{id, name}]
  model TEXT,
  input_tokens INTEGER,
  output_tokens INTEGER,
  cache_read INTEGER,
  cache_write INTEGER,
  rounds INTEGER,
  ms INTEGER,
  history_turns INTEGER
);
CREATE INDEX IF NOT EXISTS copilot_ts ON copilot(ts);
CREATE INDEX IF NOT EXISTS copilot_user ON copilot(user_id, ts);

-- The live layer (src/live.js): pages and sources pushed by the engine (`openua push`), read before the
-- static files. One row per page or source, so one changed source = one row written. Not analytics:
-- never purged; a row disappears only if its page does. Keys: stats, hubs, sources, hub:<id>,
-- view:<id>, source:<id>, c:views_index, c:sources, c:digest, c:meta.
CREATE TABLE IF NOT EXISTS live (
  key TEXT PRIMARY KEY,
  body TEXT NOT NULL,                -- the API answer (JSON) or the copilot index text
  preview TEXT,                      -- source rows: /api/sources/<id>/preview
  copilot TEXT,                      -- the copilot's text for this page or source (Kyiv time, clipped)
  records TEXT,                      -- source rows: the latest records for the copilot (JSON)
  hash TEXT NOT NULL,                -- from the pusher; also the ETag
  updated_at TEXT NOT NULL           -- when the Worker stored it (stats: when the engine last reported)
) WITHOUT ROWID;

-- Public demo mode (src/counts.js): anonymous page loads by guests, one total per page per Kyiv day.
-- No ids, no IPs, no times: guests are not tracked. Purged with the analytics after 180 days.
CREATE TABLE IF NOT EXISTS page_loads (
  day TEXT NOT NULL,                 -- Kyiv date
  page TEXT NOT NULL,                -- portal route: /, /t/<topic>, /v/<page>, /s/<source>
  loads INTEGER NOT NULL DEFAULT 0,
  PRIMARY KEY (day, page)
) WITHOUT ROWID;

-- Public demo mode (src/guest.js): copilot questions per guest per Kyiv day. `guest` is a keyed hash
-- of the visitor's IP address with a salt that changes every day (the address itself is never
-- stored); the daily cron deletes every row older than today, so a row lives at most about a day.
CREATE TABLE IF NOT EXISTS guest_quota (
  day TEXT NOT NULL,                 -- Kyiv date
  guest TEXT NOT NULL,
  questions INTEGER NOT NULL DEFAULT 0,
  PRIMARY KEY (day, guest)
) WITHOUT ROWID;
