// The copilot for public guests: limits are enforced in D1 before the model runs, guests are known
// only by a salted daily hash of their address, and their questions are never stored.
import assert from 'node:assert/strict';
import { test } from 'node:test';

import { purgeOld } from '../src/analytics.js';
import { guestKey, guestLimits, guestLogger, prepareGuestChat, reserveGuestQuestion } from '../src/guest.js';
import worker from '../src/worker.js';
import { FakeD1 } from './fake-d1.js';

const NOW = Date.parse('2026-12-24T10:00:00Z');
const ask = (ip) => new Request('https://x.dev/api/copilot/chat', { method: 'POST', headers: { 'CF-Connecting-IP': ip } });
const body = { message: 'Скільки коштує долар?', history: [], lang: 'uk' };

test('a guest is a salted daily hash: stable within a day, never the address, unlinkable across days', async () => {
  const env = { OPENUA_ACCESS_KEY: 'secret' };
  const a = await guestKey(env, ask('203.0.113.7'), NOW);
  assert.equal(a, await guestKey(env, ask('203.0.113.7'), NOW + 3_600_000));
  assert.notEqual(a, await guestKey(env, ask('203.0.113.8'), NOW));
  assert.notEqual(a, await guestKey(env, ask('203.0.113.7'), NOW + 86_400_000));
  assert.notEqual(a, await guestKey({ OPENUA_ACCESS_KEY: 'other' }, ask('203.0.113.7'), NOW));
  assert.match(a, /^[0-9a-f]{32}$/);
  assert.doesNotMatch(a, /203/);
});

test('limits come from the vars, with safe defaults for missing or broken values', () => {
  assert.deepEqual(guestLimits({}), { guest: 5, site: 60, usd: 3 });
  assert.deepEqual(guestLimits({ COPILOT_GUEST_DAILY: '2', COPILOT_SITE_DAILY: '10', COPILOT_SITE_DAILY_USD: '0.5' }), { guest: 2, site: 10, usd: 0.5 });
  assert.deepEqual(guestLimits({ COPILOT_GUEST_DAILY: 'lots', COPILOT_SITE_DAILY: '-1', COPILOT_SITE_DAILY_USD: '' }), { guest: 5, site: 60, usd: 3 });
  assert.deepEqual(guestLimits({ COPILOT_GUEST_DAILY: '0' }), { guest: 0, site: 60, usd: 3 });
});

test('each guest gets COPILOT_GUEST_DAILY questions a day', async () => {
  const env = { DB: new FakeD1() };
  for (let i = 0; i < 5; i += 1) assert.ok((await reserveGuestQuestion(env, 'g1', body, NOW)).id, `question ${i + 1}`);
  assert.deepEqual(await reserveGuestQuestion(env, 'g1', body, NOW), { limited: 'guest' });
  assert.ok((await reserveGuestQuestion(env, 'g2', body, NOW)).id, 'another guest is not affected');
  assert.ok((await reserveGuestQuestion(env, 'g1', body, NOW + 86_400_000)).id, 'a new Kyiv day starts afresh');
});

test('the whole site stops at COPILOT_SITE_DAILY guest questions', async () => {
  const env = { DB: new FakeD1(), COPILOT_SITE_DAILY: '3' };
  for (const g of ['a', 'b', 'c']) assert.ok((await reserveGuestQuestion(env, g, body, NOW)).id);
  assert.deepEqual(await reserveGuestQuestion(env, 'd', body, NOW), { limited: 'site' });
  assert.deepEqual(await reserveGuestQuestion(env, 'a', body, NOW), { limited: 'site' });
});

test('limits hold under parallel questions (one atomic statement per reservation)', async () => {
  const env = { DB: new FakeD1() };
  const results = await Promise.all(Array.from({ length: 12 }, () => reserveGuestQuestion(env, 'g1', body, NOW)));
  assert.equal(results.filter((r) => r.id).length, 5);
});

test('a guest limit of 0 turns the copilot off for guests', async () => {
  assert.deepEqual(await reserveGuestQuestion({ DB: new FakeD1(), COPILOT_GUEST_DAILY: '0' }, 'g1', body, NOW), { limited: 'guest' });
});

