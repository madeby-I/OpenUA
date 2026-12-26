#!/usr/bin/env node
// The automatic undo of publish.sh: which version is live, and does the public site work after a deploy?
//
//   node site-check.mjs url wrangler.jsonc     the address guests use: vars.PUBLIC_URL, else $OPENUA_CF_URL
//   node site-check.mjs live < status.json     the one version at 100 % in `wrangler deployments status --json`
//   node site-check.mjs look URL OUT.json      one look at the site before the deploy, kept for the comparison
//   node site-check.mjs watch URL BEFORE.json  after the deploy: exit 0 when it works (or is broken exactly as
//                                              before), 1 when something new is broken
//
// A look: both start pages (uk, en) with the security headers, every script, module, style sheet and font they
// name (and the modules those import), the JSON of /api/health, /api/stats, /api/checks, /api/hubs and the first
// hub, and that /ingest/live still asks for the engine's push key. An answer that fails (no answer, 5xx) is asked
// once more after a pause before it counts. Only the version id is ever printed from wrangler's answer: it also
// carries the author's e-mail.
import { readFileSync, realpathSync, writeFileSync } from 'node:fs';
import { pathToFileURL } from 'node:url';

export const HEADERS = ['content-security-policy', 'x-content-type-options', 'x-frame-options', 'referrer-policy'];
const PAGES = ['/', '/?lang=en'];
const TYPES = {
  script: /javascript/,
  style: /^text\/css/,
  font: /^(font\/|application\/(font-|x-font-|vnd\.ms-fontobject))/,
};
const BROKEN = 3; // the exit code of a "watch" that found something new broken; any other failure is the checker's own
const DATA_SHARE = 0.9; // sources with data after the deploy, at least this share of before
const ANSWER_MS = 15000;
const RETRY_AFTER_S = 2; // a failed answer is asked once more after this pause: one lost request is no reason to go back
const PUSH_ASKS_FOR_KEY = [401, 429]; // /ingest/live without a key: refused, or the per-address limit
const VERSION_ID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;

/** JSON with comments and trailing commas (wrangler.jsonc) to JSON; "//" inside strings stays. */
export function stripJsonc(text) {
  let out = '';
  for (let i = 0; i < text.length; i += 1) {
    const c = text[i];
    if (c === '"') {
      const end = endOfString(text, i);
      out += text.slice(i, end);
      i = end - 1;
    } else if (c === '/' && text[i + 1] === '/') {
      while (i < text.length && text[i] !== '\n') i += 1;
      out += '\n';
    } else if (c === '/' && text[i + 1] === '*') {
      i = text.indexOf('*/', i + 2);
      if (i < 0) break;
      i += 1;
    } else {
      out += c;
    }
  }
  return out.replace(/,(\s*[}\]])/g, '$1');
}

function endOfString(text, start) {
  for (let i = start + 1; i < text.length; i += 1) {
    if (text[i] === '\\') i += 1;
    else if (text[i] === '"') return i + 1;
  }
  return text.length;
}

/** The address guests use. A Worker that sends guests on to PUBLIC_URL must be checked there. */
export function publicUrl(config, fallback) {
  const chosen = config?.vars?.PUBLIC_URL || fallback || '';
  let url;
  try {
    url = new URL(chosen);
  } catch {
    throw new Error('no public address: set vars.PUBLIC_URL in wrangler.jsonc or OPENUA_CF_URL');
  }
  if (!/^https?:$/.test(url.protocol)) throw new Error(`not a web address: ${url.protocol}`);
  return url.origin;
}

/** The id of the single version that gets all the traffic, from `wrangler deployments status --json`. */
export function liveVersion(status) {
  const versions = Array.isArray(status?.versions) ? status.versions : [];
  const full = versions.filter((v) => Number(v?.percentage) === 100);
  if (full.length !== 1 || versions.length !== 1) {
    throw new Error(`not one version at 100 % (${versions.map((v) => `${Number(v?.percentage) || 0} %`).join(', ') || 'none'})`);
  }
  const id = String(full[0].version_id ?? '');
  if (!VERSION_ID.test(id)) throw new Error('the live version has no valid id');
  return id;
}

function attributes(tag) {
  const found = {};
  for (const m of tag.matchAll(/([\w-]+)\s*=\s*(?:"([^"]*)"|'([^']*)'|([^\s"'>]+))/g)) {
    found[m[1].toLowerCase()] = m[2] ?? m[3] ?? m[4];
  }
  return found;
}

/** Scripts, modules, style sheets and fonts a page names, on its own address only. */
/** An address relative to a page, or null when it cannot be read (one odd address is not the checker's end). */
function resolve(href, base) {
  try {
    return new URL(href, base).href;
  } catch {
    return null;
  }
}

