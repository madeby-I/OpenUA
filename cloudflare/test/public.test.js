// Public demo mode (PUBLIC_DEMO=1): anybody gets the portal, owner and testers keep their cookies,
// /admin stays owner-only, search engines may index the portal, guests are never tracked.
import assert from 'node:assert/strict';
import { test } from 'node:test';

import { COOKIE, cookieToken, inviteCookie } from '../src/gate.js';
import worker from '../src/worker.js';
import { FakeD1 } from './fake-d1.js';

const KEY = 'test-access-key-123';
const PAGE = '<!doctype html><html lang="uk"><head><meta charset="utf-8"><title>OpenUA — дані України</title>'
  + '<meta name="description" content="old"></head><body><main id="view"></main></body></html>';

function env(extra = {}) {
  const files = { '/index.html': PAGE, '/api/hubs.json': '[{"id":"finance"}]', '/api/stats.json': '{}', '/js/main.js': 'export {}', '/fonts/inter-cyrillic.woff2': 'font' };
  return {
    OPENUA_ACCESS_KEY: KEY,
    OPENUA_MODEL: 'claude-opus-5-5',
    PUBLIC_DEMO: '1',
    DB: new FakeD1(),
    ASSETS: {
      async fetch(request) {
        const path = new URL(request.url).pathname;
        const key = path === '/' ? '/index.html' : path;
        return key in files ? new Response(files[key], { headers: { 'Content-Type': key.endsWith('.html') ? 'text/html; charset=utf-8' : 'application/octet-stream' } }) : new Response('Not found', { status: 404 });
      },
    },
    ...extra,
  };
}

const ctx = { waitUntil() {} };

function call(e, path, { cookie = '', method = 'GET', headers = {} } = {}) {
  const h = new Headers(headers);
  if (cookie) h.set('Cookie', cookie);
  return worker.fetch(new Request(`https://openua.example.dev${path}`, { method, headers: h }), e, ctx);
}

const ownerCookie = async () => `${COOKIE}=${await cookieToken(KEY)}`;

test('switched off (the default) the copy stays private', async () => {
  for (const flag of [undefined, '0', '', 'yes']) {
    const e = env({ PUBLIC_DEMO: flag });
    const home = await call(e, '/');
    assert.equal(home.status, 401, `PUBLIC_DEMO=${flag}`);
    const robots = await (await call(e, '/robots.txt')).text();
    assert.match(robots, /Disallow: \/\n/);
    assert.equal((await call(e, '/sitemap.xml')).status, 401);
  }
});

test('switched on, a stranger gets the portal without a link', async () => {
  const home = await call(env(), '/');
  assert.equal(home.status, 200);
  const html = await home.text();
  assert.match(html, /data-ou-role="guest"/);
  assert.equal((await call(env(), '/api/hubs')).status, 200);
  assert.equal((await call(env(), '/js/main.js')).status, 200);
});

test('guests are never tracked: no script, no cookie, no notice, no analytics endpoint', async () => {
  const home = await call(env(), '/');
  const html = await home.text();
  assert.doesNotMatch(html, /t\.js/);
  assert.equal(home.headers.get('Set-Cookie'), null);
  const e = env();
  const posted = await call(e, '/t/e', { method: 'POST' });
  assert.equal(posted.status, 404);
  assert.equal(e.DB.rows('SELECT count(*) AS n FROM batches')[0].n, 0);
  assert.equal((await call(e, '/t.js')).status, 404);
});

test('owner and testers keep working exactly as before (their cookies win)', async () => {
  const e = env();
  const owner = await call(e, '/', { cookie: await ownerCookie() });
  const html = await owner.text();
  assert.match(html, /data-ou-role="owner"/);
  assert.match(html, /<script src="\/t\.js" defer><\/script><\/body>/);
  e.DB.prepare("INSERT INTO invites (id, token_hash, name, created_at) VALUES ('abc123', 'h', 'Olena', '2026-12-01')").run();
  const tester = await call(e, '/', { cookie: `${COOKIE}=${await inviteCookie(KEY, 'abc123')}` });
  assert.match(await tester.text(), /data-ou-role="tester"/);
});

test('/admin stays owner-only: 404 for guests and testers', async () => {
  const e = env();
  for (const path of ['/admin', '/admin/', '/admin/api/overview', '/ADMIN/', '/admin/api/public']) {
    assert.equal((await call(e, path)).status, 404, path);
  }
  assert.equal((await call(e, '/admin/api/overview', { cookie: await ownerCookie() })).status, 200);
});

