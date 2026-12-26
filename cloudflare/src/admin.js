// Owner-only analytics API for the dashboard at /admin. Shapes: ANALYTICS.md.
// Testers are excluded from nothing; the owner's own visits are excluded unless ?owner=1.

import { costUsd } from './cost.js';
import { forgetInvite, sha256Hex } from './gate.js';

const DAY_MS = 86_400_000;
const MAX_HEAT_ROWS = 600; // bounded memory: each row holds at most 2,000 cells
const EXPORT_EVENTS = 10_000;
const INVITE_ID = /^[a-z0-9]{6,32}$/;

function json(data, status = 200) {
  return new Response(JSON.stringify(data), { status, headers: { 'Content-Type': 'application/json; charset=utf-8' } });
}

async function all(db, sql, ...args) {
  const { results } = await db.prepare(sql).bind(...args).all();
  return results || [];
}

async function first(db, sql, ...args) {
  return (await db.prepare(sql).bind(...args).first()) || {};
}

function parse(text, fallback) {
  try {
    return text ? JSON.parse(text) : fallback;
  } catch (_) {
    return fallback;
  }
}

/** Hours to add to UTC for Kyiv today (2 in winter, 3 in summer), so "days" match Ivan's calendar. */
function kyivOffsetHours(now = new Date()) {
  const kyiv = new Date(now.toLocaleString('en-US', { timeZone: 'Europe/Kyiv' }));
  const utc = new Date(now.toLocaleString('en-US', { timeZone: 'UTC' }));
  return Math.round((kyiv - utc) / 3_600_000);
}

function period(url) {
  const days = Math.min(365, Math.max(1, Number(url.searchParams.get('days')) || 30));
  const owner = url.searchParams.get('owner') === '1';
  return { days, since: new Date(Date.now() - days * DAY_MS).toISOString(), owner };
}

// SQL fragment: hide the owner unless asked; always bound as a parameter, never interpolated.
const who = (owner, column = 'user_id') => (owner ? `(1 = 1 OR ${column} = ?)` : `${column} != ?`);

// Every event of the period as rows (batches store them as JSON). Binds: since, 'owner'.
const EV = (owner) => `(SELECT b.id AS bid, b.user_id AS user_id, b.session_id AS session_id,
  json_extract(e.value, '$.ts') AS ts, json_extract(e.value, '$.type') AS type, json_extract(e.value, '$.route') AS route,
  json_extract(e.value, '$.label') AS label, json_extract(e.value, '$.target') AS target, json_extract(e.value, '$.href') AS href,
  json_extract(e.value, '$.x') AS x, json_extract(e.value, '$.y') AS y, json_extract(e.value, '$.value') AS value,
  json_extract(e.value, '$.data') AS data
  FROM batches b, json_each(b.events) e WHERE b.ts >= ? AND ${who(owner, 'b.user_id')})`;
// Every heat row of the period. Binds: since, 'owner'.
const HEAT = (owner) => `(SELECT b.session_id AS session_id, json_extract(h.value, '$.route') AS route,
  json_extract(h.value, '$.device') AS device, json_extract(h.value, '$.kind') AS kind,
  json_extract(h.value, '$.page_h') AS page_h, json_extract(h.value, '$.cells') AS cells
  FROM batches b, json_each(b.heat) h WHERE b.heat IS NOT NULL AND b.ts >= ? AND ${who(owner, 'b.user_id')})`;

