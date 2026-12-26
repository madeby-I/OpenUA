import assert from 'node:assert/strict';
import { test } from 'node:test';

import { DAILY_BATCHES, DAILY_QUESTIONS, SITE_DAILY_BATCHES, cleanBatch, purgeOld, questionLogger, reserveQuestion } from '../src/analytics.js';
import { COOKIE, cookieToken } from '../src/gate.js';
import worker from '../src/worker.js';
import { FakeD1 } from './fake-d1.js';

const KEY = 'owner-key-for-tests-0123456789';
const ORIGIN = 'https://openua.example.dev';
const ctx = { waitUntil() {} };

function env(db = new FakeD1(), extra = {}) {
  return {
    OPENUA_ACCESS_KEY: KEY,
    OPENUA_MODEL: 'claude-opus-5-5',
    DB: db,
    ASSETS: { async fetch() { return new Response('<html><body>portal</body></html>', { headers: { 'Content-Type': 'text/html' } }); } },
    ...extra,
  };
}

async function ownerCookie() {
  return `${COOKIE}=${await cookieToken(KEY)}`;
}

function call(e, path, { cookie, method = 'GET', body, origin } = {}) {
  const headers = new Headers();
  if (cookie) headers.set('Cookie', cookie);
  if (origin) headers.set('Origin', origin);
  return worker.fetch(new Request(`${ORIGIN}${path}`, { method, headers, body }), e, ctx);
}

async function createTester(e, name = 'Олена') {
  const response = await call(e, '/admin/api/invites', { cookie: await ownerCookie(), method: 'POST', origin: ORIGIN, body: JSON.stringify({ name, note: 'бухгалтерка' }) });
  assert.equal(response.status, 201);
  const invite = await response.json();
  const opened = await call(e, new URL(invite.link).pathname);
  assert.equal(opened.status, 303);
  const cookie = opened.headers.get('Set-Cookie').split(';')[0];
  return { invite, cookie };
}

const batch = (sid, extra = {}) => JSON.stringify({
  v: 1, sid, meta: { device: 'desktop', vw: 1440, vh: 900, lang: 'uk', blang: 'en-US', tz: 'America/Los_Angeles', ref: '' },
  events: [
    { t: Date.now(), type: 'pageview', route: '/v/exchange-rates', label: 'Курси валют', data: { query: '' } },
    { t: Date.now(), type: 'click', route: '/v/exchange-rates', label: 'Показати всі', target: 'button.more', x: 40.5, y: 900, data: { interactive: true, fixed: false } },
    { t: Date.now(), type: 'click', route: '/v/exchange-rates', label: '44,86 ₴', target: 'p.stat__value', x: 10, y: 300, data: { interactive: false } },
    { t: Date.now(), type: 'search', route: '/', label: 'долар', value: 5 },
    { t: Date.now(), type: 'not-a-type', label: 'dropped' },
  ],
  heat: [
    { route: '/v/exchange-rates', device: 'desktop', kind: 'move', page_h: 2400, cells: [[40, 90, 3], [41, 90, 2], [500, 1, 1]] },
    { route: '/ask?q=hello', device: 'desktop', kind: 'move', page_h: 900, cells: [[1, 1, 1]] },
  ],
  ...extra,
});

test('the owner makes a named invite; the tester gets in with it, but not into the dashboard', async () => {
  const e = env();
  const { invite, cookie } = await createTester(e);
  assert.match(invite.link, /^https:\/\/openua\.example\.dev\/open\/[A-Za-z0-9_-]{40,}$/);
  assert.match(cookie, new RegExp(`^${COOKIE}=i\\.${invite.id}\\.[0-9a-f]{64}$`));
  assert.equal((await call(e, '/', { cookie })).status, 200);
  assert.equal((await call(e, '/admin/', { cookie })).status, 404);
  assert.equal((await call(e, '/admin/api/overview', { cookie })).status, 404);
  assert.equal((await call(e, '/%61dmin/api/users', { cookie })).status, 404);
  const users = await (await call(e, '/admin/api/users', { cookie: await ownerCookie() })).json();
  assert.equal(users[0].name, 'Олена');
  assert.ok(users[0].first_seen_at);
  assert.equal(e.DB.rows('SELECT * FROM invites')[0].token_hash.length, 64, 'only a hash of the token is stored');
});

