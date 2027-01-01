import assert from 'node:assert/strict';
import { test } from 'node:test';

import { Snapshot } from '../src/copilot.js';
import { COOKIE, cookieToken } from '../src/gate.js';
import { LIVE_KEY, MAX_PUSH_BODY, readLive, staticPath, validatePush } from '../src/live.js';
import worker, { apiRead } from '../src/worker.js';
import { FakeD1 } from './fake-d1.js';

const ACCESS = 'test-access-key-123';
const PUSH = 'push-key-456';
const ctx = { waitUntil() {} };

function env(files = {}, extra = {}) {
  return {
    OPENUA_ACCESS_KEY: ACCESS,
    OPENUA_PUSH_KEY: PUSH,
    DB: new FakeD1(),
    ASSETS: {
      async fetch(request) {
        const path = new URL(request.url).pathname;
        return path in files ? new Response(files[path], { headers: { ETag: '"static"' } }) : new Response('Not found', { status: 404 });
      },
    },
    ...extra,
  };
}

function push(e, body, { key = PUSH, method = 'POST' } = {}) {
  const headers = new Headers({ 'Content-Type': 'application/json' });
  if (key) headers.set('Authorization', `Bearer ${key}`);
  const init = { method, headers };
  if (method === 'POST') init.body = typeof body === 'string' ? body : JSON.stringify(body);
  return worker.fetch(new Request('https://openua.example.dev/ingest/live', init), e, ctx);
}

async function visit(e, path, headers = {}) {
  const h = new Headers(headers);
  h.set('Cookie', `${COOKIE}=${await cookieToken(ACCESS)}`);
  return worker.fetch(new Request(`https://openua.example.dev${path}`, { headers: h }), e, ctx);
}

const row = (key, hash, body, extra = {}) => ({ key, hash, body: typeof body === 'string' ? body : JSON.stringify(body), ...extra });

test('without a push key the endpoint does not exist; a wrong key is refused', async () => {
  const none = env({}, { OPENUA_PUSH_KEY: '' });
  assert.equal((await push(none, { at: 'x', rows: [] })).status, 404);
  const e = env();
  assert.equal((await push(e, { at: 'x', rows: [] }, { key: 'wrong' })).status, 401);
  assert.equal((await push(e, { at: 'x', rows: [] }, { key: '' })).status, 401);
  assert.equal((await push(e, { at: 'x', rows: [] }, { key: ACCESS })).status, 401); // the visitor key is not the push key
  assert.equal(e.DB.rows('SELECT * FROM live').length, 0);
});

test('the push runs before the visitor gate: no cookie needed, and no cookie gets in with it', async () => {
  const e = env();
  const response = await push(e, { at: '2026-12-24T16:00:00Z', rows: [row('stats', 'a.a', { sources: 1 })] });
  assert.equal(response.status, 200);
  assert.equal(response.headers.get('Set-Cookie'), null);
  const locked = await worker.fetch(new Request('https://openua.example.dev/api/stats', { headers: { Authorization: `Bearer ${PUSH}` } }), e, ctx);
  assert.equal(locked.status, 401); // the push key does not open the portal
});

test('rows are stored once per change; unchanged hashes cost no write', async () => {
  const e = env();
  const first = await (await push(e, { at: 't1', rows: [row('view:rates', 'h1.h1', { v: 1 }), row('source:nbu', 's1.f1', { id: 'nbu' }, { preview: '{"kind":"cards"}', records: '{"records":[]}', copilot: 'text' })] })).json();
  assert.equal(first.written, 2);
  const again = await (await push(e, { at: 't2', rows: [row('view:rates', 'h1.h1', { v: 1 })] })).json();
  assert.equal(again.written, 0);
  const changed = await (await push(e, { at: 't3', rows: [row('view:rates', 'h2.h2', { v: 2 })] })).json();
  assert.equal(changed.written, 1);
  assert.deepEqual(e.DB.rows("SELECT body, hash FROM live WHERE key = 'view:rates'"), [{ body: '{"v":2}', hash: 'h2.h2' }]);
  const source = e.DB.rows("SELECT preview, records, copilot FROM live WHERE key = 'source:nbu'")[0];
  assert.deepEqual(source, { preview: '{"kind":"cards"}', records: '{"records":[]}', copilot: 'text' });
});

test('every push, even an empty one, tells the site the engine is alive', async () => {
  const e = env();
  await push(e, { at: 't1', rows: [row('stats', 'a.a', { sources: 1 })] });
  const before = e.DB.rows("SELECT updated_at FROM live WHERE key = 'stats'")[0].updated_at;
  await new Promise((r) => setTimeout(r, 5));
  await push(e, { at: 't2', rows: [] });
  const after = e.DB.rows("SELECT updated_at FROM live WHERE key = 'stats'")[0].updated_at;
  assert.ok(after > before);
  await push(e, { at: 't3', rows: [row('stats', 'a.a', { sources: 1 })] }); // same hash, still a heartbeat
  assert.ok(e.DB.rows("SELECT updated_at FROM live WHERE key = 'stats'")[0].updated_at >= after);
});

