import { kyivDay } from './kyiv.js';

// Beta analytics: receives /t.js batches (POST /t/e) and the copilot's per-question log, writes D1.
// Contract and limits: ANALYTICS.md. Everything from the browser is untrusted: validated, clamped,
// truncated; unknown event types are dropped; only real portal routes are kept; a session id can
// only ever belong to one user. Storage is one row per batch (see schema.sql) to spare D1 writes.

export const MAX_BODY = 64_000;
const MAX_EVENTS = 100;
const MAX_HEAT_ROWS = 20;
const MAX_CELLS = 2000; // per batch, across all heat rows
const MAX_CELL_WEIGHT = 100; // one tester can't dominate a heatmap
const DAY_MS = 86_400_000;
export const DAILY_BATCHES = 2000; // per user per UTC day (~8 h of steady use at one batch / 15 s)
// Whole site per UTC day (~16k D1 rows written = 16 % of the free tier). The write quota is per
// Cloudflare ACCOUNT, shared by every Worker on it.
export const SITE_DAILY_BATCHES = 4000;
export const DAILY_QUESTIONS = 60; // per tester per 24 h; the owner is not capped
export const RETENTION_DAYS = 180;
export const OPT_OUT_COOKIE = 'ou_optout';
export const SESSION_ID = /^s_[a-z0-9]{8,24}$/;
// The portal's own routes only: anything else (queries, fragments, made-up paths) is dropped, so the
// dashboard never frames a tester-chosen URL.
export const ROUTE = /^\/(?:(?:t|v|s)\/[a-z0-9][a-z0-9-]{0,120}|data|developers|ask)?$/;
export const EVENT_TYPES = new Set([
  'session_start', 'pageview', 'leave', 'click', 'rage', 'search', 'copy', 'error', 'perf', 'hidden', 'visible', 'notice',
]);
const DEVICES = new Set(['desktop', 'tablet', 'mobile']);
const HEAT_KINDS = new Set(['move', 'click']);

const str = (value, max) => (typeof value === 'string' && value ? value.slice(0, max) : null);
const num = (value, min, max) => (typeof value === 'number' && Number.isFinite(value) ? Math.min(max, Math.max(min, value)) : null);
const int = (value, min, max) => {
  const n = num(value, min, max);
  return n === null ? null : Math.round(n);
};
const route = (value) => (typeof value === 'string' && ROUTE.test(value) ? value : null);

function smallObject(value, max = 2000) {
  if (!value || typeof value !== 'object' || Array.isArray(value)) return null;
  return JSON.stringify(value).length <= max ? value : null;
}

/** Read a request body, refusing (413) as soon as it passes `max` bytes instead of buffering it all. */
export async function readBody(request, max) {
  if (Number(request.headers.get('Content-Length') || 0) > max) throw Object.assign(new Error('too large'), { status: 413 });
  if (!request.body) return '';
  const reader = request.body.getReader();
  const chunks = [];
  let size = 0;
  for (;;) {
    const { done, value } = await reader.read();
    if (done) break;
    size += value.byteLength;
    if (size > max) {
      await reader.cancel().catch(() => {});
      throw Object.assign(new Error('too large'), { status: 413 });
    }
    chunks.push(value);
  }
  const all = new Uint8Array(size);
  let offset = 0;
  for (const chunk of chunks) {
    all.set(chunk, offset);
    offset += chunk.byteLength;
  }
  return new TextDecoder().decode(all);
}