async function overview(db, url) {
  const { since, owner } = period(url);
  const hide = 'owner';
  const shift = `+${kyivOffsetHours()} hours`;
  const [totals, sessions, questions, daily, dailyQ, pages, dwell, clicks, dead, rage, searches, devices, countries] = await Promise.all([
    first(db, `SELECT count(DISTINCT user_id) AS users, sum(type = 'pageview') AS pageviews, sum(type = 'click') AS clicks,
      sum(type = 'error') AS errors FROM ${EV(owner)}`, since, hide),
    first(db, `SELECT count(*) AS n, avg((julianday(last_at) - julianday(started_at)) * 86400) AS avg_s FROM sessions
      WHERE started_at >= ? AND ${who(owner)}`, since, hide),
    first(db, `SELECT count(*) AS n FROM copilot WHERE ts >= ? AND user_id != 'guest' AND ${who(owner)}`, since, hide),
    all(db, `SELECT substr(datetime(ts, ?), 1, 10) AS day, count(DISTINCT user_id) AS users, count(DISTINCT session_id) AS sessions,
      sum(type = 'pageview') AS pageviews FROM ${EV(owner)} GROUP BY day ORDER BY day`, shift, since, hide),
    all(db, `SELECT substr(datetime(ts, ?), 1, 10) AS day, count(*) AS questions FROM copilot WHERE ts >= ? AND user_id != 'guest' AND ${who(owner)} GROUP BY day`, shift, since, hide),
    all(db, `SELECT route, count(*) AS views, count(DISTINCT user_id) AS users FROM ${EV(owner)} WHERE type = 'pageview' AND route IS NOT NULL
      GROUP BY route ORDER BY views DESC LIMIT 25`, since, hide),
    all(db, `SELECT route, avg(value) AS avg_ms FROM ${EV(owner)} WHERE type = 'leave' GROUP BY route`, since, hide),
    all(db, `SELECT label, target, route, count(*) AS clicks, count(DISTINCT user_id) AS users FROM ${EV(owner)}
      WHERE type = 'click' AND json_extract(data, '$.interactive') = 1
      GROUP BY label, target, route ORDER BY clicks DESC LIMIT 30`, since, hide),
    all(db, `SELECT label, target, route, count(*) AS clicks FROM ${EV(owner)}
      WHERE type = 'click' AND json_extract(data, '$.interactive') = 0
      GROUP BY label, target, route ORDER BY clicks DESC LIMIT 20`, since, hide),
    all(db, `SELECT label, route, count(*) AS count FROM ${EV(owner)} WHERE type = 'rage'
      GROUP BY label, route ORDER BY count DESC LIMIT 20`, since, hide),
    all(db, `SELECT lower(label) AS query, count(*) AS count, round(avg(value), 1) AS results FROM ${EV(owner)}
      WHERE type = 'search' GROUP BY lower(label) ORDER BY count DESC LIMIT 30`, since, hide),
    all(db, `SELECT coalesce(device, 'unknown') AS device, count(*) AS sessions FROM sessions WHERE started_at >= ? AND ${who(owner)}
      GROUP BY device ORDER BY sessions DESC`, since, hide),
    all(db, `SELECT coalesce(country, '??') AS country, count(*) AS sessions FROM sessions WHERE started_at >= ? AND ${who(owner)}
      GROUP BY country ORDER BY sessions DESC LIMIT 20`, since, hide),
  ]);
  const publicLoads = await publicPages(db, since);
  const qByDay = new Map(dailyQ.map((d) => [d.day, d.questions]));
  const dwellBy = new Map(dwell.map((d) => [d.route, Math.round(d.avg_ms || 0)]));
  return json({
    from: since, to: new Date().toISOString(),
    users: totals.users || 0, sessions: sessions.n || 0, pageviews: totals.pageviews || 0, clicks: totals.clicks || 0,
    questions: questions.n || 0, errors: totals.errors || 0, avg_session_s: Math.round(sessions.avg_s || 0),
    daily: daily.map((d) => ({ ...d, questions: qByDay.get(d.day) || 0 })),
    top_pages: pages.map((p) => ({ ...p, avg_ms: dwellBy.get(p.route) || null })),
    top_clicks: clicks, dead_clicks: dead, rage, searches, devices, countries,
    public: publicLoads,
  });
}

