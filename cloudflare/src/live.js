// The live layer: the engine pushes fresh pages here (`openua push`), the portal and the
// copilot read them before the static files that export.py deployed.
//   POST /ingest/live  {at, rows: [{key, hash, body, preview?, copilot?, records?}]}  Bearer OPENUA_PUSH_KEY
//   GET  /ingest/live  {key: hash} for every stored row, so a restarted pusher sends only what changed
// One D1 row per page or source (table `live`, schema.sql): one changed source costs one row written.
// Reads never break a page: no row, no database or a D1 error all fall back to the static file.

import { readBody } from './analytics.js';
import { safeEqual } from './gate.js';

export const MAX_PUSH_BODY = 900_000;
export const MAX_ROWS = 50;
const MAX_ROW_BYTES = 1_500_000; // D1 caps a row at 2 MB
const ID = '[a-z0-9][a-z0-9-]{0,120}';
export const LIVE_KEY = new RegExp(`^(?:stats|hubs|sources|checks|(?:hub|view|source):${ID}|c:(?:views_index|sources|digest|meta))$`);
const HASH = /^[A-Za-z0-9._-]{1,64}$/;
const EXTRA = ['preview', 'copilot', 'records'];
const COLUMNS = ['body', ...EXTRA];
const encoder = new TextEncoder();

// Row key -> the static file export.py wrote for each column. Mirrors FILES in export.py.
const STATIC = {
  stats: { body: '/api/stats.json', copilot: '/_c/stats.txt' },
  hubs: { body: '/api/hubs.json' },
  sources: { body: '/api/sources.brief.json' },
  checks: { body: '/api/checks.json' },
  hub: { body: '/api/hubs/{id}.json' },
  view: { body: '/api/views/{id}.json', copilot: '/_c/view/{id}.txt' },
  source: { body: '/api/sources/{id}.json', preview: '/api/sources/{id}/preview.json', copilot: '/_c/source/{id}.txt', records: '/_c/records/{id}.json' },
  'c:views_index': { body: '/_c/views_index.txt' },
  'c:sources': { body: '/_c/sources.ndjson' },
  'c:digest': { body: '/_c/digest.txt' },
  'c:meta': { body: '/_c/meta.json' },
};

/** The static file behind a live row's column, or null. */
export function staticPath(key, column = 'body') {
  if (!LIVE_KEY.test(key)) return null;
  const [prefix, id = ''] = key.startsWith('c:') ? [key] : key.split(':');
  return STATIC[prefix]?.[column]?.replace('{id}', id) ?? null;
}

function json(data, status = 200, headers = {}) {
  return new Response(JSON.stringify(data), { status, headers: { 'Content-Type': 'application/json; charset=utf-8', 'Cache-Control': 'no-store', ...headers } });
}

// ------------------------------------------------------------------ reads
let outage = false; // log a D1 failure once per outage, not once per request

/** {text, hash, updated_at} of one column of a live row, or null (then the static file answers). */
export async function readLive(env, key, column = 'body') {
  if (!env.DB || !COLUMNS.includes(column)) return null;
  try {
    const row = await env.DB.prepare(`SELECT ${column} AS text, hash, updated_at FROM live WHERE key = ?`).bind(key).first();
    outage = false;
    return row && typeof row.text === 'string' ? row : null;
  } catch (error) {
    if (!outage) console.error('live rows unavailable, serving the static copy:', error?.message || String(error));
    outage = true;
    return null;
  }
}

/** The text of a live row's column, else its static file, else null. */
export async function liveText(env, origin, key, column = 'body') {
  const row = await readLive(env, key, column);
  if (row) return row.text;
  const path = staticPath(key, column);
  if (!path) return null;
  const response = await env.ASSETS.fetch(new Request(new URL(path, origin), { method: 'GET' }));
  return response.ok ? response.text() : null;
}

export function etagFor(row, column = 'body') {
  return `"${row.hash}${column === 'body' ? '' : `-${column}`}"`;
}

