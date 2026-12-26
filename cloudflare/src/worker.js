// OpenUA online copy: a private, read-only copy of the portal on Cloudflare Workers that follows the
// engine (it pushes changed pages every few minutes: live.js).
//   /ingest/live              -> the engine's push (live.js); its own key, before the visitor gate
// Every other request passes the access gate first (assets.run_worker_first), then:
//   GET  /api/<portal reads>  -> the pushed row in D1 (ETag, 304), else the file export.py deployed
//   POST /api/copilot/chat    -> the copilot (copilot.js), streamed as server-sent events
//   GET  /api/docs            -> the static API reference export.py wrote (no outside files)
//   SQL, search, refresh, MCP -> a plain "only in the full install" answer (no lake here)
//   POST /t/e                 -> beta analytics from /t.js (analytics.js)
//   /admin, /admin/api/*      -> the owner's analytics dashboard (admin.js); 404 for everyone else
//   anything else             -> the portal files, with /t.js injected into the page (never for guests)
// With PUBLIC_DEMO=1 (public.js) a visitor without a cookie is a guest instead of locked out.

import { adminApi } from './admin.js';
import { ingest, optedOut, purgeOld, questionLogger, readBody, reserveQuestion } from './analytics.js';
import { chat, chatHeaders, validateChat } from './copilot.js';
import { loads, pageOf } from './counts.js';
import { GUEST_MAX_MESSAGE, guestCopilotOpen, guestKey, guestLimits, guestLogger, guestRefusal, prepareGuestChat, reserveGuestQuestion } from './guest.js';
import { identify, lockedPage, readCookie, unlock } from './gate.js';
import { ingestLive, liveJson, matches, readLive } from './live.js';
import { GUEST, INLINE_STYLES, cacheControl, isPublic, publicOrigin, renderPage, robotsTag, robotsTxt, sitemapXml } from './public.js';

export const ID = /^[a-z0-9][a-z0-9-]{0,120}$/;
const MAX_CHAT_BODY = 256_000; // the chat itself is capped at 60k characters; this bounds the raw body
// Public guests' JSON reads: one shared copy per data centre for a minute (pages change every ~10).
const PUBLIC_JSON_SECONDS = 60;

// The visitor's own-key copilot (web/js/ownkey/) talks to these four services straight from the browser.
const OWN_KEY_SERVICES = 'https://api.anthropic.com https://api.openai.com https://generativelanguage.googleapis.com https://openrouter.ai';

const contentPolicy = (connect) => [
  "default-src 'self'",
  "script-src 'self'",
  "style-src 'self' 'unsafe-inline'",
  "font-src 'self'",
  "img-src 'self' data:",
  `connect-src ${connect}`,
  "frame-ancestors 'self'",
  "base-uri 'none'",
  "form-action 'self'",
].join('; ');

const SECURITY_HEADERS = {
  'Cache-Control': 'private, no-cache',
  'Vary': 'Cookie',
  'X-Content-Type-Options': 'nosniff',
  'X-Frame-Options': 'SAMEORIGIN', // the dashboard's heatmap frames the portal; nobody else may
  'Referrer-Policy': 'no-referrer',
  'Content-Security-Policy': contentPolicy(`'self' ${OWN_KEY_SERVICES}`),
};

const FULL_ONLY = {
  detail: 'Це працює лише в повній версії OpenUA; онлайн-копія показує сторінки й останні дані. '
    + 'This works only in the full OpenUA install; the online copy shows the pages and the latest data.',
};

const ROW_PREFIX = { hubs: 'hub', views: 'view', sources: 'source' };

/**
 * Map a portal read to its live row {key, column} and its exported file, or null when the path is not
 * one of them. The full source list (~2 MB, over a D1 row) exists only as the file.
 */
