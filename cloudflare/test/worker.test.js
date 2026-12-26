import assert from 'node:assert/strict';
import { test } from 'node:test';

import { Snapshot, chat, echoContent, validateChat, validateInput } from '../src/copilot.js';
import { COOKIE, cookieToken } from '../src/gate.js';
import worker, { apiFile, isInternal } from '../src/worker.js';

const KEY = 'test-access-key-123';

function fakeEnv(files = {}, extra = {}) {
  return {
    OPENUA_ACCESS_KEY: KEY,
    OPENUA_MODEL: 'claude-opus-5-5',
    ASSETS: {
      async fetch(request) {
        // Like the real asset store: decode each segment and collapse slashes before lookup.
        const path = new URL(request.url).pathname.split('/').map(decodeURIComponent).join('/').replace(/\/+/g, '/');
        const key = path === '/' ? '/index.html' : path;
        return key in files ? new Response(files[key]) : new Response('Not found', { status: 404 });
      },
    },
    ...extra,
  };
}

const ctx = { waitUntil() {} };

async function call(env, path, { cookie = true, method = 'GET', body } = {}) {
  const headers = new Headers();
  if (cookie) headers.set('Cookie', `other=1; ${COOKIE}=${await cookieToken(KEY)}`);
  if (body) headers.set('Content-Type', 'application/json');
  return worker.fetch(new Request(`https://openua.example.dev${path}`, { method, headers, body }), env, ctx);
}

test('locks every page without the access cookie', async () => {
  const env = fakeEnv({ '/index.html': '<html>portal</html>', '/api/hubs.json': '[]' });
  for (const path of ['/', '/api/hubs', '/js/main.js']) {
    const response = await call(env, path, { cookie: false });
    assert.equal(response.status, 401);
    assert.doesNotMatch(await response.text(), /portal/);
  }
});

test('a wrong cookie or a wrong link does not open the copy', async () => {
  const env = fakeEnv({ '/index.html': 'portal' });
  const forged = await worker.fetch(new Request('https://x.dev/', { headers: { Cookie: `${COOKIE}=${KEY}` } }), env, ctx);
  assert.equal(forged.status, 401);
  const wrongLink = await call(env, '/open/not-the-key', { cookie: false });
  assert.equal(wrongLink.status, 404);
  assert.equal(wrongLink.headers.get('Set-Cookie'), null);
});

test('the personal link sets a hashed, HttpOnly cookie and redirects home', async () => {
  const response = await call(fakeEnv(), `/open/${KEY}`, { cookie: false });
  assert.equal(response.status, 303);
  assert.equal(response.headers.get('Location'), '/');
  const cookie = response.headers.get('Set-Cookie');
  assert.match(cookie, new RegExp(`^${COOKIE}=${await cookieToken(KEY)};`));
  assert.match(cookie, /HttpOnly/);
  assert.match(cookie, /Secure/);
  assert.ok(!cookie.includes(KEY), 'the cookie must not carry the key itself');
});

test('no key configured means nobody gets in', async () => {
  const env = fakeEnv({ '/index.html': 'portal' }, { OPENUA_ACCESS_KEY: '' });
  assert.equal((await call(env, '/open/', { cookie: false })).status, 404);
  assert.equal((await call(env, '/')).status, 401);
});

test('with the cookie the portal and its reads are served, with private headers', async () => {
  const env = fakeEnv({ '/index.html': 'portal', '/api/hubs.json': '[{"id":"finance"}]', '/api/sources/nbu-rates/preview.json': '{"kind":"cards"}' });
  const home = await call(env, '/');
  assert.equal(home.status, 200);
  assert.equal(await home.text(), 'portal');
  assert.equal(home.headers.get('Cache-Control'), 'private, no-cache');
  assert.equal(home.headers.get('X-Robots-Tag'), 'noindex, nofollow');
  assert.deepEqual(await (await call(env, '/api/hubs')).json(), [{ id: 'finance' }]);
  assert.deepEqual(await (await call(env, '/api/sources/nbu-rates/preview')).json(), { kind: 'cards' });
  assert.equal((await call(env, '/api/views/missing')).status, 404);
});

test('copilot data and lake-only endpoints stay closed', async () => {
  const env = fakeEnv({ '/_c/meta.json': '{}' });
  assert.equal((await call(env, '/_c/meta.json')).status, 404);
  for (const [path, method] of [['/api/query', 'POST'], ['/api/search?q=x', 'GET'], ['/mcp', 'POST'], ['/api/sources/x/fetch', 'POST']]) {
    const response = await call(env, path, { method, body: method === 'POST' ? '{}' : undefined });
    assert.equal(response.status, 501, path);
    assert.match((await response.json()).detail, /full OpenUA/);
  }
});

test('stats report the copilot state of this Worker', async () => {
  const files = { '/api/stats.json': '{"lake":{"sources_with_data":10},"snapshot_at":"2026-10-22T15:00:00Z"}' };
  const without = await (await call(fakeEnv(files), '/api/stats')).json();
  assert.equal(without.copilot.key_present, false);
  assert.equal(without.snapshot_at, '2026-10-22T15:00:00Z');
  const withKey = await (await call(fakeEnv(files, { ANTHROPIC_API_KEY: 'sk-test' }), '/api/stats')).json();
  assert.deepEqual(withKey.copilot, { enabled: true, key_present: true, model: 'claude-opus-5-5', allowed: true });
});

