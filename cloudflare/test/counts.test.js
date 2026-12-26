// Anonymous daily page loads for public guests: no ids, no IPs, one row per page per day, batched.
import assert from 'node:assert/strict';
import { test } from 'node:test';

import { LoadCounter, loads, pageOf } from '../src/counts.js';
import { kyivDay, kyivDayStart } from '../src/kyiv.js';
import worker from '../src/worker.js';
import { FakeD1 } from './fake-d1.js';

const get = (path, headers = {}) => new Request(`https://x.dev${path}`, { headers });

test('pageOf maps the reads a page makes to its portal route, and nothing else', () => {
  assert.equal(pageOf('/'), '/');
  assert.equal(pageOf('/index.html'), '/');
  assert.equal(pageOf('/api/views/exchange-rates'), '/v/exchange-rates');
  assert.equal(pageOf('/api/hubs/finance'), '/t/finance');
  assert.equal(pageOf('/api/sources/nbu-exchange-rates'), '/s/nbu-exchange-rates');
  for (const other of ['/api/hubs', '/api/stats', '/api/sources', '/api/sources/x/preview', '/js/main.js', '/api/views/UPPER', '/api/views/a/b']) {
    assert.equal(pageOf(other), null, other);
  }
});

test('Kyiv days roll over at Kyiv midnight, not UTC midnight', () => {
  assert.equal(kyivDay(Date.parse('2026-12-24T21:59:00Z')), '2026-12-24');
  assert.equal(kyivDay(Date.parse('2026-12-24T22:01:00Z')), '2026-12-25'); // winter: UTC+2
  assert.equal(kyivDay(Date.parse('2026-07-01T21:01:00Z')), '2026-07-02'); // summer: UTC+3
  assert.equal(kyivDayStart(Date.parse('2026-12-25T10:00:00Z')), '2026-12-24T22:00:00.000Z');
  assert.equal(kyivDayStart(Date.parse('2026-07-02T10:00:00Z')), '2026-07-01T21:00:00.000Z');
});

test('loads are batched: one upsert per page per flush, counts add up', async () => {
  const db = new FakeD1();
  const counter = new LoadCounter({ flushMs: 30_000, maxPending: 1000 });
  let now = Date.parse('2026-12-24T10:00:00Z');
  const waits = [];
  const ctx = { waitUntil: (p) => waits.push(p) };
  // the first load after a quiet spell is written at once
  counter.add({ DB: db }, ctx, get('/'), '/', now);
  await Promise.all(waits);
  assert.deepEqual(db.rows('SELECT day, page, loads FROM page_loads'), [{ day: '2026-12-24', page: '/', loads: 1 }]);
  // then loads pile up in memory until the next flush
  for (let i = 0; i < 5; i += 1) counter.add({ DB: db }, ctx, get('/'), '/', now += 1000);
  counter.add({ DB: db }, ctx, get('/'), '/v/fuel', now += 1000);
  await Promise.all(waits);
  assert.equal(db.rows('SELECT sum(loads) AS n FROM page_loads')[0].n, 1);
  counter.add({ DB: db }, ctx, get('/'), '/v/fuel', now += 30_000);
  await Promise.all(waits);
  assert.deepEqual(db.rows('SELECT page, loads FROM page_loads ORDER BY page'), [{ page: '/', loads: 6 }, { page: '/v/fuel', loads: 2 }]);
});

test('rows hold only a day, a page and a number', () => {
  const db = new FakeD1();
  const columns = db.rows("SELECT name FROM pragma_table_info('page_loads')").map((r) => r.name);
  assert.deepEqual(columns, ['day', 'page', 'loads']);
});

test('background refreshes, bots and HEAD requests are not page loads', async () => {
  const db = new FakeD1();
  const counter = new LoadCounter({ flushMs: 0 });
  const waits = [];
  const ctx = { waitUntil: (p) => waits.push(p) };
  counter.add({ DB: db }, ctx, get('/', { 'Cache-Control': 'max-age=0' }), '/');
  counter.add({ DB: db }, ctx, get('/', { 'Cache-Control': 'no-cache' }), '/');
  counter.add({ DB: db }, ctx, get('/', { 'User-Agent': 'Mozilla/5.0 (compatible; Googlebot/2.1)' }), '/');
  counter.add({ DB: db }, ctx, new Request('https://x.dev/', { method: 'HEAD' }), '/');
  await Promise.all(waits);
  assert.equal(db.rows('SELECT count(*) AS n FROM page_loads')[0].n, 0);
});