export function apiRead(pathname, params = new URLSearchParams()) {
  const parts = pathname.split('/').filter(Boolean).map(safeDecode);
  if (parts.includes(null)) return null;
  if (parts[0] !== 'api') return null;
  const [, kind, id, extra] = parts;
  if (parts.length === 2 && kind === 'sources') {
    return params.get('fields') === 'brief'
      ? { key: 'sources', column: 'body', file: '/api/sources.brief.json' }
      : { key: null, column: 'body', file: '/api/sources.json' };
  }
  if (parts.length === 2 && ['stats', 'hubs', 'checks'].includes(kind)) return { key: kind, column: 'body', file: `/api/${kind}.json` };
  if (!id || !ID.test(id)) return null;
  if (parts.length === 3 && ROW_PREFIX[kind]) return { key: `${ROW_PREFIX[kind]}:${id}`, column: 'body', file: `/api/${kind}/${id}.json` };
  if (parts.length === 4 && kind === 'sources' && extra === 'preview') return { key: `source:${id}`, column: 'preview', file: `/api/sources/${id}/preview.json` };
  return null;
}

/** The exported file behind a portal read (kept for callers that only need the static copy). */
export function apiFile(pathname, params) {
  return apiRead(pathname, params)?.file ?? null;
}

function safeDecode(text) {
  try {
    return decodeURIComponent(text);
  } catch (_) {
    return null; // malformed %-escape
  }
}

/**
 * The first path segment as the asset store will see it: it decodes each segment and collapses
 * slashes before lookup, so resolve the path the same way, dot segments included.
 * Returns null for a malformed escape.
 */
export function firstSegment(pathname) {
  const parts = [];
  for (const raw of pathname.split('/')) {
    const segment = safeDecode(raw);
    if (segment === null) return null;
    for (const piece of segment.split(/[\\/]/)) {
      if (!piece || piece === '.') continue;
      if (piece === '..') parts.pop();
      else parts.push(piece);
    }
  }
  return (parts[0] || '').toLowerCase();
}

/** True for any path that would resolve into /_c/ (copilot data); a malformed escape counts too. */
export function isInternal(pathname) {
  const first = firstSegment(pathname);
  return first === null || first === '_c';
}

function json(data, status = 200) {
  return new Response(JSON.stringify(data), { status, headers: { 'Content-Type': 'application/json; charset=utf-8' } });
}

export function asset(env, base, path, headers = {}) {
  return env.ASSETS.fetch(new Request(new URL(path, base), { method: 'GET', headers }));
}

/** The API reference export.py rendered from the OpenAPI file (only the routes this copy serves). */
async function apiDocs(env, base) {
  const response = await asset(env, base, '/api/docs.html');
  if (!response.ok) return json({ detail: 'not found' }, 404);
  return new Response(response.body, { headers: { 'Content-Type': 'text/html; charset=utf-8' } });
}

/** Stats: the pushed row (plus when the engine last reported), else the exported file. */
async function stats(request, env, base, who) {
  const copilot = { enabled: true, key_present: Boolean(env.ANTHROPIC_API_KEY), model: env.OPENUA_MODEL, allowed: true };
  if (who.kind === 'guest') {
    copilot.guest_daily = guestLimits(env).guest;
    copilot.allowed = guestCopilotOpen(env);
  }
  // REPO_URL: the About page's "code" link, also when the engine names none.
  const code = env.REPO_URL ? { repo_url: env.REPO_URL } : {};
  const row = await readLive(env, 'stats');
  if (!row) {
    const response = await asset(env, base, '/api/stats.json');
    if (!response.ok) return json({ detail: 'not found' }, 404);
    return json({ ...(await response.json()), ...code, copilot });
  }
  const etag = `"${row.hash}.${Date.parse(row.updated_at) || 0}.${copilot.key_present ? 1 : 0}${who.kind === 'guest' ? `g${copilot.allowed ? copilot.guest_daily : 0}` : ''}"`;
  if (matches(request.headers.get('If-None-Match'), etag)) return new Response(null, { status: 304, headers: { ETag: etag } });
  const data = { ...JSON.parse(row.text), ...code, live: { reported_at: row.updated_at }, copilot };
  return new Response(JSON.stringify(data), { headers: { 'Content-Type': 'application/json; charset=utf-8', ETag: etag } });
}

/** A portal read: the live row first, then the static file (its ETag passed through). */
async function read(request, env, url, target) {
  if (target.key) {
    const live = await liveJson(request, env, target.key, target.column);
    if (live) return live;
  }
  const held = request.headers.get('If-None-Match');
  const response = await asset(env, url.origin, target.file, held ? { 'If-None-Match': held } : {});
  const etag = response.headers.get('ETag');
  if (response.status === 304) return new Response(null, { status: 304, headers: etag ? { ETag: etag } : {} });
  if (!response.ok) return json({ detail: 'not found' }, 404);
  const headers = { 'Content-Type': 'application/json; charset=utf-8', ...(etag ? { ETag: etag } : {}) };
  return new Response(response.body, { headers });
}