test('apiFile maps only known reads with safe ids', () => {
  assert.equal(apiFile('/api/stats'), '/api/stats.json');
  assert.equal(apiFile('/api/hubs/finance'), '/api/hubs/finance.json');
  assert.equal(apiFile('/api/views/exchange-rates'), '/api/views/exchange-rates.json');
  assert.equal(apiFile('/api/sources/nbu-exchange-rates'), '/api/sources/nbu-exchange-rates.json');
  assert.equal(apiFile('/api/sources/nbu-exchange-rates/preview'), '/api/sources/nbu-exchange-rates/preview.json');
  for (const bad of ['/api/sources/..%2F_c%2Fmeta', '/api/views/UPPER', '/api/hubs/a%zz', '/api/sources/x/records', '/api/tables', '/x/hubs']) {
    assert.equal(apiFile(bad), null, bad);
  }
});

test('chat requests are checked before any model call', async () => {
  assert.throws(() => validateChat({ message: '   ' }), /message/);
  assert.throws(() => validateChat({ message: 'x'.repeat(8001) }), /message/);
  assert.throws(() => validateChat({ message: 'hi', history: [{ role: 'system', content: 'x' }] }), /role/);
  assert.throws(() => validateChat({ message: 'hi', history: [{ role: 'user', content: 'x'.repeat(60_000) }] }), /too long/);
  assert.deepEqual(validateChat({ message: ' Курс? ', history: [{ role: 'user', content: '' }], lang: 'xx' }), { message: 'Курс?', history: [], lang: 'uk' });
  const env = fakeEnv({}, { ANTHROPIC_API_KEY: 'sk-test' });
  const bad = await call(env, '/api/copilot/chat', { method: 'POST', body: '{"message":""}' });
  assert.equal(bad.status, 400);
  const noKey = await call(fakeEnv(), '/api/copilot/chat', { method: 'POST', body: '{"message":"hi"}' });
  assert.equal(noKey.status, 503);
});

test('tool inputs are validated against their schema', () => {
  assert.equal(validateInput('list_views', {}), null);
  assert.equal(validateInput('list_sources', { q: 'долар' }), null);
  assert.match(validateInput('list_sources', { q: 5 }), /string/);
  assert.equal(validateInput('get_records', { source_id: 'nbu-rates', limit: 10 }), null);
  assert.match(validateInput('get_records', { source_id: 'nbu-rates', limit: 500 }), /limit/);
  assert.match(validateInput('describe_source', { source_id: '../_c/meta' }), /id/);
  assert.match(validateInput('read_view', {}), /required/);
  assert.match(validateInput('query_sql', { sql: 'select 1' }), /unknown tool/);
  assert.match(validateInput('list_views', null), /object/);
});

test('fallback turns echo only text before the boundary', () => {
  const content = [
    { type: 'thinking', thinking: '' }, { type: 'text', text: 'partial' }, { type: 'tool_use', id: 't1' },
    { type: 'fallback', from: { model: 'a' }, to: { model: 'b' } }, { type: 'text', text: 'rest' },
  ];
  assert.deepEqual(echoContent(content).map((b) => b.type), ['text', 'fallback', 'text']);
  const plain = [{ type: 'thinking' }, { type: 'tool_use' }];
  assert.equal(echoContent(plain), plain);
});

test('list_sources matches Cyrillic case-insensitively and filters by category', async () => {
  const lines = [
    { id: 'nbu-rates', name: 'NBU rates', name_uk: 'Курси НБУ', category: 'finance', _match: 'Національний банк' },
    { id: 'apk-corn', name: 'Corn FOB', name_uk: 'Кукурудза', category: 'agriculture', _match: 'АПК-Інформ' },
  ].map((l) => JSON.stringify(l)).join('\n');
  const snapshot = new Snapshot(fakeEnv({ '/_c/sources.ndjson': lines }), 'https://x.dev');
  const byText = JSON.parse(await snapshot.listSources('національний'));
  assert.deepEqual(byText.sources.map((s) => s.id), ['nbu-rates']);
  assert.equal(byText.sources[0]._match, undefined);
  const byCategory = JSON.parse(await snapshot.listSources('', 'agriculture'));
  assert.deepEqual(byCategory.sources.map((s) => s.id), ['apk-corn']);
});

test('get_records filters by needle and clips to the limit', async () => {
  const records = { source_id: 'x', records: [{ v: 'Долар' }, { v: 'євро' }, { v: 'долар США' }] };
  const snapshot = new Snapshot(fakeEnv({ '/_c/records/x.json': JSON.stringify(records) }), 'https://x.dev');
  const out = JSON.parse(await snapshot.records('x', 1, 'долар'));
  assert.equal(out.matched, 2);
  assert.deepEqual(out.records, [{ v: 'Долар' }]);
  await assert.rejects(snapshot.records('missing'), /unknown source/);
});