test('GET returns what the Worker holds, so a restarted pusher sends only changes', async () => {
  const e = env();
  await push(e, { at: 't', rows: [row('hubs', 'x.x', []), row('c:meta', 'y.y', {})] });
  const response = await push(e, null, { method: 'GET' });
  assert.deepEqual(await response.json(), { hubs: 'x.x', 'c:meta': 'y.y' });
  assert.equal((await push(e, null, { method: 'GET', key: 'nope' })).status, 401);
});

test('pushes are checked strictly before anything is written', () => {
  const ok = { at: 't', rows: [row('stats', 'a', '{}')] };
  assert.equal(validatePush(ok).rows[0].preview, null);
  const bad = [
    [null, /object/], [[], /object/], [{ rows: [] }, /at/], [{ at: 't', rows: 'x' }, /rows/],
    [{ at: 't', rows: Array.from({ length: 51 }, (_, i) => row(`view:v${i}`, 'h', '{}')) }, /at most 50/],
    [{ at: 't', rows: [row('../_c/meta', 'h', '{}')] }, /unknown key/],
    [{ at: 't', rows: [row('view:UPPER', 'h', '{}')] }, /unknown key/],
    [{ at: 't', rows: [row('c:secrets', 'h', '{}')] }, /unknown key/],
    [{ at: 't', rows: [row('hubs', 'h', '{}'), row('hubs', 'h', '{}')] }, /twice/],
    [{ at: 't', rows: [row('hubs', 'h"; drop', '{}')] }, /hash/],
    [{ at: 't', rows: [{ key: 'hubs', hash: 'h', body: { not: 'a string' } }] }, /body/],
    [{ at: 't', rows: [row('source:x', 'h', '{}', { preview: 5 })] }, /preview/],
  ];
  for (const [input, message] of bad) assert.throws(() => validatePush(input), message, JSON.stringify(input)?.slice(0, 80));
  for (const key of ['stats', 'hubs', 'sources', 'hub:finance', 'view:exchange-rates', 'source:nbu-rates', 'c:views_index', 'c:sources', 'c:digest', 'c:meta']) {
    assert.match(key, LIVE_KEY);
  }
});

test('bad or oversized pushes are refused with a status, never stored', async () => {
  const e = env();
  assert.equal((await push(e, '{not json')).status, 400);
  assert.equal((await push(e, { at: 't', rows: [row('nope', 'h', '{}')] })).status, 400);
  assert.equal((await push(e, { at: 't', rows: [row('hubs', 'h', 'x'.repeat(MAX_PUSH_BODY))] })).status, 413);
  assert.equal((await push(e, null, { method: 'PUT' })).status, 405);
  const limited = env({}, { PUSH_LIMITER: { limit: async () => ({ success: false }) } });
  assert.equal((await push(limited, { at: 't', rows: [] })).status, 429);
  assert.equal(e.DB.rows('SELECT * FROM live').length, 0);
});

test('portal reads come from the live row with an ETag, and 304 when unchanged', async () => {
  const e = env({ '/api/views/rates.json': '{"old":true}' });
  await push(e, { at: 't', rows: [row('view:rates', 'v1.v1', { fresh: true }), row('source:nbu', 's.f', { id: 'nbu' }, { preview: '{"kind":"table"}' })] });
  const page = await visit(e, '/api/views/rates');
  assert.deepEqual(await page.json(), { fresh: true });
  const etag = page.headers.get('ETag');
  assert.equal(etag, '"v1.v1"');
  const again = await visit(e, '/api/views/rates', { 'If-None-Match': etag });
  assert.equal(again.status, 304);
  assert.equal(await again.text(), '');
  assert.deepEqual(await (await visit(e, '/api/sources/nbu/preview')).json(), { kind: 'table' });
  assert.notEqual((await visit(e, '/api/sources/nbu/preview')).headers.get('ETag'), (await visit(e, '/api/sources/nbu')).headers.get('ETag'));
});

test('anything not pushed yet, or a broken database, falls back to the static file', async () => {
  const files = { '/api/hubs.json': '[{"id":"static"}]', '/api/views/rates.json': '{"static":true}', '/api/sources.json': '[{"full":1}]', '/api/sources.brief.json': '{"rows":[]}' };
  const e = env(files);
  assert.deepEqual(await (await visit(e, '/api/hubs')).json(), [{ id: 'static' }]);
  assert.deepEqual(await (await visit(e, '/api/sources')).json(), [{ full: 1 }]);
  assert.deepEqual(await (await visit(e, '/api/sources?fields=brief')).json(), { rows: [] });
  const errors = [];
  const original = console.error;
  console.error = (...args) => errors.push(args.join(' '));
  try {
    const broken = env(files, { DB: { prepare() { throw new Error('D1_ERROR: overloaded'); } } });
    assert.deepEqual(await (await visit(broken, '/api/views/rates')).json(), { static: true });
    assert.deepEqual(await (await visit(broken, '/api/hubs')).json(), [{ id: 'static' }]);
  } finally {
    console.error = original;
  }
  assert.equal(errors.filter((m) => m.includes('live rows unavailable')).length, 1); // logged once, not per request
});

