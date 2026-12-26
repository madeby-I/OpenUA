// Regression tests for the security review of the Worker.
import assert from 'node:assert/strict';
import { test } from 'node:test';

import { cookieToken } from '../src/gate.js';
import { guestLogger, reserveGuestQuestion } from '../src/guest.js';
import worker from '../src/worker.js';
import { FakeD1 } from './fake-d1.js';

const NOW = Date.parse('2026-12-24T10:00:00Z');
const body = { message: 'q', history: [], lang: 'en' };

test('a guest who leaves mid-answer is still charged the reservation', async () => {
  const env = { DB: new FakeD1() };
  const { id } = await reserveGuestQuestion(env, 'g1', body, NOW);
  await guestLogger(env, id)({ error: 'reader left', totals: { gone: true, input_tokens: 0, output_tokens: 0, rounds: 0 }, ms: 1 });
  const [row] = env.DB.rows('SELECT * FROM copilot');
  assert.deepEqual([row.input_tokens, row.output_tokens], [25_000, 2_500]);
});

test('leaving after some rounds adds the unfinished call to what was counted', async () => {
  const env = { DB: new FakeD1() };
  const { id } = await reserveGuestQuestion(env, 'g1', body, NOW);
  await guestLogger(env, id)({ totals: { gone: true, input_tokens: 40_000, output_tokens: 100, rounds: 2 }, ms: 1 });
  assert.equal(env.DB.rows('SELECT * FROM copilot')[0].input_tokens, 65_000);
});

test('another site cannot spend the owner\'s questions either', async () => {
  const env = { OPENUA_ACCESS_KEY: 'k', ANTHROPIC_API_KEY: 'fake', ASSETS: { fetch: async () => new Response('{}') } };
  const request = new Request('https://x.dev/api/copilot/chat', {
    method: 'POST',
    headers: { Cookie: `ou_access=${await cookieToken('k')}`, Origin: 'https://other.x.dev', 'Sec-Fetch-Site': 'same-site' },
    body: JSON.stringify(body),
  });
  assert.equal((await worker.fetch(request, env, { waitUntil() {} })).status, 403);
});