test('encoded, doubled or dotted paths cannot reach the copilot data', async () => {
  const env = fakeEnv({ '/_c/meta.json': '{"secret":1}' });
  for (const path of ['/_c/meta.json', '/%5Fc/meta.json', '//_c/meta.json', '/_c%2Fmeta.json', '/x/..%2F_c/meta.json', '/%2E/_c/meta.json', '/_C/meta.json', '/%zz/_c']) {
    const response = await call(env, path);
    assert.equal(response.status, 404, path);
    assert.doesNotMatch(await response.text(), /secret/, path);
  }
  assert.equal(isInternal('/js/main.js'), false);
  assert.equal(isInternal('/api/hubs'), false);
});

test('oversized or too-frequent copilot requests are refused before the model', async () => {
  const env = fakeEnv({}, { ANTHROPIC_API_KEY: 'sk-test' });
  const big = await call(env, '/api/copilot/chat', { method: 'POST', body: JSON.stringify({ message: 'x', pad: 'y'.repeat(300_000) }) });
  assert.equal(big.status, 413);
  const limited = fakeEnv({}, { ANTHROPIC_API_KEY: 'sk-test', COPILOT_LIMITER: { limit: async () => ({ success: false }) } });
  const response = await call(limited, '/api/copilot/chat', { method: 'POST', body: '{"message":"hi"}' });
  assert.equal(response.status, 429);
});

test('/api/docs is the static reference export.py wrote, not a blank Swagger page', async () => {
  const env = fakeEnv({ '/api/docs.html': '<!doctype html><title>OpenUA API</title>' });
  const response = await call(env, '/api/docs');
  assert.equal(response.status, 200);
  assert.match(response.headers.get('Content-Type'), /text\/html/);
  assert.match(await response.text(), /OpenUA API/);
  assert.equal((await call(fakeEnv(), '/api/docs')).status, 404); // a copy exported before the page existed
});

test('the browser may talk to the portal and to the four own-key services, nothing else', async () => {
  const response = await call(fakeEnv({ '/index.html': 'portal' }), '/');
  const policy = response.headers.get('Content-Security-Policy').split('; ');
  assert.equal(policy.find((p) => p.startsWith('connect-src')),
    "connect-src 'self' https://api.anthropic.com https://api.openai.com https://generativelanguage.googleapis.com https://openrouter.ai");
  assert.ok(policy.includes("script-src 'self'") && policy.includes("img-src 'self' data:") && policy.includes("default-src 'self'"));
});

test('Stop: when the reader closes the answer, the request to the model is closed too', async () => {
  const realFetch = globalThis.fetch;
  const encoder = new TextEncoder();
  let modelRequest = null;
  let sent = 0;
  globalThis.fetch = async (url, init) => {
    assert.match(String(url), /^https:\/\/api\.anthropic\.com\/v1\/messages/);
    modelRequest = init;
    const event = (data) => encoder.encode(`event: ${data.type}\ndata: ${JSON.stringify(data)}\n\n`);
    const body = new ReadableStream({
      start(controller) {
        init.signal?.addEventListener('abort', () => { try { controller.error(init.signal.reason); } catch (_) { /* closed */ } });
        controller.enqueue(event({ type: 'message_start', message: { id: 'm', type: 'message', role: 'assistant', model: 'm', content: [], stop_reason: null, usage: { input_tokens: 1, output_tokens: 1 } } }));
        controller.enqueue(event({ type: 'content_block_start', index: 0, content_block: { type: 'text', text: '' } }));
      },
      async pull(controller) { // an answer without an end
        await new Promise((resolve) => { setTimeout(resolve, 5); });
        if (init.signal?.aborted) return;
        sent += 1;
        controller.enqueue(event({ type: 'content_block_delta', index: 0, delta: { type: 'text_delta', text: 'word ' } }));
      },
    });
    return new Response(body, { status: 200, headers: { 'content-type': 'text/event-stream' } });
  };
  try {
    const files = { '/api/hubs.json': '[]', '/api/sources.json': '[]', '/api/stats.json': '{}', '/api/copilot-map.json': '{"map":""}' };
    const env = fakeEnv(files, { ANTHROPIC_API_KEY: 'test-not-a-key' });
    let finished = null;
    let done = null;
    const work = { waitUntil(promise) { finished = promise; } };
    const reader = chat(env, work, 'https://openua.example.dev', { message: 'Hi', history: [], lang: 'en' }, (said) => { done = said; }).getReader();
    let text = '';
    while (!text.includes('word')) text += new TextDecoder().decode((await reader.read()).value);
    await reader.cancel(); // what the browser's Stop button does to the request
    await finished;
    assert.equal(modelRequest.signal.aborted, true, 'the model is told to stop');
    assert.ok(done.totals.gone);
    const after = sent;
    await new Promise((resolve) => { setTimeout(resolve, 40); });
    assert.equal(sent, after, 'and writes nothing more');
  } finally {
    globalThis.fetch = realFetch;
  }
});