test('stats say when the engine last reported, and the full source list stays a file', async () => {
  const e = env({ '/api/stats.json': '{"snapshot_at":"2026-10-01T00:00:00Z"}' });
  const fallback = await (await visit(e, '/api/stats')).json();
  assert.equal(fallback.snapshot_at, '2026-10-01T00:00:00Z');
  assert.equal(fallback.live, undefined);
  await push(e, { at: 't', rows: [row('stats', 'a.a', { sources: 5, updated: '2026-12-24T16:00:00' })] });
  const live = await visit(e, '/api/stats');
  const data = await live.json();
  assert.equal(data.sources, 5);
  assert.match(data.live.reported_at, /^\d{4}-\d\d-\d\dT/);
  assert.equal(data.copilot.key_present, false);
  assert.equal((await visit(e, '/api/stats', { 'If-None-Match': live.headers.get('ETag') })).status, 304);
  assert.deepEqual(apiRead('/api/sources'), { key: null, column: 'body', file: '/api/sources.json' });
});

test('copy_late passes through as pushed, and is absent when the engine does not send it', async () => {
  const e = env({ '/api/stats.json': '{"sources":5}' });
  const seen = async () => (await (await visit(e, '/api/stats')).json()).copy_late;
  assert.equal(await seen(), undefined);
  await push(e, { at: 't', rows: [row('stats', 'a.a', { sources: 5, copy_late: true })] });
  assert.equal(await seen(), true);
  await push(e, { at: 't', rows: [row('stats', 'b.b', { sources: 5, copy_late: false })] });
  assert.equal(await seen(), false);
  await push(e, { at: 't', rows: [row('stats', 'c.c', { sources: 5 })] });
  assert.equal(await seen(), undefined);
});

test('REPO_URL gives the About page its code link, from the file and from a pushed row', async () => {
  const code = 'https://github.com/example/openua';
  const files = { '/api/stats.json': '{"repo_url":""}' };
  const e = { ...env(files), REPO_URL: code };
  assert.equal((await (await visit(e, '/api/stats')).json()).repo_url, code);
  await push(e, { at: 't', rows: [row('stats', 'a.a', { sources: 5, repo_url: '' })] });
  assert.equal((await (await visit(e, '/api/stats')).json()).repo_url, code);
  const without = env(files);
  await push(without, { at: 't', rows: [row('stats', 'a.a', { repo_url: 'https://example.org/code' })] });
  assert.equal((await (await visit(without, '/api/stats')).json()).repo_url, 'https://example.org/code', "without it the engine's own address stays");
});

test('the copilot reads pushed rows first, then the deployed files', async () => {
  const e = env({ '/_c/views_index.txt': 'static index', '/_c/records/old.json': '{"records":[{"v":"old"}]}' });
  await push(e, { at: 't', rows: [row('source:nbu', 's.f', '{}', { copilot: 'NBU described', records: '{"records":[{"v":"Долар"}]}' })] });
  const snapshot = new Snapshot(e, 'https://x.dev');
  assert.equal(await snapshot.runTool('describe_source', { source_id: 'nbu' }), 'NBU described');
  assert.equal(JSON.parse(await snapshot.runTool('get_records', { source_id: 'nbu', q: 'долар' })).matched, 1);
  assert.equal(await snapshot.runTool('list_views', {}), 'static index');
  assert.equal(JSON.parse(await snapshot.runTool('get_records', { source_id: 'old' })).records[0].v, 'old');
  await push(e, { at: 't', rows: [row('stats', 'a.a', '{}')] });
  assert.match(await snapshot.reportedAt(), /^\d{4}-/);
  assert.equal(await readLive(e, 'stats', 'nonsense'), null); // only known columns are ever selected
});

test('live keys map to the same files export.py writes', () => {
  assert.equal(staticPath('view:rates', 'copilot'), '/_c/view/rates.txt');
  assert.equal(staticPath('source:nbu', 'preview'), '/api/sources/nbu/preview.json');
  assert.equal(staticPath('source:nbu', 'records'), '/_c/records/nbu.json');
  assert.equal(staticPath('c:sources'), '/_c/sources.ndjson');
  assert.equal(staticPath('sources'), '/api/sources.brief.json');
  assert.equal(staticPath('checks'), '/api/checks.json');
  assert.deepEqual(apiRead('/api/checks'), { key: 'checks', column: 'body', file: '/api/checks.json' });
  assert.equal(staticPath('hubs', 'copilot'), null);
  assert.equal(staticPath('../etc'), null);
});