test("the dashboard's pages may talk to this site only; the portal also to the four own-key services", async () => {
  const cookie = await ownerCookie();
  const connect = async (path) => (await call(env(), path, { cookie })).headers.get('Content-Security-Policy').split('; ').find((rule) => rule.startsWith('connect-src'));
  for (const path of ['/admin', '/admin/', '/admin/admin.js', '/admin/api/users', '/%61dmin/', '//ADMIN/']) assert.equal(await connect(path), "connect-src 'self'", path);
  assert.match(await connect('/'), /^connect-src 'self' https:\/\/api\.anthropic\.com /);
  const rest = async (path) => (await call(env(), path, { cookie })).headers.get('Content-Security-Policy').split('; ').filter((rule) => !rule.startsWith('connect-src'));
  assert.deepEqual(await rest('/admin/'), await rest('/'), 'every other rule is the same');
});

test('forged, revoked or unknown invites stay locked out', async () => {
  const e = env();
  const { invite, cookie } = await createTester(e);
  const forged = cookie.replace(/\.[0-9a-f]{64}$/, `.${'0'.repeat(64)}`);
  assert.equal((await call(e, '/', { cookie: forged })).status, 401);
  assert.equal((await call(e, '/open/AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA')).status, 404);
  const revoke = await call(e, `/admin/api/invites/${invite.id}/revoke`, { cookie: await ownerCookie(), method: 'POST', origin: ORIGIN });
  assert.equal(revoke.status, 200);
  assert.equal((await call(e, '/', { cookie })).status, 401);
  assert.equal((await call(e, new URL(invite.link).pathname)).status, 404, 'a revoked link no longer opens');
});

test('dashboard writes refuse cross-origin requests', async () => {
  const e = env();
  const response = await call(e, '/admin/api/invites', { cookie: await ownerCookie(), method: 'POST', origin: 'https://evil.example', body: '{"name":"x"}' });
  assert.equal(response.status, 403);
  assert.equal(e.DB.rows('SELECT * FROM invites').length, 0);
});

test('a tester batch is stored: events, heat and the session, junk dropped', async () => {
  const e = env();
  const { invite, cookie } = await createTester(e);
  const response = await call(e, '/t/e', { cookie, method: 'POST', body: batch('s_abcdefgh1234') });
  assert.equal(response.status, 204);
  const [row, ...more] = e.DB.rows('SELECT * FROM batches');
  assert.equal(more.length, 0, 'one row per batch, not one per event');
  assert.equal(row.user_id, invite.id);
  assert.equal(row.session_id, 's_abcdefgh1234');
  assert.deepEqual(JSON.parse(row.events).map((r) => r.type), ['pageview', 'click', 'click', 'search']);
  const heat = JSON.parse(row.heat);
  assert.equal(heat.length, 1, 'heat for a made-up route (/ask?q=…) is dropped');
  assert.deepEqual(heat[0].cells, [[40, 90, 3], [41, 90, 2], [99, 1, 1]], 'x is clamped to the column');
  const [session] = e.DB.rows('SELECT * FROM sessions');
  assert.equal(session.user_id, invite.id);
  assert.equal(session.events, 4);
  assert.ok(e.DB.rows('SELECT last_seen_at FROM invites')[0].last_seen_at);
});

test("one tester cannot write into another tester's session", async () => {
  const e = env();
  const a = await createTester(e, 'A');
  const b = await createTester(e, 'B');
  assert.equal((await call(e, '/t/e', { cookie: a.cookie, method: 'POST', body: batch('s_shared000001') })).status, 204);
  assert.equal((await call(e, '/t/e', { cookie: b.cookie, method: 'POST', body: batch('s_shared000001') })).status, 409);
  assert.equal(e.DB.rows('SELECT * FROM batches WHERE user_id = ?', b.invite.id).length, 0);
});