export function assetsOf(html, pageUrl) {
  const found = [];
  for (const [tag, name] of html.matchAll(/<(script|link)\b[^>]*>/gi)) {
    const a = attributes(tag);
    const rel = (a.rel || '').toLowerCase().split(/\s+/);
    let kind = null;
    if (name.toLowerCase() === 'script' && a.src) kind = 'script';
    else if (rel.includes('modulepreload')) kind = 'script';
    else if (rel.includes('stylesheet')) kind = 'style';
    else if (rel.includes('preload') && ['script', 'style', 'font'].includes(a.as)) kind = a.as;
    const href = name.toLowerCase() === 'script' ? a.src : a.href;
    const url = kind && href ? resolve(href, pageUrl) : null;
    if (url) found.push({ url, kind });
  }
  return sameOrigin(found, pageUrl);
}

/** Modules a script imports by a fixed path: `import ... from './x.js'`, `import './x.js'`, `import('./x.js')`. */
export function modulesOf(js, scriptUrl) {
  const found = [];
  const pattern = /\b(?:import|export)\s*(?:[\w$*{}\s,]+?\s*from\s*)?\(?\s*["']((?:\.{1,2}\/|\/)[^"']+\.m?js)["']/g;
  for (const m of js.matchAll(pattern)) found.push({ url: new URL(m[1], scriptUrl).href, kind: 'script' });
  return sameOrigin(found, scriptUrl);
}

/** Fonts a style sheet names in url(...). */
export function fontsOf(css, cssUrl) {
  const found = [];
  for (const m of css.matchAll(/url\(\s*["']?([^"')]+\.(?:woff2?|ttf|otf))["']?\s*\)/gi)) {
    const url = resolve(m[1], cssUrl);
    if (url) found.push({ url, kind: 'font' });
  }
  return sameOrigin(found, cssUrl);
}

function sameOrigin(list, base) {
  const origin = new URL(base).origin;
  return list.filter((item) => new URL(item.url).origin === origin);
}

const print = (line) => process.stdout.write(`${line}\n`);
const sleep = (seconds) => new Promise((done) => setTimeout(done, seconds * 1000));

async function getOnce(url, fetcher) {
  try {
    const response = await fetcher(url, { redirect: 'follow', signal: AbortSignal.timeout(ANSWER_MS), headers: { 'Cache-Control': 'no-cache' } });
    return { status: response.status, type: response.headers.get('content-type') || '', headers: response.headers, body: await response.text() };
  } catch (error) {
    return { status: 0, type: '', headers: new Headers(), body: '', error: error?.name || 'error' };
  }
}

async function get(url, fetcher, retryAfter) {
  const first = await getOnce(url, fetcher);
  if (first.status !== 0 && first.status < 500) return first;
  await sleep(retryAfter);
  return getOnce(url, fetcher);
}

function parse(body) {
  try {
    return JSON.parse(body);
  } catch {
    return undefined;
  }
}

const JSON_CHECKS = {
  '/api/health': (d) => d?.ok === true || 'does not say ok',
  '/api/stats': (d) => Number.isFinite(d?.lake?.sources_with_data) || 'has no number of sources with data',
  '/api/checks': (d) => (d && typeof d === 'object' && !Array.isArray(d) && Object.keys(d).length > 0) || 'is empty',
  '/api/hubs': (d) => (Array.isArray(d) && d.length > 0) || 'is empty',
};

/** One look at the site: what is broken, and how many sources have data. */
export async function look(base, fetcher = fetch, retryAfter = RETRY_AFTER_S) {
  const problems = [];
  const assets = new Map();
  for (const path of PAGES) {
    const page = await get(base + path, fetcher, retryAfter);
    if (page.status !== 200 || !/^text\/html/.test(page.type)) {
      problems.push(`${path} answers ${page.status || page.error} ${page.type}`.trim());
      continue;
    }
    for (const name of HEADERS) if (!page.headers.get(name)) problems.push(`${path} has no ${name} header`);
    for (const item of assetsOf(page.body, base + path)) assets.set(item.url, item.kind);
  }
  for (const [url, kind] of assets) { // a Map also visits the fonts and modules added on the way
    const file = await get(url, fetcher, retryAfter);
    const path = new URL(url).pathname;
    if (file.status !== 200) problems.push(`${path} answers ${file.status || file.error}`);
    else if (!TYPES[kind].test(file.type)) problems.push(`${path} comes as "${file.type}", not as a ${kind}`);
    else {
      const named = kind === 'style' ? fontsOf(file.body, url) : kind === 'script' ? modulesOf(file.body, url) : [];
      for (const item of named) if (!assets.has(item.url)) assets.set(item.url, item.kind);
    }
  }
  let withData = null;
  let hubs = [];
  for (const [path, check] of Object.entries(JSON_CHECKS)) {
    const answer = await get(base + path, fetcher, retryAfter);
    const data = answer.status === 200 ? parse(answer.body) : undefined;
    const verdict = data === undefined ? `answers ${answer.status || answer.error} without JSON` : check(data);
    if (verdict !== true) problems.push(`${path} ${verdict}`);
    if (path === '/api/stats' && verdict === true) withData = data.lake.sources_with_data;
    if (path === '/api/hubs' && verdict === true) hubs = data;
  }
  const hub = String(hubs[0]?.id ?? '');
  if (/^[\w-]+$/.test(hub)) {
    const answer = await get(`${base}/api/hubs/${hub}`, fetcher, retryAfter);
    const data = answer.status === 200 ? parse(answer.body) : undefined;
    if (!data || typeof data !== 'object' || Array.isArray(data)) problems.push(`/api/hubs/${hub} answers ${answer.status || answer.error} without a hub`);
  }
  const push = await get(`${base}/ingest/live`, fetcher, retryAfter);
  if (!PUSH_ASKS_FOR_KEY.includes(push.status)) problems.push(`/ingest/live answers ${push.status || push.error}, not 401: the engine's pushes may not arrive`);
  return { problems, withData };
}

/** What is broken now that was not broken before the deploy. */
export function newProblems(before, after) {
  const known = new Set(before?.problems || []);
  const found = after.problems.filter((p) => !known.has(p));
  const was = Number(before?.withData) || 0;
  // At least one source may go: with a few sources, one is more than a tenth.
  if (was > 0 && (after.withData ?? 0) < Math.min(was * DATA_SHARE, was - 1)) found.push(`sources with data fell from ${was} to ${after.withData ?? 0}`);
  return found;
}

/** Looks again and again after a deploy. Good: two clean looks in a row, the later one after `fresh` seconds
 * (guests' JSON may be kept for 60 s). Bad: no such pair within `total` seconds. A window never ends on a clean
 * look: one more look decides, so one odd look just before the end cannot take a good deploy back. */
export async function watch(base, before, timing, fetcher = fetch, say = print) {
  const { wait, every, total, fresh, retry = RETRY_AFTER_S } = timing;
  const end = Math.max(total, fresh);
  const start = Date.now();
  const elapsed = () => (Date.now() - start) / 1000;
  let clean = 0;
  let last = [];
  let overtime = false;
  await sleep(wait);
  for (;;) {
    const after = await look(base, fetcher, retry);
    last = newProblems(before, after);
    clean = last.length ? 0 : clean + 1;
    say(last.length ? `  look at ${Math.round(elapsed())} s: ${last.join('; ')}` : `  look at ${Math.round(elapsed())} s: works`);
    if (clean >= 2 && elapsed() >= fresh) {
      const kept = after.problems.filter((p) => (before?.problems || []).includes(p));
      if (kept.length) say(`  broken before the deploy too, so not a reason to go back: ${kept.join('; ')}`);
      return { good: true, problems: [] };
    }
    if (elapsed() >= end) {
      if (clean === 0 || overtime) return { good: false, problems: last.length ? last : ['no two clean looks in a row'] };
      overtime = true;
    }
    await sleep(every);
  }
}

function timing() {
  const n = (name, value) => (Number.isFinite(Number(process.env[name])) && process.env[name] !== '' ? Number(process.env[name]) : value);
  return {
    wait: n('OPENUA_SITE_WAIT', 15),
    every: n('OPENUA_SITE_EVERY', 15),
    total: n('OPENUA_SITE_FOR', 90),
    fresh: n('OPENUA_SITE_FRESH', 75),
    retry: n('OPENUA_SITE_RETRY', RETRY_AFTER_S),
  };
}

async function main([command, first, second]) {
  if (command === 'url') {
    print(publicUrl(JSON.parse(stripJsonc(readFileSync(first, 'utf8'))), process.env.OPENUA_CF_URL));
  } else if (command === 'live') {
    print(liveVersion(JSON.parse(readFileSync(0, 'utf8'))));
  } else if (command === 'look') {
    const now = await look(first, fetch, timing().retry);
    writeFileSync(second, JSON.stringify(now));
    print(now.problems.length ? `before the deploy, already broken: ${now.problems.join('; ')}` : 'before the deploy: the site works');
  } else if (command === 'watch') {
    const result = await watch(first, JSON.parse(readFileSync(second, 'utf8')), timing());
    if (!result.good) {
      print(`not working after the deploy: ${result.problems.join('; ')}`);
      process.exitCode = BROKEN;
    }
  } else {
    process.stderr.write('usage: site-check.mjs url FILE | live | look URL OUT | watch URL BEFORE\n');
    process.exitCode = 2;
  }
}

function runDirectly() {
  try {
    return import.meta.url === pathToFileURL(realpathSync(process.argv[1])).href;
  } catch {
    return false;
  }
}

if (runDirectly()) {
  main(process.argv.slice(2)).catch((error) => {
    process.stderr.write(`the check itself failed: ${error.message}\n`);
    process.exitCode = 1; // not BROKEN: a checker that breaks is no verdict on the site
  });
}