/** A public guest's question: guest limits (guest.js) checked before the model runs. */
/** True unless the browser says this POST comes from another site (which must not spend questions). */
export function sameSite(request, url) {
  const origin = request.headers.get('Origin');
  if (origin && origin !== url.origin) return false;
  const site = request.headers.get('Sec-Fetch-Site');
  return !site || site === 'same-origin';
}

async function guestChat(request, env, ctx, url) {
  if (!sameSite(request, url)) return json({ detail: 'cross-site request refused' }, 403);
  if (!env.DB) return guestRefusal('down', 503, env); // the limits live in D1: no database, no guest questions
  if (Number(request.headers.get('Content-Length') || 0) > MAX_CHAT_BODY) return json({ detail: 'request too large' }, 413);
  const key = await guestKey(env, request);
  if (env.COPILOT_LIMITER) {
    const { success } = await env.COPILOT_LIMITER.limit({ key: `g:${key}` });
    if (!success) return guestRefusal('busy', 429, env);
  }
  let body;
  try {
    const raw = JSON.parse(await readBody(request, MAX_CHAT_BODY));
    // Before validateChat, whose own (higher) cap would answer with a plain error instead.
    if (String(raw?.message ?? '').trim().length > GUEST_MAX_MESSAGE) return guestRefusal('long', 400, env);
    body = prepareGuestChat(validateChat(raw));
  } catch (error) {
    if (error.code === 'long') return guestRefusal('long', 400, env);
    return error.status === 413 ? json({ detail: 'request too large' }, 413) : json({ detail: error.message }, 400);
  }
  let slot;
  try {
    slot = await reserveGuestQuestion(env, key, body);
  } catch (error) {
    console.error('guest reservation failed:', error?.message || String(error));
    return guestRefusal('down', 503, env);
  }
  if (slot.limited) return guestRefusal(slot.limited, 429, env);
  return new Response(chat(env, ctx, url.origin, body, guestLogger(env, slot.id), { guest: true }), { headers: chatHeaders() });
}

/**
 * A guest read through the edge cache (Cache API): the first guest's answer is kept for
 * PUBLIC_JSON_SECONDS, so many strangers on one page cost one D1 read. Only full 200 answers are kept,
 * under a key without cookies or validators; a browser's If-None-Match is answered here.
 */
async function sharedRead(request, ctx, url, produce) {
  const cache = globalThis.caches?.default;
  if (!cache || request.method !== 'GET') return produce(request);
  // The key keeps only what changes the answer (the path, and /api/sources' fields=brief), so made-up
  // query strings share one copy instead of costing a D1 read each.
  const fields = url.pathname === '/api/sources' && url.searchParams.get('fields') === 'brief' ? '?fields=brief' : '';
  const clean = `${url.origin}${url.pathname}${fields}`;
  const key = new Request(clean, { method: 'GET' });
  let hit = await cache.match(key);
  if (!hit) {
    const fresh = await produce(new Request(clean, { method: 'GET' }));
    if (fresh.status !== 200) return fresh;
    hit = new Response(fresh.body, fresh);
    hit.headers.set('Cache-Control', `public, max-age=${PUBLIC_JSON_SECONDS}`);
    ctx.waitUntil(cache.put(key, hit.clone()).catch((error) => console.error('edge cache put failed:', error?.message || String(error))));
  }
  const etag = hit.headers.get('ETag');
  const browserCache = { 'X-OU-Cache': `public, max-age=${PUBLIC_JSON_SECONDS}` };
  if (etag && matches(request.headers.get('If-None-Match'), etag)) return new Response(null, { status: 304, headers: { ETag: etag, ...browserCache } });
  const out = new Response(hit.body, hit);
  out.headers.set('X-OU-Cache', browserCache['X-OU-Cache']);
  return out;
}