test('bad batches are refused, oversized ones too', async () => {
  const e = env();
  const { cookie } = await createTester(e);
  assert.equal((await call(e, '/t/e', { cookie, method: 'POST', body: '{"sid":"nope"}' })).status, 400);
  assert.equal((await call(e, '/t/e', { cookie, method: 'POST', body: 'x'.repeat(130_000) })).status, 413);
  assert.equal((await call(e, '/t/e', { cookie, method: 'GET' })).status, 405);
  assert.equal((await call(e, '/t/e', { method: 'POST', body: batch('s_abcdefgh1234') })).status, 401, 'no cookie, no write');
});

test('cleanBatch clamps time and truncates text', () => {
  const now = Date.parse('2026-10-22T12:00:00Z');
  const out = cleanBatch({
    sid: 's_abcdefgh1234',
    events: [{ t: 0, type: 'click', route: '/ask?q=send-this', label: 'x'.repeat(500), x: 1e9, data: { big: 'y'.repeat(3000) } }],
    heat: [{ route: '/v/x', device: 'desktop', kind: 'click', cells: [[1, 1, 99999]] }],
  }, now);
  assert.equal(out.events[0].ts, '2026-10-22T12:00:00.000Z');
  assert.equal(out.events[0].label.length, 160);
  assert.equal(out.events[0].x, 1000);
  assert.equal(out.events[0].route, null, 'only real portal routes are kept');
  assert.equal(out.events[0].data, null, 'oversized extras are dropped');
  assert.deepEqual(out.heat[0].cells, [[1, 1, 100]], 'one cell weighs at most 100');
});

test('overview counts testers and hides the owner unless asked', async () => {
  const e = env();
  const { cookie } = await createTester(e);
  await call(e, '/t/e', { cookie, method: 'POST', body: batch('s_tester000001') });
  await call(e, '/t/e', { cookie: await ownerCookie(), method: 'POST', body: batch('s_owner0000001') });
  const plain = await (await call(e, '/admin/api/overview?days=7', { cookie: await ownerCookie() })).json();
  assert.equal(plain.users, 1);
  assert.equal(plain.pageviews, 1);
  assert.deepEqual(plain.top_clicks.map((c) => c.label), ['Показати всі']);
  assert.deepEqual(plain.dead_clicks.map((c) => c.label), ['44,86 ₴']);
  assert.deepEqual(plain.searches, [{ query: 'долар', count: 1, results: 5 }]);
  const withMe = await (await call(e, '/admin/api/overview?days=7&owner=1', { cookie: await ownerCookie() })).json();
  assert.equal(withMe.users, 2);
});

test('heatmap sums cells across sessions', async () => {
  const e = env();
  const { cookie } = await createTester(e);
  await call(e, '/t/e', { cookie, method: 'POST', body: batch('s_heat00000001') });
  await call(e, '/t/e', { cookie, method: 'POST', body: batch('s_heat00000002') });
  const routes = await (await call(e, '/admin/api/heat-routes', { cookie: await ownerCookie() })).json();
  assert.deepEqual(routes, [{ route: '/v/exchange-rates', device: 'desktop', kind: 'move', samples: 2, sessions: 2 }]);
  const map = await (await call(e, '/admin/api/heatmap?route=%2Fv%2Fexchange-rates&device=desktop&kind=move', { cookie: await ownerCookie() })).json();
  assert.equal(map.sessions, 2);
  assert.equal(map.max, 6);
  assert.equal(map.page_h, 2400);
  assert.deepEqual(map.cells.find(([x, y]) => x === 40 && y === 90), [40, 90, 6]);
});