test('the cost breaker stops guests for the day once their logged cost passes the limit', async () => {
  const env = { DB: new FakeD1(), OPENUA_MODEL: 'claude-opus-5-5', COPILOT_SITE_DAILY_USD: '1' };
  const first = await reserveGuestQuestion(env, 'g1', body, NOW);
  // 200k uncached input tokens on claude-opus-5-5 = $0.80; a second such question passes $1.
  await guestLogger(env, first.id)({ totals: { model: 'claude-opus-5-5', input_tokens: 200_000, output_tokens: 0 }, ms: 10 });
  const second = await reserveGuestQuestion(env, 'g2', body, NOW);
  assert.ok(second.id, 'still under $1');
  await guestLogger(env, second.id)({ totals: { model: 'claude-opus-5-5', input_tokens: 200_000, output_tokens: 0 }, ms: 10 });
  assert.deepEqual(await reserveGuestQuestion(env, 'g3', body, NOW), { limited: 'site' });
  // the owner's and testers' spending never stops guests (and guests never stop them)
  const other = { DB: new FakeD1(), COPILOT_SITE_DAILY_USD: '1' };
  other.DB.prepare("INSERT INTO copilot (ts, user_id, question, model, input_tokens) VALUES (?, 'owner', 'q', 'claude-opus-5-5', 900000)").bind(new Date(NOW).toISOString()).run();
  assert.ok((await reserveGuestQuestion(other, 'g1', body, NOW)).id);
});

test('a guest row keeps only what the cost log needs: no question, answer, tools, sources or ids', async () => {
  const env = { DB: new FakeD1() };
  const { id } = await reserveGuestQuestion(env, 'g1', { ...body, history: [{ role: 'user', content: 'x' }] }, NOW);
  await guestLogger(env, id)({
    answer: 'Долар — 41,2 ₴', tools: [{ name: 'read_view', input: { view_id: 'exchange-rates' } }], sources: [{ id: 'nbu', name: 'НБУ' }],
    error: null, totals: { model: 'claude-opus-5-5', input_tokens: 10, output_tokens: 20, cache_read: 30, cache_write: 40, rounds: 2 }, ms: 1234,
  });
  const [row] = env.DB.rows('SELECT * FROM copilot');
  assert.equal(row.user_id, 'guest');
  assert.equal(row.session_id, null);
  assert.equal(row.question, '');
  assert.equal(row.answer, null);
  assert.equal(row.tools, '[]');
  assert.equal(row.sources, '[]');
  assert.deepEqual([row.input_tokens, row.output_tokens, row.cache_read, row.cache_write, row.rounds, row.ms], [10, 20, 30, 40, 2, 1234]);
  const quota = env.DB.rows('SELECT * FROM guest_quota');
  assert.deepEqual(quota, [{ day: '2026-12-24', guest: 'g1', questions: 1 }]);
});

test('guest hashes are deleted by the daily clean-up once their day is over', async () => {
  const env = { DB: new FakeD1() };
  await reserveGuestQuestion(env, 'old', body, NOW - 86_400_000);
  await reserveGuestQuestion(env, 'new', body, NOW);
  await purgeOld(env, NOW);
  assert.deepEqual(env.DB.rows('SELECT guest FROM guest_quota'), [{ guest: 'new' }]);
});

test('guests may ask at most 1,000 characters; long chats are trimmed to the last few turns', () => {
  assert.throws(() => prepareGuestChat({ ...body, message: 'x'.repeat(1001) }), (e) => e.code === 'long');
  const history = Array.from({ length: 12 }, (_, i) => ({ role: i % 2 ? 'assistant' : 'user', content: `turn ${i} ${'y'.repeat(900)}` }));
  const out = prepareGuestChat({ ...body, history });
  assert.ok(out.history.length <= 6);
  assert.ok(out.history.reduce((n, m) => n + m.content.length, 0) <= 6000);
  assert.equal(out.history.at(-1).content, history.at(-1).content, 'keeps the most recent turns');
  assert.equal(out.history[0].role, 'user', 'a trimmed chat still starts with a question');
});

// ------------------------------------------------------------------ through the Worker
const files = { '/index.html': '<html><head></head><body></body></html>' };
const assets = { async fetch() { return new Response('Not found', { status: 404 }); } };
const publicEnv = (extra = {}) => ({ OPENUA_ACCESS_KEY: 'k', PUBLIC_DEMO: '1', ANTHROPIC_API_KEY: 'sk-test', DB: new FakeD1(), ASSETS: assets, files, ...extra });
const post = (env, payload, ip = '198.51.100.1') => worker.fetch(new Request('https://x.dev/api/copilot/chat', {
  method: 'POST', headers: { 'Content-Type': 'application/json', 'CF-Connecting-IP': ip }, body: JSON.stringify(payload),
}), env, { waitUntil() {} });

test('a too-long guest question is refused with a friendly message in both languages', async () => {
  const response = await post(publicEnv(), { message: 'x'.repeat(1001), lang: 'en' });
  assert.equal(response.status, 400);
  const data = await response.json();
  assert.match(data.message.en, /1,000 characters/);
  assert.match(data.message.uk, /1 000 символів/);
  const huge = await post(publicEnv(), { message: 'x'.repeat(9000) });
  assert.equal(huge.status, 400);
  assert.ok((await huge.json()).message, 'over the general cap too: still the friendly message');
});