test('a database error loses the batch quietly; pages never fail because of counting', async () => {
  const counter = new LoadCounter({ flushMs: 0 });
  const waits = [];
  const broken = { prepare() { throw new Error('D1 down'); }, batch() { throw new Error('D1 down'); } };
  const errors = console.error;
  console.error = () => {};
  try {
    counter.add({ DB: broken }, { waitUntil: (p) => waits.push(p) }, get('/'), '/');
    await Promise.all(waits);
  } finally {
    console.error = errors;
  }
});

test('the Worker counts guest page loads in public mode only, and never owner or tester visits', async () => {
  const db = new FakeD1();
  const files = { '/index.html': '<html><head><title>x</title></head><body></body></html>', '/api/views/fuel.json': '{"id":"fuel"}' };
  const assets = { async fetch(r) { const p = new URL(r.url).pathname; const k = p === '/' ? '/index.html' : p; return k in files ? new Response(files[k], { headers: { 'Content-Type': k.endsWith('html') ? 'text/html' : 'application/json' } }) : new Response('', { status: 404 }); } };
  const waits = [];
  const ctx = { waitUntil: (p) => waits.push(p) };
  const env = { OPENUA_ACCESS_KEY: 'k', PUBLIC_DEMO: '1', DB: db, ASSETS: assets };
  await worker.fetch(new Request('https://x.dev/'), env, ctx);
  await worker.fetch(new Request('https://x.dev/api/views/fuel'), env, ctx);
  await worker.fetch(new Request('https://x.dev/api/views/missing'), env, ctx);
  await Promise.all(waits);
  await loads.flush(env);
  const rows = db.rows('SELECT page, loads FROM page_loads ORDER BY page');
  assert.deepEqual(rows, [{ page: '/', loads: 1 }, { page: '/v/fuel', loads: 1 }]);
  await worker.fetch(new Request('https://x.dev/'), { ...env, PUBLIC_DEMO: '0' }, ctx);
  await Promise.all(waits);
  await loads.flush(env);
  assert.equal(db.rows('SELECT sum(loads) AS n FROM page_loads')[0].n, 2);
});

test('the owner dashboard shows the anonymous totals', async () => {
  const { adminApi } = await import('../src/admin.js');
  const db = new FakeD1();
  const today = new Date().toISOString().slice(0, 10);
  db.prepare('INSERT INTO page_loads (day, page, loads) VALUES (?, ?, ?), (?, ?, ?)').bind(today, '/', 7, today, '/v/fuel', 3).run();
  const response = await adminApi(new Request('https://x.dev/admin/api/overview'), { DB: db }, new URL('https://x.dev/admin/api/overview?days=7'));
  const data = await response.json();
  assert.equal(data.public.loads, 10);
  assert.deepEqual(data.public.top_pages, [{ route: '/', loads: 7 }, { route: '/v/fuel', loads: 3 }]);
});

test('each isolate writes at most a daily budget of rows, whatever a scraper does', async () => {
  const db = new FakeD1();
  const counter = new LoadCounter({ flushMs: 0, maxRowsPerDay: 3 });
  const waits = [];
  const ctx = { waitUntil: (p) => waits.push(p) };
  let now = Date.parse('2026-12-24T10:00:00Z');
  for (let i = 0; i < 10; i += 1) counter.add({ DB: db }, ctx, get('/'), `/v/page-${i}`, now += 1000);
  await Promise.all(waits);
  assert.equal(db.rows('SELECT count(*) AS n FROM page_loads')[0].n, 3);
  counter.add({ DB: db }, ctx, get('/'), '/v/next-day', now + 86_400_000);
  await Promise.all(waits);
  assert.equal(db.rows('SELECT count(*) AS n FROM page_loads')[0].n, 4, 'a new Kyiv day has a new budget');
});

test('the dashboard keeps guest questions apart from the testers\' numbers', async () => {
  const { adminApi } = await import('../src/admin.js');
  const db = new FakeD1();
  const ts = new Date().toISOString();
  db.prepare("INSERT INTO copilot (ts, user_id, question) VALUES (?, 'guest', ''), (?, 'guest', ''), (?, 'abc123', 'q')").bind(ts, ts, ts).run();
  const data = await (await adminApi(new Request('https://x.dev/admin/api/overview'), { DB: db }, new URL('https://x.dev/admin/api/overview?days=7'))).json();
  assert.equal(data.questions, 1);
  assert.equal(data.public.questions, 2);
});