test('copilot conversations are logged with cost, and testers are capped per day', async () => {
  const e = env(new FakeD1(), { ANTHROPIC_API_KEY: 'sk-test' });
  const { invite, cookie } = await createTester(e);
  const slot = await reserveQuestion(e, { kind: 'tester', id: invite.id }, 's_abcdefgh1234', { message: 'Скільки коштує долар?', history: [], lang: 'uk' }, false);
  assert.ok(slot.id);
  await questionLogger(e, slot.id, false)({ answer: 'Офіційний курс — 45,05 ₴.', tools: [{ name: 'read_view', input: { view_id: 'exchange-rates' } }], sources: [{ id: 'nbu', name: 'НБУ' }], error: null,
    totals: { model: 'claude-opus-5-5', input_tokens: 1000, output_tokens: 200, cache_read: 50000, cache_write: 0, rounds: 2 }, ms: 4200 });
  const [row] = await (await call(e, '/admin/api/copilot', { cookie: await ownerCookie() })).json();
  assert.equal(row.name, 'Олена');
  assert.equal(row.question, 'Скільки коштує долар?');
  assert.equal(row.tools[0].name, 'read_view');
  assert.equal(row.cost_usd, (1000 * 4 + 200 * 20 + 50000 * 0.2) / 1e6);
  for (let i = 1; i < DAILY_QUESTIONS; i += 1) {
    e.DB.db.prepare("INSERT INTO copilot (ts, user_id, question) VALUES (?, ?, 'q')").run(new Date().toISOString(), invite.id);
  }
  const capped = await call(e, '/api/copilot/chat', { cookie, method: 'POST', body: '{"message":"ще одне?"}' });
  assert.equal(capped.status, 429);
});

test('session timeline returns events and copilot turns in order', async () => {
  const e = env();
  const { invite, cookie } = await createTester(e);
  await call(e, '/t/e', { cookie, method: 'POST', body: batch('s_timeline0001') });
  const slot = await reserveQuestion(e, { kind: 'tester', id: invite.id }, 's_timeline0001', { message: 'Курс?', history: [], lang: 'uk' }, false);
  await questionLogger(e, slot.id, false)({ answer: '45,05 ₴', tools: [], sources: [], error: null, totals: {}, ms: 1000 });
  const detail = await (await call(e, '/admin/api/sessions/s_timeline0001', { cookie: await ownerCookie() })).json();
  assert.equal(detail.session.name, 'Олена');
  assert.equal(detail.events.length, 4);
  assert.equal(detail.events[1].data.interactive, true);
  assert.equal(detail.copilot[0].answer, '45,05 ₴');
  assert.equal((await call(e, '/admin/api/sessions/..%2F..', { cookie: await ownerCookie() })).status, 404);
});

test('the portal page carries no cache validator, so each visitor gets their own version', async () => {
  const e = env(new FakeD1(), {
    ASSETS: { async fetch() { return new Response('<html><body>portal</body></html>', { headers: { 'Content-Type': 'text/html', ETag: '"abc"' } }); } },
  });
  const response = await call(e, '/', { cookie: await ownerCookie() });
  assert.equal(response.status, 200);
  assert.equal(response.headers.get('ETag'), null);
});

test('a tab over its daily budget is refused without writing anything', async () => {
  const e = env();
  const { invite, cookie } = await createTester(e);
  e.DB.db.prepare('INSERT INTO quota (user_id, day, batches) VALUES (?, ?, ?)').run(invite.id, new Date().toISOString().slice(0, 10), DAILY_BATCHES);
  const response = await call(e, '/t/e', { cookie, method: 'POST', body: batch('s_budget000001') });
  assert.equal(response.status, 429);
  assert.equal(e.DB.rows('SELECT * FROM batches').length, 0);
  assert.equal(e.DB.rows('SELECT * FROM sessions').length, 0);
});