test('a forged or revoked cookie in public mode simply makes a guest', async () => {
  const home = await call(env(), '/', { cookie: `${COOKIE}=forged` });
  assert.equal(home.status, 200);
  assert.match(await home.text(), /data-ou-role="guest"/);
});

test('in public mode the portal may be indexed; admin, links and data may not', async () => {
  const e = env();
  const home = await call(e, '/');
  assert.equal(home.headers.get('X-Robots-Tag'), null);
  assert.equal((await call(e, '/api/hubs')).headers.get('X-Robots-Tag'), 'noindex, nofollow');
  assert.equal((await call(e, '/admin/')).headers.get('X-Robots-Tag'), 'noindex, nofollow');
  assert.equal((await call(e, '/open/whatever')).headers.get('X-Robots-Tag'), 'noindex, nofollow');
  const privateHome = await call(env({ PUBLIC_DEMO: '0' }), '/', { cookie: await ownerCookie() });
  assert.equal(privateHome.headers.get('X-Robots-Tag'), 'noindex, nofollow');
});

test('robots.txt and sitemap.xml describe the public portal', async () => {
  const robots = await (await call(env(), '/robots.txt')).text();
  assert.match(robots, /User-agent: \*/);
  assert.match(robots, /Allow: \/\n/);
  for (const path of ['/admin/', '/open/', '/t/']) assert.match(robots, new RegExp(`Disallow: ${path}\\n`));
  assert.doesNotMatch(robots, /Disallow: \/api\//, 'the portal renders from /api: crawlers must be able to read it');
  assert.match(robots, /Sitemap: https:\/\/openua\.example\.dev\/sitemap\.xml/);
  const sitemap = await call(env(), '/sitemap.xml');
  assert.match(sitemap.headers.get('Content-Type'), /xml/);
  const xml = await sitemap.text();
  assert.match(xml, /<loc>https:\/\/openua\.example\.dev\/<\/loc>/);
  assert.match(xml, /hreflang="en" href="https:\/\/openua\.example\.dev\/\?lang=en"/);
  assert.match(xml, /hreflang="uk"/);
});

test('the page carries canonical, description and Open Graph tags in Ukrainian and English', async () => {
  const uk = await (await call(env(), '/')).text();
  assert.match(uk, /<link rel="canonical" href="https:\/\/openua\.example\.dev\/">/);
  assert.match(uk, /<meta property="og:image" content="https:\/\/openua\.example\.dev\/og\/openua-uk\.png">/);
  assert.match(uk, /<meta property="og:image:width" content="1200">/);
  assert.match(uk, /<meta property="og:image:height" content="630">/);
  assert.match(uk, /<meta property="og:locale" content="uk_UA">/);
  assert.match(uk, /<meta name="twitter:card" content="summary_large_image">/);
  assert.match(uk, /<link rel="alternate" hreflang="en" href="https:\/\/openua\.example\.dev\/\?lang=en">/);
  assert.equal((uk.match(/<title>/g) || []).length, 1, 'one title only');
  assert.equal((uk.match(/name="description"/g) || []).length, 1, 'one description only');
  const en = await (await call(env(), '/?lang=en')).text();
  assert.match(en, /<html lang="en"/);
  assert.match(en, /<title>OpenUA — Ukraine’s public data, in plain words<\/title>/);
  assert.match(en, /<link rel="canonical" href="https:\/\/openua\.example\.dev\/\?lang=en">/);
  assert.match(en, /og\/openua-en\.png/);
  assert.match(en, /<meta property="og:locale" content="en_GB">/);
});

test('the share text promises what the site does: a check every 15 minutes (site finding 12)', async () => {
  for (const [path, every] of [['/', /Перевіряємо кожні 15 хвилин/], ['/?lang=en', /every 15 minutes/]]) {
    const html = await (await call(env(), path)).text();
    for (const name of ['name="description"', 'property="og:description"', 'name="twitter:description"']) {
      const content = html.match(new RegExp(`<meta ${name} content="([^"]*)"`))?.[1] || '';
      assert.match(content, every, `${path} ${name}`);
      assert.doesNotMatch(content, /щохвилин|every minute|kept fresh/i, `${path} ${name}`);
    }
  }
});

test('titles and descriptions are escaped HTML, never raw', async () => {
  const html = await (await call(env(), '/?lang=%22%3E%3Cscript%3E')).text();
  assert.doesNotMatch(html, /<script>/);
  assert.match(html, /<html lang="uk"/);
});

test('fonts and the preview image may be cached by browsers for a week', async () => {
  const font = await call(env(), '/fonts/inter-cyrillic.woff2');
  assert.match(font.headers.get('Cache-Control'), /public, max-age=604800/);
});

test('the page arrives with its stylesheets inline: no render-blocking round trips', async () => {
  const page = '<html lang="uk"><head><title>x</title><link rel="stylesheet" href="tokens.css">\n<link rel="stylesheet" href="styles.css"></head><body></body></html>';
  const css = { '/tokens.css': ':root{--a:1}@font-face{src:url("fonts/x.woff2")}', '/styles.css': 'body{color:red}/* </style><script>alert(1)</script> */' };
  const e = env();
  e.ASSETS = { async fetch(request) {
    const path = new URL(request.url).pathname;
    if (path === '/' || path === '/index.html') return new Response(page, { headers: { 'Content-Type': 'text/html' } });
    return path in css ? new Response(css[path], { headers: { 'Content-Type': 'text/css' } }) : new Response('', { status: 404 });
  } };
  const html = await (await call(e, '/')).text();
  assert.doesNotMatch(html, /<link rel="stylesheet"/);
  assert.match(html, /<style data-href="tokens.css">:root\{--a:1\}@font-face\{src:url\("fonts\/x.woff2"\)\}<\/style>/);
  assert.match(html, /<style data-href="styles.css">body\{color:red\}/);
  assert.doesNotMatch(html, /<\/style><script>/, 'a stylesheet cannot close the style element');
  // a stylesheet that cannot be read stays a link: the page still works
  e.ASSETS = { async fetch(request) {
    const path = new URL(request.url).pathname;
    return path === '/' ? new Response(page, { headers: { 'Content-Type': 'text/html' } }) : new Response('', { status: 404 });
  } };
  const fallback = await (await call(e, '/')).text();
  assert.match(fallback, /<link rel="stylesheet" href="tokens.css">/);
});

test('the origin is escaped wherever it is written into the page', async () => {
  const { seoHead } = await import('../src/public.js');
  const head = seoHead('https://a.dev"><script>x</script>', 'uk');
  assert.doesNotMatch(head, /<script>/);
  assert.match(head, /href="https:\/\/a\.dev&quot;&gt;/);
});

test('a limit at 0 closes the copilot to guests, and the page knows before they type', async () => {
  const guest = async (vars) => (await (await call(env(vars), '/api/stats')).json()).copilot;
  assert.equal((await guest({})).allowed, true);
  for (const name of ['COPILOT_GUEST_DAILY', 'COPILOT_SITE_DAILY', 'COPILOT_SITE_DAILY_USD']) {
    assert.equal((await guest({ [name]: '0' })).allowed, false, name);
  }
  const page = async (vars, options) => (await call(env(vars), '/', options)).text();
  assert.match(await page({ COPILOT_GUEST_DAILY: '0' }), /<html[^>]* data-ou-copilot="closed"/);
  assert.doesNotMatch(await page({}), /data-ou-copilot/);
  assert.doesNotMatch(await page({ COPILOT_GUEST_DAILY: '0' }, { cookie: await ownerCookie() }), /data-ou-copilot/);
  const owner = await (await call(env({ COPILOT_GUEST_DAILY: '0' }), '/api/stats', { cookie: await ownerCookie() })).json();
  assert.equal(owner.copilot.allowed, true, 'the owner keeps it');
});

test('guests at the old address move to the public one; the owner stays', async () => {
  const e = env({ PUBLIC_URL: 'https://openua.example.org' });
  const moved = await call(e, '/?lang=en');
  assert.equal(moved.status, 302);
  assert.equal(moved.headers.get('Location'), 'https://openua.example.org/?lang=en');
  assert.equal((await call(e, '/', { cookie: await ownerCookie() })).status, 200);
  assert.match(await (await call(e, '/robots.txt')).text(), /Sitemap: https:\/\/openua\.example\.org\/sitemap\.xml/);
  assert.equal((await call(env({ PUBLIC_URL: 'https://openua.example.dev' }), '/')).status, 200, 'already there: no loop');
  assert.equal((await call(env({ PUBLIC_URL: '' }), '/')).status, 200);
});