test('a used-up guest gets a friendly message that the rest of the site keeps working', async () => {
  const env = publicEnv({ COPILOT_GUEST_DAILY: '0' });
  const response = await post(env, { message: 'Курс долара?', lang: 'uk' });
  assert.equal(response.status, 429);
  const data = await response.json();
  assert.match(data.message.uk, /Решта сайту працює/);
  assert.match(data.message.en, /rest of the site/);
  assert.equal(env.DB.rows('SELECT count(*) AS n FROM copilot')[0].n, 0, 'nothing logged for a refused question');
});

test('when all guests have used the day up, the message says so (not "you")', async () => {
  const env = publicEnv({ COPILOT_SITE_DAILY: '0' });
  const data = await (await post(env, { message: 'Курс долара?', lang: 'uk' })).json();
  assert.match(data.message.en, /all the questions it can today/);
});

test('without a database guests are refused (limits could not be enforced)', async () => {
  const response = await post(publicEnv({ DB: undefined }), { message: 'Курс?' });
  assert.equal(response.status, 503);
  assert.ok((await response.json()).message.uk);
});

test('the per-minute limiter counts each guest separately, not all guests as one', async () => {
  const keys = [];
  const env = publicEnv({ COPILOT_GUEST_DAILY: '0', COPILOT_LIMITER: { limit: async ({ key }) => { keys.push(key); return { success: true }; } } });
  await post(env, { message: 'a' }, '198.51.100.1');
  await post(env, { message: 'a' }, '198.51.100.2');
  assert.equal(keys.length, 2);
  assert.notEqual(keys[0], keys[1]);
  assert.ok(keys.every((k) => k.startsWith('g:') && !k.includes('198.51')));
});

// ------------------------------------------------------------------ review fixes
import { addressBlock } from '../src/guest.js';
import { kyivDayStart } from '../src/kyiv.js';

test('a question whose answer never gets logged still counts toward the cost breaker', async () => {
  const env = { DB: new FakeD1(), OPENUA_MODEL: 'claude-opus-5-5', COPILOT_SITE_DAILY_USD: '0.3' };
  // two reservations whose logger never runs (isolate gone): each is held at a pessimistic estimate
  assert.ok((await reserveGuestQuestion(env, 'a', body, NOW)).id);
  assert.ok((await reserveGuestQuestion(env, 'b', body, NOW)).id);
  assert.deepEqual(await reserveGuestQuestion(env, 'c', body, NOW), { limited: 'site' });
});

test('IPv6 guests are one guest per /64 network, IPv4 per address', () => {
  assert.equal(addressBlock('2001:db8:1:2:aaaa:bbbb:cccc:dddd'), addressBlock('2001:db8:1:2::1'));
  assert.notEqual(addressBlock('2001:db8:1:2::1'), addressBlock('2001:db8:1:3::1'));
  assert.equal(addressBlock('2001:DB8:0001:0002::'), '2001:db8:1:2');
  assert.equal(addressBlock('::ffff:198.51.100.7'), '198.51.100.7');
  assert.equal(addressBlock('198.51.100.7'), '198.51.100.7');
});

test('another site cannot spend guests\' questions (cross-site POST refused)', async () => {
  const env = publicEnv();
  const response = await worker.fetch(new Request('https://x.dev/api/copilot/chat', {
    method: 'POST', headers: { 'Content-Type': 'text/plain', Origin: 'https://evil.example', 'Sec-Fetch-Site': 'cross-site' }, body: '{"message":"hi"}',
  }), env, { waitUntil() {} });
  assert.equal(response.status, 403);
  assert.equal(env.DB.rows('SELECT count(*) AS n FROM guest_quota')[0].n, 0);
});

test('if the cost-log row cannot be written, the guest gets the question back', async () => {
  const db = new FakeD1();
  const failing = { prepare: (sql) => (/INSERT INTO copilot/.test(sql) ? { bind: () => ({ run: async () => { throw new Error('D1 down'); } }) } : db.prepare(sql)) };
  await assert.rejects(reserveGuestQuestion({ DB: failing }, 'g1', body, NOW), /D1 down/);
  assert.equal(db.rows('SELECT questions FROM guest_quota')[0].questions, 0);
});

test('the Kyiv day starts at Kyiv midnight on the clock-change days too', () => {
  // 2026-10-25: clocks go back at 04:00 (UTC+3 -> UTC+2); the day began at 00:00 UTC+3 = 21:00 UTC.
  assert.equal(kyivDayStart(Date.parse('2026-10-25T12:00:00Z')), '2026-10-24T21:00:00.000Z');
  // 2026-03-29: clocks go forward at 03:00 (UTC+2 -> UTC+3); the day began at 00:00 UTC+2 = 22:00 UTC.
  assert.equal(kyivDayStart(Date.parse('2026-03-29T12:00:00Z')), '2026-03-28T22:00:00.000Z');
});