/** True when an If-None-Match header names this ETag (or *). */
export function matches(header, etag) {
  if (!header) return false;
  return header.split(',').map((t) => t.trim().replace(/^W\//, '')).some((t) => t === etag || t === '*');
}

/** A JSON read answered from its live row (304 when the browser holds it), or null. */
export async function liveJson(request, env, key, column = 'body') {
  const row = await readLive(env, key, column);
  if (!row) return null;
  const etag = etagFor(row, column);
  if (matches(request.headers.get('If-None-Match'), etag)) return new Response(null, { status: 304, headers: { ETag: etag } });
  return new Response(request.method === 'HEAD' ? null : row.text, { headers: { 'Content-Type': 'application/json; charset=utf-8', ETag: etag } });
}

// ------------------------------------------------------------------ the push endpoint
/** Check one push; returns {at, rows} with only the known fields, or throws a plain message. */
export function validatePush(push) {
  if (!push || typeof push !== 'object' || Array.isArray(push)) throw new Error('expected a JSON object');
  if (typeof push.at !== 'string' || !push.at || push.at.length > 40) throw new Error('at must be a timestamp');
  if (!Array.isArray(push.rows) || push.rows.length > MAX_ROWS) throw new Error(`rows must be a list of at most ${MAX_ROWS}`);
  const seen = new Set();
  const rows = push.rows.map((row, i) => {
    if (!row || typeof row !== 'object') throw new Error(`row ${i} must be an object`);
    if (typeof row.key !== 'string' || !LIVE_KEY.test(row.key)) throw new Error(`row ${i}: unknown key`);
    if (seen.has(row.key)) throw new Error(`row ${i}: the same key twice`);
    seen.add(row.key);
    if (typeof row.hash !== 'string' || !HASH.test(row.hash)) throw new Error(`row ${i}: bad hash`);
    if (typeof row.body !== 'string') throw new Error(`row ${i}: body must be a string`);
    const clean = { key: row.key, hash: row.hash, body: row.body };
    for (const column of EXTRA) {
      if (row[column] != null && typeof row[column] !== 'string') throw new Error(`row ${i}: ${column} must be a string`);
      clean[column] = row[column] ?? null;
    }
    const bytes = COLUMNS.reduce((n, c) => n + (clean[c] ? encoder.encode(clean[c]).length : 0), 0);
    if (bytes > MAX_ROW_BYTES) throw new Error(`row ${i}: too large`);
    return clean;
  });
  return { at: push.at, rows };
}

// Unchanged rows cost no write. The stats row is always rewritten: its time says the engine is alive.
const UPSERT = `INSERT INTO live (key, body, preview, copilot, records, hash, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?)
  ON CONFLICT(key) DO UPDATE SET body = excluded.body, preview = excluded.preview, copilot = excluded.copilot,
    records = excluded.records, hash = excluded.hash, updated_at = excluded.updated_at
  WHERE live.hash IS NOT excluded.hash OR live.key = 'stats'`;

async function store(env, push) {
  const now = new Date().toISOString();
  const db = env.DB;
  const statements = push.rows.map((r) => db.prepare(UPSERT).bind(r.key, r.body, r.preview, r.copilot, r.records, r.hash, now));
  // A push with nothing new is still a heartbeat.
  if (!push.rows.some((r) => r.key === 'stats')) statements.push(db.prepare("UPDATE live SET updated_at = ? WHERE key = 'stats'").bind(now));
  const results = statements.length ? await db.batch(statements) : [];
  const written = results.slice(0, push.rows.length).reduce((n, r) => n + (r?.meta?.changes || 0), 0);
  return { ok: true, rows: push.rows.length, written, at: now };
}

async function hashes(env) {
  const { results } = await env.DB.prepare('SELECT key, hash FROM live').all();
  return Object.fromEntries((results || []).map((r) => [r.key, r.hash]));
}

async function authorized(request, env) {
  const header = request.headers.get('Authorization') || '';
  const token = header.startsWith('Bearer ') ? header.slice('Bearer '.length) : '';
  return Boolean(token) && safeEqual(token, env.OPENUA_PUSH_KEY);
}

/** /ingest/live: runs before the visitor gate; the push key is its only way in. */
export async function ingestLive(request, env) {
  if (!env.OPENUA_PUSH_KEY) return new Response('Not found', { status: 404 });
  if (env.PUSH_LIMITER) {
    const { success } = await env.PUSH_LIMITER.limit({ key: request.headers.get('CF-Connecting-IP') || 'unknown' });
    if (!success) return json({ detail: 'too many pushes' }, 429);
  }
  if (!(await authorized(request, env))) return json({ detail: 'unauthorized' }, 401, { 'WWW-Authenticate': 'Bearer' });
  if (!env.DB) return json({ detail: 'no database bound' }, 503);
  if (request.method === 'GET') return json(await hashes(env));
  if (request.method !== 'POST') return json({ detail: 'method not allowed' }, 405);
  let push;
  try {
    push = validatePush(JSON.parse(await readBody(request, MAX_PUSH_BODY)));
  } catch (error) {
    return error.status === 413 ? json({ detail: 'push too large' }, 413) : json({ detail: error.message }, 400);
  }
  const result = await store(env, push);
  console.log(`live push: ${result.rows} rows, ${result.written} written`); // counts only: never keys or bodies
  return json(result);
}
