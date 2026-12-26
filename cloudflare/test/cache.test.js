// Public guests' JSON reads go through the edge cache (Cache API) for a minute, so many strangers
// reading the same page cost one D1 read, not one each. Owner and testers always read fresh.
import assert from 'node:assert/strict';
import { afterEach, beforeEach, test } from 'node:test';

import { COOKIE, cookieToken } from '../src/gate.js';
import worker from '../src/worker.js';
import { FakeD1 } from './fake-d1.js';

class FakeCache {
  constructor() { this.store = new Map(); }
  async match(request) { const hit = this.store.get(new URL(request.url).href); return hit ? hit.clone() : undefined; }
  async put(request, response) { this.store.set(new URL(request.url).href, response.clone()); }
}

let cache;
beforeEach(() => { cache = new FakeCache(); globalThis.caches = { default: cache }; });
afterEach(() => { delete globalThis.caches; });

function env() {
  const db = new FakeD1();
  db.prepare("INSERT INTO live (key, body, hash, updated_at) VALUES ('view:fuel', '{\"id\":\"fuel\"}', 'h1', '2026-12-24T10:00:00Z')").run();
  let reads = 0;
  const counting = { prepare: (sql) => { if (/FROM live/.test(sql)) reads += 1; return db.prepare(sql); }, batch: (s) => db.batch(s) };
  const assets = { async fetch() { return new Response('Not found', { status: 404 }); } };
  return { e: { OPENUA_ACCESS_KEY: 'k', PUBLIC_DEMO: '1', DB: counting, ASSETS: assets }, reads: () => reads };
}

const waits = [];
const ctx = { waitUntil: (p) => waits.push(p) };
const get = async (e, path, headers = {}) => {
  const response = await worker.fetch(new Request(`https://x.dev${path}`, { headers }), e, ctx);
  await Promise.all(waits);
  return response;
};

test('guests share one cached copy of a page read for a minute', async () => {
  const { e, reads } = env();
  const first = await get(e, '/api/views/fuel');
  assert.equal(first.status, 200);
  assert.equal(first.headers.get('Cache-Control'), 'public, max-age=60');
  assert.deepEqual(await first.json(), { id: 'fuel' });
  const second = await get(e, '/api/views/fuel');
  assert.deepEqual(await second.json(), { id: 'fuel' });
  assert.equal(reads(), 1, 'the second guest read came from the cache');
});

test('a guest holding the current copy gets an empty 304 from the cache', async () => {
  const { e } = env();
  const first = await get(e, '/api/views/fuel');
  const etag = first.headers.get('ETag');
  assert.ok(etag);
  const again = await get(e, '/api/views/fuel', { 'If-None-Match': etag });
  assert.equal(again.status, 304);
  assert.equal(await again.text(), '');
  assert.equal(again.headers.get('Cache-Control'), 'public, max-age=60');
});

test('missing pages are not cached', async () => {
  const { e } = env();
  assert.equal((await get(e, '/api/views/missing')).status, 404);
  assert.equal(cache.store.size, 0);
});

test('owner reads skip the cache and stay private', async () => {
  const { e, reads } = env();
  const cookie = `${COOKIE}=${await cookieToken('k')}`;
  await get(e, '/api/views/fuel', { Cookie: cookie });
  const owner = await get(e, '/api/views/fuel', { Cookie: cookie });
  assert.equal(owner.headers.get('Cache-Control'), 'private, no-cache');
  assert.equal(reads(), 2);
  assert.equal(cache.store.size, 0);
});

test('made-up query strings share the cached copy (no D1 read per random URL)', async () => {
  const { e, reads } = env();
  await get(e, '/api/views/fuel?x=1');
  await get(e, '/api/views/fuel?x=2&y=3');
  await get(e, '/api/views/fuel');
  assert.equal(reads(), 1);
  assert.equal(cache.store.size, 1);
});