async function api(request, env, ctx, url, who) {
  const { pathname } = url;
  if (request.method === 'POST' && pathname === '/api/copilot/chat' && who.kind === 'guest') {
    if (!env.ANTHROPIC_API_KEY) return guestRefusal('down', 503, env);
    return guestChat(request, env, ctx, url);
  }
  if (request.method === 'POST' && pathname === '/api/copilot/chat') {
    if (!sameSite(request, url)) return json({ detail: 'cross-site request refused' }, 403);
    if (!env.ANTHROPIC_API_KEY) return json({ detail: 'copilot needs ANTHROPIC_API_KEY' }, 503);
    if (Number(request.headers.get('Content-Length') || 0) > MAX_CHAT_BODY) return json({ detail: 'request too large' }, 413);
    if (env.COPILOT_LIMITER) {
      const { success } = await env.COPILOT_LIMITER.limit({ key: who.id });
      if (!success) return json({ detail: 'too many questions in a row' }, 429);
    }
    let body;
    try {
      body = validateChat(JSON.parse(await readBody(request, MAX_CHAT_BODY)));
    } catch (error) {
      return error.status === 413 ? json({ detail: 'request too large' }, 413) : json({ detail: error.message }, 400);
    }
    // Reserve the question (and enforce the tester's daily cap) before any tokens are spent.
    const privateMode = optedOut(request);
    let slot;
    try {
      slot = await reserveQuestion(env, who, readCookie(request, 'ou_sid'), body, privateMode);
    } catch (error) {
      console.error('copilot reservation failed:', error);
      return json({ detail: 'copilot is unavailable right now' }, 503);
    }
    if (slot.limited) return json({ detail: 'daily question limit reached' }, 429);
    return new Response(chat(env, ctx, url.origin, body, questionLogger(env, slot.id, privateMode)), { headers: chatHeaders() });
  }
  if (request.method !== 'GET' && request.method !== 'HEAD') return json(FULL_ONLY, 501);
  if (pathname === '/api/health') return json({ ok: true, online_copy: true });
  if (pathname === '/api/docs') return apiDocs(env, url.origin);
  const guest = who.kind === 'guest';
  if (pathname === '/api/stats') {
    return guest ? sharedRead(request, ctx, url, (r) => stats(r, env, url.origin, who)) : stats(request, env, url.origin, who);
  }
  const target = apiRead(pathname, url.searchParams);
  if (!target) return json(FULL_ONLY, 501);
  const response = guest ? await sharedRead(request, ctx, url, (r) => read(r, env, url, target)) : await read(request, env, url, target);
  if (guest && (response.ok || response.status === 304)) loads.add(env, ctx, request, pageOf(pathname));
  return response;
}

/** The portal page for this visitor (role, analytics script, public tags: public.js renderPage). */
async function portalPage(response, who, env, url) {
  if (!response.ok || !response.headers.get('Content-Type')?.startsWith('text/html')) return response;
  // The page differs per visitor (role + script), so no validator: a 304 would reuse another version.
  const headers = new Headers(response.headers);
  headers.delete('ETag');
  headers.delete('Last-Modified');
  headers.delete('Content-Length');
  const [html, sheets] = await Promise.all([response.text(), stylesheets(env, url)]);
  return new Response(renderPage(html, who, env, url, sheets), { status: response.status, headers });
}

/** The stylesheets to inline into the page, read from the asset store; one that fails stays a link. */
async function stylesheets(env, url) {
  const texts = await Promise.all(INLINE_STYLES.map(async (name) => {
    try {
      const response = await asset(env, url.origin, `/${name}`);
      return response.ok ? response.text() : null;
    } catch (_) {
      return null;
    }
  }));
  return Object.fromEntries(INLINE_STYLES.map((name, i) => [name, texts[i]]).filter(([, text]) => typeof text === 'string'));
}