async function users(db, url) {
  const { owner, since } = period(url);
  const [invites, sessionStats, eventStats, questionStats] = await Promise.all([
    all(db, 'SELECT id, name, note, created_at, revoked_at, first_seen_at, last_seen_at FROM invites ORDER BY created_at DESC LIMIT 500'),
    all(db, `SELECT user_id, count(*) AS sessions, max(last_at) AS last_at,
      (SELECT device FROM sessions s2 WHERE s2.user_id = s.user_id ORDER BY last_at DESC LIMIT 1) AS last_device
      FROM sessions s WHERE last_at >= ? GROUP BY user_id`, since),
    all(db, `SELECT user_id, sum(type = 'pageview') AS pageviews, sum(type = 'click') AS clicks FROM ${EV(true)} GROUP BY user_id`, since, 'owner'),
    all(db, 'SELECT user_id, count(*) AS questions FROM copilot WHERE ts >= ? GROUP BY user_id', since),
  ]);
  const by = (rows) => new Map(rows.map((r) => [r.user_id, r]));
  const [s, e, q] = [by(sessionStats), by(eventStats), by(questionStats)];
  const people = owner ? [{ id: 'owner', name: 'Owner (you)', note: null, created_at: null, revoked_at: null, first_seen_at: null, last_seen_at: s.get('owner')?.last_at || null }, ...invites] : invites;
  return json(people.map((p) => ({
    ...p,
    sessions: s.get(p.id)?.sessions || 0, pageviews: e.get(p.id)?.pageviews || 0, clicks: e.get(p.id)?.clicks || 0,
    questions: q.get(p.id)?.questions || 0, last_device: s.get(p.id)?.last_device || null,
  })));
}

const SESSION_FIELDS = `s.id, s.user_id, coalesce(i.name, CASE WHEN s.user_id = 'owner' THEN 'Owner (you)' END) AS name, s.started_at, s.last_at,
  CAST(round((julianday(s.last_at) - julianday(s.started_at)) * 86400) AS INTEGER) AS duration_s, s.device, s.viewport_w, s.viewport_h,
  s.lang, s.country, s.city, s.events,
  (SELECT count(*) FROM batches b, json_each(b.events) e WHERE b.session_id = s.id AND json_extract(e.value, '$.type') = 'pageview') AS pageviews,
  (SELECT count(*) FROM copilot c WHERE c.session_id = s.id) AS questions`;

async function sessions(db, url) {
  const { owner, since } = period(url);
  const user = url.searchParams.get('user');
  const limit = Math.min(500, Math.max(1, Number(url.searchParams.get('limit')) || 50));
  const rows = user
    ? await all(db, `SELECT ${SESSION_FIELDS} FROM sessions s LEFT JOIN invites i ON i.id = s.user_id WHERE s.user_id = ? ORDER BY s.last_at DESC LIMIT ?`, user, limit)
    : await all(db, `SELECT ${SESSION_FIELDS} FROM sessions s LEFT JOIN invites i ON i.id = s.user_id
        WHERE s.last_at >= ? AND ${who(owner, 's.user_id')} ORDER BY s.last_at DESC LIMIT ?`, since, 'owner', limit);
  return json(rows);
}

async function session(db, id) {
  const [row] = await all(db, `SELECT ${SESSION_FIELDS}, s.ua, s.tz, s.browser_lang, s.referrer FROM sessions s
    LEFT JOIN invites i ON i.id = s.user_id WHERE s.id = ?`, id);
  if (!row) return json({ detail: 'not found' }, 404);
  const [events, copilot] = await Promise.all([
    all(db, 'SELECT events FROM batches WHERE session_id = ? ORDER BY id LIMIT 500', id),
    all(db, `SELECT ts, question, answer, error, tools, sources, model, ms, input_tokens, output_tokens, cache_read, cache_write
      FROM copilot WHERE session_id = ? ORDER BY ts`, id),
  ]);
  return json({
    session: row,
    events: events.flatMap((row) => parse(row.events, [])).sort((x, y) => (x.ts < y.ts ? -1 : x.ts > y.ts ? 1 : 0)),
    copilot: copilot.map((c) => ({ ...c, tools: parse(c.tools, []), sources: parse(c.sources, []), cost_usd: costUsd(c) })),
  });
}

async function heatRoutes(db, url) {
  const { since, owner } = period(url);
  return json(await all(db, `SELECT route, device, kind, count(*) AS samples, count(DISTINCT session_id) AS sessions FROM ${HEAT(owner)}
    GROUP BY route, device, kind ORDER BY samples DESC LIMIT 100`, since, 'owner'));
}

