// One lost request must not leave the page blank (web/js/api.js).
import assert from 'node:assert/strict';
import { mock, test } from 'node:test';

import { get } from '../../web/js/api.js';

const answer = (data) => new Response(JSON.stringify(data));

async function withFetch(fake, run) {
  const real = globalThis.fetch;
  globalThis.fetch = fake;
  mock.timers.enable({ apis: ['setTimeout'] });
  try { await run(); } finally { mock.timers.reset(); globalThis.fetch = real; }
}

test('a request that never answers is asked again, past the browser cache', async () => {
  const calls = [];
  await withFetch((path, init) => { calls.push(init.cache); return calls.length === 1 ? new Promise(() => {}) : Promise.resolve(answer({ n: 2 })); }, async () => {
    const waiting = get('/api/stalled');
    mock.timers.tick(4_000);
    assert.deepEqual(await waiting, { n: 2 });
    assert.deepEqual(calls, [undefined, 'no-store']);
  });
});

test('a normal answer is asked for once, and an error shows at once', async () => {
  let calls = 0;
  await withFetch(async (path) => { calls += 1; return path === '/api/good' ? answer({ n: 1 }) : new Response('', { status: 503 }); }, async () => {
    assert.deepEqual(await get('/api/good'), { n: 1 });
    await assert.rejects(get('/api/bad'), (error) => error.status === 503);
    mock.timers.tick(10_000);
    assert.equal(calls, 2);
  });
});