async function route(request, env, ctx, url, who) {
  const { pathname } = url;
  if (isInternal(pathname)) return new Response('Not found', { status: 404 }); // copilot data stays internal
  if (firstSegment(pathname) === 'admin') {
    if (who.kind !== 'owner') return new Response('Not found', { status: 404 });
    if (pathname.startsWith('/admin/api/')) return adminApi(request, env, url);
    if (pathname === '/admin') return Response.redirect(`${url.origin}/admin/`, 302);
    return env.ASSETS.fetch(request);
  }
  if (who.kind === 'guest' && (pathname === '/t/e' || pathname === '/t.js')) return new Response('Not found', { status: 404 }); // guests are never tracked
  if (pathname === '/t/e') return request.method === 'POST' ? ingest(request, env, who) : new Response('Method not allowed', { status: 405 });
  if (pathname === '/sitemap.xml' && isPublic(env)) return new Response(sitemapXml(publicOrigin(env, url.origin)), { headers: { 'Content-Type': 'application/xml; charset=utf-8' } });
  if (pathname.startsWith('/api/')) return api(request, env, ctx, url, who);
  if (pathname === '/mcp' || pathname.startsWith('/mcp/')) return json(FULL_ONLY, 501);
  if (request.method !== 'GET' && request.method !== 'HEAD') return new Response('Method not allowed', { status: 405 });
  if (pathname === '/' || pathname === '/index.html') {
    // Guests move to the public address; the owner and testers stay where their cookie lives.
    const home = publicOrigin(env, url.origin);
    if (who.kind === 'guest' && home !== url.origin) return Response.redirect(`${home}/${url.search}`, 302);
    // Drop If-None-Match / If-Modified-Since so the store returns the full page to rewrite.
    const fresh = await env.ASSETS.fetch(new Request(request.url, { method: request.method }));
    if (who.kind === 'guest' && fresh.ok) loads.add(env, ctx, request, '/');
    return portalPage(fresh, who, env, url);
  }
  return env.ASSETS.fetch(request);
}

function secure(response, env, pathname) {
  const out = new Response(response.body, response);
  for (const [name, value] of Object.entries(SECURITY_HEADERS)) {
    if (name === 'Cache-Control' && out.headers.get('Content-Type')?.startsWith('text/event-stream')) continue;
    out.headers.set(name, value);
  }
  // The owner's dashboard has no copilot: it talks to this site only.
  if (firstSegment(pathname) === 'admin') out.headers.set('Content-Security-Policy', contentPolicy("'self'"));
  const robots = robotsTag(env, pathname);
  if (robots) out.headers.set('X-Robots-Tag', robots);
  else out.headers.delete('X-Robots-Tag');
  // X-OU-Cache: a browser lifetime set by a handler (guest JSON); long-lived files by path (public.js).
  const cache = response.ok || response.status === 304 ? (response.headers.get('X-OU-Cache') || cacheControl(pathname)) : null;
  out.headers.delete('X-OU-Cache');
  if (cache) out.headers.set('Cache-Control', cache);
  return out;
}

async function open(request, env, url) {
  // Guessing links is pointless (256-bit tokens) but each try costs a D1 read: throttle per address.
  if (env.OPEN_LIMITER) {
    const { success } = await env.OPEN_LIMITER.limit({ key: request.headers.get('CF-Connecting-IP') || 'unknown' });
    if (!success) return lockedPage(429);
  }
  return unlock(safeDecode(url.pathname.slice('/open/'.length)), env, request);
}

export default {
  async fetch(request, env, ctx) {
    const url = new URL(request.url);
    if (url.pathname === '/robots.txt') return new Response(robotsTxt(env, publicOrigin(env, url.origin)), { headers: { 'Content-Type': 'text/plain; charset=utf-8' } });
    if (url.pathname === '/ingest/live') {
      try {
        return await ingestLive(request, env);
      } catch (error) {
        console.error('live push failed:', error?.message || String(error));
        return json({ detail: 'push failed' }, 503);
      }
    }
    if (url.pathname.startsWith('/open/')) {
      try {
        return await open(request, env, url);
      } catch (error) {
        console.error('open failed', error);
        return lockedPage(503);
      }
    }
    // Owner and tester cookies win; in public mode anybody else is a guest.
    const who = (await identify(request, env)) || (isPublic(env) ? GUEST : null);
    if (!who) return lockedPage(401);
    try {
      return secure(await route(request, env, ctx, url, who), env, url.pathname);
    } catch (error) {
      console.error('request failed', url.pathname, error);
      return secure(json({ detail: 'internal error' }, 500), env, url.pathname);
    }
  },

  // Daily: delete analytics older than the retention period promised in the testers' notice.
  async scheduled(_event, env, ctx) {
    ctx.waitUntil(purgeOld(env));
  },
};