async function heatmap(db, url) {
  const { since, owner } = period(url);
  const route = url.searchParams.get('route') || '/';
  const device = url.searchParams.get('device') || 'desktop';
  const kind = url.searchParams.get('kind') === 'click' ? 'click' : 'move';
  const rows = await all(db, `SELECT session_id, page_h, cells FROM ${HEAT(owner)} WHERE route = ? AND device = ? AND kind = ?
    LIMIT ?`, since, 'owner', route, device, kind, MAX_HEAT_ROWS);
  const grid = new Map();
  const sessionIds = new Set();
  let pageH = 0;
  for (const row of rows) {
    sessionIds.add(row.session_id);
    pageH = Math.max(pageH, row.page_h || 0);
    for (const [x, y, n] of parse(row.cells, [])) {
      const key = y * 100 + x;
      grid.set(key, (grid.get(key) || 0) + n);
    }
  }
  let max = 0;
  const cells = [];
  for (const [key, n] of grid) {
    cells.push([key % 100, Math.floor(key / 100), n]);
    if (n > max) max = n;
  }
  return json({ route, device, kind, page_h: pageH, sessions: sessionIds.size, samples: rows.length, max, cells, truncated: rows.length === MAX_HEAT_ROWS });
}

async function copilotLog(db, url) {
  const { since, owner } = period(url);
  const user = url.searchParams.get('user');
  const limit = Math.min(1000, Math.max(1, Number(url.searchParams.get('limit')) || 100));
  const filter = user ? 'c.user_id = ?' : who(owner, 'c.user_id');
  const rows = await all(db, `SELECT c.*, coalesce(i.name, CASE c.user_id WHEN 'owner' THEN 'Owner (you)' WHEN 'guest' THEN 'Public guest (question not kept)' END) AS name FROM copilot c
    LEFT JOIN invites i ON i.id = c.user_id WHERE c.ts >= ? AND ${filter} ORDER BY c.ts DESC LIMIT ?`, since, user || 'owner', limit);
  return json(rows.map((r) => ({ ...r, tools: parse(r.tools, []), sources: parse(r.sources, []), cost_usd: costUsd(r) })));
}

async function errors(db, url) {
  const { since, owner } = period(url);
  const limit = Math.min(1000, Math.max(1, Number(url.searchParams.get('limit')) || 100));
  const rows = await all(db, `SELECT ev.ts, ev.user_id, coalesce(i.name, CASE WHEN ev.user_id = 'owner' THEN 'Owner (you)' END) AS name,
    ev.session_id, ev.route, ev.label, ev.data FROM ${EV(owner)} ev LEFT JOIN invites i ON i.id = ev.user_id
    WHERE ev.type = 'error' ORDER BY ev.ts DESC LIMIT ?`, since, 'owner', limit);
  return json(rows.map((r) => ({ ...r, data: parse(r.data, null) })));
}

async function exportAll(db, url) {
  const { since, owner, days } = period(url);
  const [invites, sessionRows, events, copilot] = await Promise.all([
    all(db, 'SELECT id, name, note, created_at, revoked_at, first_seen_at, last_seen_at FROM invites'),
    all(db, `SELECT * FROM sessions WHERE last_at >= ? AND ${who(owner)}`, since, 'owner'),
    all(db, `SELECT * FROM ${EV(owner)} ORDER BY ts LIMIT ?`, since, 'owner', EXPORT_EVENTS),
    all(db, `SELECT * FROM copilot WHERE ts >= ? AND ${who(owner)} ORDER BY ts`, since, 'owner'),
  ]);
  const body = JSON.stringify({ exported_at: new Date().toISOString(), days, invites, sessions: sessionRows, events, copilot, events_capped_at: EXPORT_EVENTS });
  return new Response(body, {
    headers: {
      'Content-Type': 'application/json; charset=utf-8',
      'Content-Disposition': `attachment; filename="openua-beta-${new Date().toISOString().slice(0, 10)}.json"`,
    },
  });
}