test("a tester who chose \"Don't record me\" is not recorded, and their questions keep no text", async () => {
  const e = env();
  const { invite, cookie } = await createTester(e);
  const response = await call(e, '/t/e', { cookie: `${cookie}; ou_optout=1`, method: 'POST', body: batch('s_optout000001') });
  assert.equal(response.status, 204);
  assert.equal(e.DB.rows('SELECT * FROM batches').length, 0);
  const slot = await reserveQuestion(e, { kind: 'tester', id: invite.id }, null, { message: 'приватне питання', history: [], lang: 'uk' }, true);
  await questionLogger(e, slot.id, true)({ answer: 'приватна відповідь', tools: [{ name: 'x' }], sources: [], error: null, totals: { model: 'claude-opus-5-5' }, ms: 5 });
  const [row] = e.DB.rows('SELECT question, answer, tools FROM copilot');
  assert.doesNotMatch(row.question, /приватне/);
  assert.equal(row.answer, null);
  assert.equal(row.tools, '[]');
});

test('parallel questions cannot slip past the daily cap', async () => {
  const e = env();
  const { invite } = await createTester(e);
  const who = { kind: 'tester', id: invite.id };
  const body = { message: 'q', history: [], lang: 'uk' };
  const results = await Promise.all(Array.from({ length: DAILY_QUESTIONS + 15 }, () => reserveQuestion(e, who, null, body, false)));
  assert.equal(results.filter((r) => r.id).length, DAILY_QUESTIONS);
  assert.equal(results.filter((r) => r.limited).length, 15);
});

test("a question's session must belong to the asker", async () => {
  const e = env();
  const a = await createTester(e, 'A');
  const b = await createTester(e, 'B');
  await call(e, '/t/e', { cookie: a.cookie, method: 'POST', body: batch('s_aaaaaaaa0001') });
  await reserveQuestion(e, { kind: 'tester', id: b.invite.id }, 's_aaaaaaaa0001', { message: 'q', history: [], lang: 'uk' }, false);
  assert.equal(e.DB.rows('SELECT session_id FROM copilot')[0].session_id, null);
});

test("opening a tester's invite in the owner's browser keeps the owner signed in", async () => {
  const e = env();
  const response = await call(e, '/admin/api/invites', { cookie: await ownerCookie(), method: 'POST', origin: ORIGIN, body: '{"name":"Тарас"}' });
  const { link } = await response.json();
  const opened = await call(e, new URL(link).pathname, { cookie: await ownerCookie() });
  assert.equal(opened.status, 409);
  assert.equal(opened.headers.get('Set-Cookie'), null);
  assert.match(await opened.text(), /private \(incognito\) window/);
});

test('the daily clean-up drops data older than 180 days', async () => {
  const e = env();
  const old = '2026-01-01T00:00:00.000Z';
  e.DB.db.prepare("INSERT INTO batches (ts, user_id, session_id, n, events) VALUES (?, 'x', 's_old00000001', 0, '[]')").run(old);
  e.DB.db.prepare("INSERT INTO batches (ts, user_id, session_id, n, events) VALUES (?, 'x', 's_new00000001', 0, '[]')").run(new Date().toISOString());
  e.DB.db.prepare("INSERT INTO copilot (ts, user_id, question) VALUES (?, 'x', 'old')").run(old);
  await purgeOld(e, Date.parse('2026-10-22T00:00:00Z'));
  assert.deepEqual(e.DB.rows('SELECT session_id FROM batches').map((r) => r.session_id), ['s_new00000001']);
  assert.equal(e.DB.rows('SELECT * FROM copilot').length, 0);
});

test('the whole site stops writing at its daily cap (the D1 quota is shared across projects)', async () => {
  const e = env();
  const { cookie } = await createTester(e);
  e.DB.db.prepare('INSERT INTO quota (user_id, day, batches) VALUES (?, ?, ?)').run('someone-else', new Date().toISOString().slice(0, 10), SITE_DAILY_BATCHES);
  const response = await call(e, '/t/e', { cookie, method: 'POST', body: batch('s_sitecap00001') });
  assert.equal(response.status, 429);
  assert.equal(e.DB.rows('SELECT * FROM batches').length, 0);
});