/** Validate one browser batch; returns {sid, meta, events, heat} with safe values, or throws. */
export function cleanBatch(body, now = Date.now()) {
  if (!body || typeof body !== 'object') throw new Error('expected a JSON object');
  if (!SESSION_ID.test(body.sid || '')) throw new Error('bad session id');
  const m = body.meta && typeof body.meta === 'object' ? body.meta : {};
  const meta = {
    device: DEVICES.has(m.device) ? m.device : null,
    vw: int(m.vw, 0, 20000), vh: int(m.vh, 0, 20000),
    lang: str(m.lang, 8), blang: str(m.blang, 35), tz: str(m.tz, 64), ref: str(m.ref, 200),
  };
  const events = (Array.isArray(body.events) ? body.events : []).slice(0, MAX_EVENTS).flatMap((e) => {
    if (!e || typeof e !== 'object' || !EVENT_TYPES.has(e.type)) return [];
    const t = typeof e.t === 'number' && Math.abs(e.t - now) < DAY_MS ? e.t : now;
    return [{
      ts: new Date(t).toISOString(), type: e.type, route: route(e.route), label: str(e.label, 160),
      target: str(e.target, 120), href: str(e.href, 300), x: num(e.x, -1000, 1000), y: num(e.y, 0, 1_000_000),
      value: num(e.value, -1e12, 1e12), data: smallObject(e.data),
    }];
  });
  let budget = MAX_CELLS;
  const heat = (Array.isArray(body.heat) ? body.heat : []).slice(0, MAX_HEAT_ROWS).flatMap((h) => {
    if (!h || typeof h !== 'object' || !DEVICES.has(h.device) || !HEAT_KINDS.has(h.kind) || !route(h.route)) return [];
    const cells = (Array.isArray(h.cells) ? h.cells : []).slice(0, Math.max(0, budget)).flatMap((c) => {
      if (!Array.isArray(c) || c.length !== 3) return [];
      const [x, y, n] = [int(c[0], 0, 99), int(c[1], 0, 100_000), int(c[2], 1, MAX_CELL_WEIGHT)];
      return x === null || y === null || n === null ? [] : [[x, y, n]];
    });
    budget -= cells.length;
    return cells.length ? [{ route: h.route, device: h.device, kind: h.kind, page_h: int(h.page_h, 0, 1_000_000), cells }] : [];
  });
  return { sid: body.sid, meta, events, heat };
}

export function optedOut(request) {
  return (request.headers.get('Cookie') || '').split(';').some((c) => c.trim() === `${OPT_OUT_COOKIE}=1`);
}

/** POST /t/e — store one batch for the identified visitor. */
export async function ingest(request, env, who) {
  if (!env.DB || optedOut(request)) return new Response(null, { status: 204 });
  if (env.INGEST_LIMITER) {
    const { success } = await env.INGEST_LIMITER.limit({ key: who.id });
    if (!success) return new Response('slow down', { status: 429 });
  }
  let batch;
  try {
    batch = cleanBatch(JSON.parse(await readBody(request, MAX_BODY)));
  } catch (error) {
    return new Response(error.status === 413 ? 'too large' : error.message, { status: error.status || 400 });
  }
  if (!batch.events.length && !batch.heat.length) return new Response(null, { status: 204 });
  const db = env.DB;
  const now = new Date().toISOString();
  const day = now.slice(0, 10);
  // Budget check is a read, so an over-budget tab costs no writes at all.
  const used = await db.prepare(`SELECT (SELECT batches FROM quota WHERE user_id = ? AND day = ?) AS mine,
      (SELECT sum(batches) FROM quota WHERE day = ?) AS site`).bind(who.id, day, day).first();
  if ((used?.mine || 0) >= DAILY_BATCHES || (used?.site || 0) >= SITE_DAILY_BATCHES) {
    return new Response('daily budget used', { status: 429 });
  }
  const cf = request.cf || {};
  const { sid, meta } = batch;
  const statements = [
    db.prepare(`INSERT INTO quota (user_id, day, batches) VALUES (?, ?, 1)
      ON CONFLICT(user_id, day) DO UPDATE SET batches = batches + 1`).bind(who.id, day),
    // A session id belongs to the user who created it: a later batch from anyone else changes nothing.
    db.prepare(`INSERT INTO sessions (id, user_id, started_at, last_at, device, viewport_w, viewport_h, lang, browser_lang, tz, ua, country, city, referrer, events)
      VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
      ON CONFLICT(id) DO UPDATE SET last_at = excluded.last_at, events = sessions.events + excluded.events,
        device = COALESCE(excluded.device, sessions.device), viewport_w = COALESCE(excluded.viewport_w, sessions.viewport_w),
        viewport_h = COALESCE(excluded.viewport_h, sessions.viewport_h)
      WHERE sessions.user_id = excluded.user_id`)
      .bind(sid, who.id, now, now, meta.device, meta.vw, meta.vh, meta.lang, meta.blang, meta.tz,
        (request.headers.get('User-Agent') || '').slice(0, 300), cf.country || null, cf.city || null, meta.ref, batch.events.length),
    // Same transaction: only stored if this user owns the session (no check-then-write race).
    db.prepare(`INSERT INTO batches (ts, user_id, session_id, n, events, heat)
      SELECT ?, ?, ?, ?, ?, ? WHERE EXISTS (SELECT 1 FROM sessions WHERE id = ? AND user_id = ?)`)
      .bind(now, who.id, sid, batch.events.length, JSON.stringify(batch.events), batch.heat.length ? JSON.stringify(batch.heat) : null, sid, who.id),
  ];
  if (who.kind === 'tester') {
    // last seen, at most every 10 minutes (one write instead of one per batch)
    statements.push(db.prepare(`UPDATE invites SET last_seen_at = ?, first_seen_at = COALESCE(first_seen_at, ?)
      WHERE id = ? AND (last_seen_at IS NULL OR last_seen_at < ?)`).bind(now, now, who.id, new Date(Date.now() - 600_000).toISOString()));
  }
  const results = await db.batch(statements);
  if (!results[2].meta?.changes) return new Response('session belongs to someone else', { status: 409 });
  return new Response(null, { status: 204 });
}