function randomToken(bytes) {
  const raw = new Uint8Array(bytes);
  crypto.getRandomValues(raw);
  return btoa(String.fromCharCode(...raw)).replace(/\+/g, '-').replace(/\//g, '_').replace(/=+$/, '');
}

function randomId() {
  const raw = new Uint8Array(10);
  crypto.getRandomValues(raw);
  return [...raw].map((b) => (b % 36).toString(36)).join('');
}

async function createInvite(db, request, url) {
  let body;
  try {
    body = await request.json();
  } catch (_) {
    return json({ detail: 'expected JSON' }, 400);
  }
  const name = typeof body?.name === 'string' ? body.name.trim().slice(0, 80) : '';
  const note = typeof body?.note === 'string' ? body.note.trim().slice(0, 200) : '';
  if (!name) return json({ detail: 'name is required' }, 400);
  const id = randomId();
  const token = randomToken(32);
  await db.prepare('INSERT INTO invites (id, token_hash, name, note, created_at) VALUES (?, ?, ?, ?, ?)')
    .bind(id, await sha256Hex(`openua-invite-token:${token}`), name, note || null, new Date().toISOString()).run();
  return json({ id, name, note: note || null, link: `${url.origin}/open/${token}` }, 201);
}

async function revokeInvite(db, id) {
  if (!INVITE_ID.test(id)) return json({ detail: 'not found' }, 404);
  const { meta } = await db.prepare('UPDATE invites SET revoked_at = ? WHERE id = ? AND revoked_at IS NULL').bind(new Date().toISOString(), id).run();
  forgetInvite(id);
  return meta?.changes ? json({ ok: true }) : json({ detail: 'not found or already revoked' }, 404);
}

/** Anonymous guest page loads (public demo mode, counts.js): totals only, there is nothing else. */
async function publicPages(db, since) {
  const day = since.slice(0, 10);
  const [total, pages, questions] = await Promise.all([
    first(db, 'SELECT sum(loads) AS loads FROM page_loads WHERE day >= ?', day),
    all(db, 'SELECT page AS route, sum(loads) AS loads FROM page_loads WHERE day >= ? GROUP BY page ORDER BY loads DESC LIMIT 25', day),
    first(db, "SELECT count(*) AS n FROM copilot WHERE user_id = 'guest' AND ts >= ?", since),
  ]);
  return { loads: total.loads || 0, top_pages: pages, questions: questions.n || 0 };
}

/** /admin/api/* — the caller has already checked that this is the owner. */
export async function adminApi(request, env, url) {
  if (!env.DB) return json({ detail: 'analytics database is not configured' }, 503);
  const db = env.DB;
  const path = url.pathname.replace(/^\/admin\/api\//, '');
  if (request.method === 'POST') {
    // Same-origin only: the cookie is SameSite=Lax, and this blocks the remaining cross-origin cases.
    if (request.headers.get('Origin') !== url.origin) return json({ detail: 'cross-origin request refused' }, 403);
    if (path === 'invites') return createInvite(db, request, url);
    const revoke = path.match(/^invites\/([^/]+)\/revoke$/);
    if (revoke) return revokeInvite(db, revoke[1]);
    return json({ detail: 'not found' }, 404);
  }
  if (request.method !== 'GET') return json({ detail: 'method not allowed' }, 405);
  if (path === 'overview') return overview(db, url);
  if (path === 'users') return users(db, url);
  if (path === 'sessions') return sessions(db, url);
  if (path.startsWith('sessions/')) {
    const id = path.slice('sessions/'.length);
    return /^s_[a-z0-9]{8,24}$/.test(id) ? session(db, id) : json({ detail: 'not found' }, 404);
  }
  if (path === 'heat-routes') return heatRoutes(db, url);
  if (path === 'heatmap') return heatmap(db, url);
  if (path === 'copilot') return copilotLog(db, url);
  if (path === 'errors') return errors(db, url);
  if (path === 'export') return exportAll(db, url);
  return json({ detail: 'not found' }, 404);
}