/**
 * Reserve a copilot question before the model runs: one atomic insert that only succeeds while the
 * tester is under the daily cap (D1 serialises writes, so parallel requests can't all slip through).
 * Returns {id} or {limited: true}; throws if D1 is unavailable (the caller answers 503).
 */
export async function reserveQuestion(env, who, sessionId, body, privateMode) {
  if (!env.DB) return { id: null };
  const since = new Date(Date.now() - DAY_MS).toISOString();
  const sid = SESSION_ID.test(sessionId || '') ? sessionId : null;
  const { meta } = await env.DB.prepare(`INSERT INTO copilot (ts, user_id, session_id, lang, question, history_turns)
    SELECT ?, ?, (CASE WHEN EXISTS (SELECT 1 FROM sessions WHERE id = ? AND user_id = ?) THEN ? END), ?, ?, ?
    WHERE ? = 'owner' OR (SELECT count(*) FROM copilot WHERE user_id = ? AND ts >= ?) < ?`)
    .bind(new Date().toISOString(), who.id, sid, who.id, sid, body.lang,
      privateMode ? '(not recorded: the tester opted out)' : body.message.slice(0, 8000), body.history.length,
      who.id, who.id, since, DAILY_QUESTIONS)
    .run();
  return meta?.changes ? { id: meta.last_row_id } : { limited: true };
}

/** Fill in the reserved row once the answer has finished streaming. */
export function questionLogger(env, id, privateMode) {
  if (!env.DB || !id) return null;
  return async ({ answer, tools, sources, error, totals, ms }) => {
    await env.DB.prepare(`UPDATE copilot SET answer = ?, error = ?, tools = ?, sources = ?, model = ?, input_tokens = ?,
        output_tokens = ?, cache_read = ?, cache_write = ?, rounds = ?, ms = ? WHERE id = ?`)
      .bind(privateMode ? null : (answer ? answer.slice(0, 20000) : null), error ? String(error).slice(0, 500) : null,
        privateMode ? '[]' : JSON.stringify((tools || []).slice(0, 40)).slice(0, 8000),
        privateMode ? '[]' : JSON.stringify((sources || []).slice(0, 30)).slice(0, 4000),
        totals.model || null, totals.input_tokens || 0, totals.output_tokens || 0, totals.cache_read || 0, totals.cache_write || 0,
        totals.rounds || 0, ms, id)
      .run();
  };
}

/** Daily cron: drop analytics older than RETENTION_DAYS (the testers' notice promises this). */
export async function purgeOld(env, now = Date.now()) {
  if (!env.DB) return;
  const cutoff = new Date(now - RETENTION_DAYS * DAY_MS).toISOString();
  await env.DB.batch([
    env.DB.prepare('DELETE FROM batches WHERE ts < ?').bind(cutoff),
    env.DB.prepare('DELETE FROM copilot WHERE ts < ?').bind(cutoff),
    env.DB.prepare('DELETE FROM sessions WHERE last_at < ?').bind(cutoff),
    env.DB.prepare('DELETE FROM page_loads WHERE day < ?').bind(cutoff.slice(0, 10)),
    env.DB.prepare('DELETE FROM guest_quota WHERE day < ?').bind(kyivDay(now)), // guest hashes live one day
    env.DB.prepare('DELETE FROM quota WHERE day < ?').bind(new Date(now - 7 * DAY_MS).toISOString().slice(0, 10)),
  ]);
}
