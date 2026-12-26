// publish.sh with its automatic undo, against a pretend wrangler and a local web server whose answers follow
// the version the pretend wrangler made live. Nothing here reaches Cloudflare; no key is real.
import assert from 'node:assert/strict';
import { execFile, spawn } from 'node:child_process';
import { copyFileSync, existsSync, mkdirSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from 'node:fs';
import { createServer } from 'node:http';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { after, before, beforeEach, test } from 'node:test';
import { fileURLToPath } from 'node:url';

import { assetsOf, fontsOf, liveVersion, look, modulesOf, newProblems, publicUrl, stripJsonc, watch } from '../site-check.mjs';

const HERE = fileURLToPath(new URL('..', import.meta.url));
const AUTHOR = 'someone@example.com';
const FIRST = '00000000-0000-4000-8000-000000000001';

// The pretend wrangler: versions in state.json, every call in calls.jsonl (never what came on stdin).
const WRANGLER = `
import { appendFileSync, fstatSync, readFileSync, writeFileSync } from 'node:fs';
import { randomUUID } from 'node:crypto';
const file = process.env.FAKE_STATE;
const state = JSON.parse(readFileSync(file, 'utf8'));
const args = process.argv.slice(2);
appendFileSync(process.env.FAKE_CALLS, JSON.stringify(args) + '\\n');
const add = (how) => { const id = randomUUID(); state.versions[id] = how; state.live = id; return id; };
if (args[0] === 'deployments' && args[1] === 'status') {
  if (state.statusFails) process.exit(1);
  const versions = state.split
    ? Object.keys(state.versions).slice(0, 2).map((id) => ({ version_id: id, percentage: 50, author_email: '${AUTHOR}' }))
    : [{ version_id: state.live, percentage: 100, author_email: '${AUTHOR}' }];
  process.stdout.write(JSON.stringify({ deployment_id: 'd1', created_on: '2026-12-26T00:00:00Z', author_email: '${AUTHOR}', versions }) + '\\n');
} else if (args[0] === 'deploy') {
  const how = JSON.parse(readFileSync('dist/behaviour.json', 'utf8'));
  if (how.deployFails) process.exit(1);
  if (how.breaksEverything) state.everythingBroken = true;
  process.stdout.write('Deployed ' + add(how) + '\\n');
  if (how.statusFailsAfter) state.statusFails = true;
  if (how.deployErrorsAfter || how.statusFailsAfter) { writeFileSync(file, JSON.stringify(state)); process.exit(1); }
} else if (args[0] === 'secret' && args[1] === 'put') {
  const secret = readFileSync(0, 'utf8');
  state.secrets = { ...state.secrets, [args[2]]: secret.length };
  add(state.versions[state.live]);
} else if (args[0] === 'rollback') {
  if (state.rollbackFails) process.exit(1);
  state.rollbackStdinIsDevNull = fstatSync(0).isCharacterDevice();
  state.live = args[1];
  if (state.rollbackErrorsAfter) { writeFileSync(file, JSON.stringify(state)); process.exit(1); }
} else {
  process.exit(9);
}
writeFileSync(file, JSON.stringify(state));
`;

let root;
let server;
let site;

function state() {
  return JSON.parse(readFileSync(join(root, 'state.json'), 'utf8'));
}

function calls() {
  return readFileSync(join(root, 'calls.jsonl'), 'utf8').trim().split('\n').filter(Boolean).map((line) => JSON.parse(line));
}

const PAGE = '<!doctype html><html><head><link rel="preload" href="fonts/inter.woff2" as="font" crossorigin>'
  + '<link rel="stylesheet" href="tokens.css"><link rel="modulepreload" href="js/api.js">'
  + '<script type="module" src="js/main.js"></script></head><body></body></html>';

// How often each version was asked for each path: a "flaky" path fails the first time only.
let asked = new Map();

function answer(path, how, broken, version) {
  const json = (data) => [200, 'application/json', JSON.stringify(data)];
  const times = (asked.get(`${version} ${path}`) || 0) + 1;
  asked.set(`${version} ${path}`, times);
  if (broken || (how.missing && how.missing === path)) return [404, 'text/plain', 'Not found'];
  if (how.flaky === path && times === 1) return [502, 'text/plain', 'Bad gateway'];
  if (path === '/js/main.js') return [200, 'text/javascript', "import { a } from './deep.js';\nexport {}"];
  if (path === '/') return [200, 'text/html; charset=utf-8', how.oddHref ? PAGE.replace('<body>', '<body><link rel="stylesheet" href="http://[odd">') : PAGE];
  if (path === '/tokens.css') return [200, 'text/css', '@font-face { src: url("fonts/grotesk.woff2") format("woff2"); }'];
  if (path.startsWith('/js/')) return [200, how.wrongType === path ? 'text/html' : 'text/javascript', 'export {}'];
  if (path.startsWith('/fonts/')) return [200, 'font/woff2', 'font'];
  if (path === '/api/health') return json({ ok: true });
  if (path === '/api/stats') return json({ lake: { sources_with_data: how.withData ?? 1000 } });
  if (path === '/api/checks') return json({ 'some-source': '2026-12-26T07:00' });
  if (path === '/api/hubs') return json([{ id: 'finance' }]);
  if (path === '/api/hubs/finance') return json({ id: 'finance', views: [] });
  if (path === '/ingest/live') return how.pushBroken ? [503, 'application/json', '{"detail":"push failed"}'] : [401, 'application/json', '{"detail":"unauthorized"}'];
  return [404, 'text/plain', 'Not found'];
}

before(async () => {
  server = createServer((request, response) => {
    const now = state();
    const how = now.versions[now.live] || {};
    const [status, type, body] = answer(new URL(request.url, 'http://x').pathname, how, now.everythingBroken, now.live);
    const headers = { 'Content-Type': type };
    if (!how.noHeaders) {
      Object.assign(headers, { 'Content-Security-Policy': "default-src 'self'", 'X-Content-Type-Options': 'nosniff',
        'X-Frame-Options': 'SAMEORIGIN', 'Referrer-Policy': 'no-referrer' });
    }
    response.writeHead(status, headers);
    response.end(body);
  });
  await new Promise((done) => server.listen(0, '127.0.0.1', done));
  site = `http://127.0.0.1:${server.address().port}`;
});

after(() => server.close());

beforeEach(() => {
  if (root) rmSync(root, { recursive: true });
  root = mkdtempSync(join(tmpdir(), 'openua-publish-'));
  const cf = join(root, 'cloudflare');
  for (const dir of ['dist', 'node_modules', 'home']) mkdirSync(join(cf, dir), { recursive: true });
  for (const name of ['publish.sh', 'site-check.mjs']) copyFileSync(join(HERE, name), join(cf, name));
  writeFileSync(join(cf, 'wrangler.jsonc'), `// a test copy\n{\n  "name": "openua", /* comment */\n  "vars": {\n    "PUBLIC_URL": "${site}", // guests\n  },\n}\n`);
  writeFileSync(join(root, 'wrangler.mjs'), WRANGLER);
  writeFileSync(join(root, 'state.json'), JSON.stringify({ versions: { [FIRST]: {} }, live: FIRST }));
  writeFileSync(join(root, 'calls.jsonl'), '');
  asked = new Map();
});

function publish(behaviour, ...args) {
  writeFileSync(join(root, 'cloudflare/dist/behaviour.json'), JSON.stringify(behaviour));
  const env = {
    PATH: process.env.PATH, HOME: join(root, 'cloudflare/home'), TMPDIR: root,
    OPENUA_WRANGLER: `${process.execPath} ${join(root, 'wrangler.mjs')}`,
    FAKE_STATE: join(root, 'state.json'), FAKE_CALLS: join(root, 'calls.jsonl'),
    OPENUA_SITE_WAIT: '0', OPENUA_SITE_EVERY: '0.1', OPENUA_SITE_FOR: '1.5', OPENUA_SITE_FRESH: '0.3',
    OPENUA_SITE_RETRY: '0.05', OPENUA_UNDO_PAUSE: '0',
  };
  return new Promise((done) => {
    execFile('/bin/sh', [join(root, 'cloudflare/publish.sh'), '--no-export', ...args], { env, timeout: 60000 },
      (error, stdout, stderr) => done({ code: error ? error.code : 0, out: stdout + stderr }));
  });
}

const deployed = () => Object.keys(state().versions).at(-1);

test('a good deploy stays, and the author e-mail is never shown', async () => {
  const { code, out } = await publish({});
  assert.equal(code, 0, out);
  assert.match(out, /deployed and checked/);
  assert.equal(state().live, deployed());
  assert.notEqual(state().live, FIRST);
  assert.ok(!out.includes(AUTHOR));
  assert.ok(!calls().some((c) => c[0] === 'rollback'));
});

for (const [name, behaviour, words] of [
  ['a missing script', { missing: '/js/main.js' }, '/js/main.js answers 404'],
  ['a module served as a page', { wrongType: '/js/api.js' }, '/js/api.js comes as "text/html", not as a script'],
  ['a font that the style sheet names', { missing: '/fonts/grotesk.woff2' }, '/fonts/grotesk.woff2 answers 404'],
  ['missing security headers', { noHeaders: true }, '/ has no content-security-policy header'],
  ['fewer sources with data', { withData: 500 }, 'sources with data fell from 1000 to 500'],
  ['a module that another module imports', { missing: '/js/deep.js' }, '/js/deep.js answers 404'],
  ['a hub that no longer reads', { missing: '/api/hubs/finance' }, '/api/hubs/finance answers 404 without a hub'],
  ["the engine's push address", { pushBroken: true }, "/ingest/live answers 503, not 401: the engine's pushes may not arrive"],
]) {
  test(`${name} goes back to the version noted before the deploy`, async () => {
    const { code, out } = await publish(behaviour);
    assert.equal(code, 3, out);
    assert.ok(out.includes(words), out);
    assert.match(out, /TAKEN BACK/);
    assert.match(out, /dist\/ on this computer still holds the files/);
    assert.equal(state().live, FIRST);
    const rollback = calls().find((c) => c[0] === 'rollback');
    assert.deepEqual([rollback[1], rollback.at(-1)], [FIRST, '--yes']);
    assert.equal(state().rollbackStdinIsDevNull, true, 'wrangler must not be able to wait for an answer');
  });
}

test('one answer that fails once is asked again and is no reason to go back', async () => {
  const { code, out } = await publish({ flaky: '/api/stats' });
  assert.equal(code, 0, out);
  assert.equal(state().live, deployed());
  assert.ok(!out.includes('502'), out);
  assert.ok(asked.get(`${deployed()} /api/stats`) >= 3, 'the failed answer was asked once more');
});

test('a rollback that went through although wrangler reported an error counts as done', async () => {
  writeFileSync(join(root, 'state.json'), JSON.stringify({ versions: { [FIRST]: {} }, live: FIRST, rollbackErrorsAfter: true }));
  const { code, out } = await publish({ missing: '/js/main.js' });
  assert.equal(code, 3, out);
  assert.equal(state().live, FIRST);
  assert.equal(calls().filter((c) => c[0] === 'rollback').length, 1);
});

test('stopped while it checks, it says how to go back', async () => {
  writeFileSync(join(root, 'cloudflare/dist/behaviour.json'), JSON.stringify({}));
  const env = {
    PATH: process.env.PATH, HOME: join(root, 'cloudflare/home'), TMPDIR: root,
    OPENUA_WRANGLER: `${process.execPath} ${join(root, 'wrangler.mjs')}`,
    FAKE_STATE: join(root, 'state.json'), FAKE_CALLS: join(root, 'calls.jsonl'),
    OPENUA_SITE_WAIT: '30', OPENUA_SITE_RETRY: '0',
  };
  const child = spawn('/bin/sh', [join(root, 'cloudflare/publish.sh'), '--no-export'], { env, detached: true });
  let out = '';
  child.stdout.on('data', (chunk) => { out += chunk; });
  child.stderr.on('data', (chunk) => { out += chunk; });
  const code = await new Promise((done) => {
    const poll = setInterval(() => {
      if (!out.includes('checking http')) return;
      clearInterval(poll);
      process.kill(-child.pid, 'SIGINT'); // Ctrl-C reaches the whole group, as in a terminal
    }, 50);
    child.on('exit', (status) => { clearInterval(poll); done(status); });
  });
  assert.equal(code, 4, out);
  assert.ok(out.includes(`STOPPED before the check ended: a new version may be live. To go back: npx wrangler rollback ${FIRST}`), out);
});

test('what was broken before already is no reason to go back', async () => {
  writeFileSync(join(root, 'state.json'), JSON.stringify({ versions: { [FIRST]: { missing: '/js/api.js' } }, live: FIRST }));
  const { code, out } = await publish({ missing: '/js/api.js' });
  assert.equal(code, 0, out);
  assert.match(out, /broken before the deploy too, so not a reason to go back: \/js\/api.js answers 404/);
  assert.equal(state().live, deployed());
});

test('with no single version at 100 % nothing is deployed', async () => {
  writeFileSync(join(root, 'state.json'), JSON.stringify({ versions: { [FIRST]: {}, '00000000-0000-4000-8000-000000000002': {} }, live: FIRST, split: true }));
  const { code, out } = await publish({});
  assert.equal(code, 1, out);
  assert.match(out, /not one version at 100 % \(50 %, 50 %\)/);
  assert.ok(!calls().some((c) => c[0] === 'deploy'));
});

test('after a new link the noted version is the one with the new secret', async () => {
  const { code, out } = await publish({ missing: '/js/main.js' }, '--rotate');
  assert.equal(code, 3, out);
  const [withSecret] = Object.keys(state().versions).slice(1, 2);
  assert.equal(state().live, withSecret);
  assert.ok(state().secrets.OPENUA_ACCESS_KEY > 20);
  assert.ok(!out.includes(readFileSync(join(root, 'cloudflare/home/.config/openua/cloudflare-access-key'), 'utf8')));
});

test('when the old version does not work either, it says so', async () => {
  const { code, out } = await publish({ breaksEverything: true });
  assert.equal(code, 4, out);
  assert.equal(state().live, FIRST);
  assert.match(out, /the cause is probably not this deploy/);
});

test('a failed rollback says how to go back by hand', async () => {
  writeFileSync(join(root, 'state.json'), JSON.stringify({ versions: { [FIRST]: {} }, live: FIRST, rollbackFails: true }));
  const { code, out } = await publish({ missing: '/js/main.js' });
  assert.equal(code, 4, out);
  assert.ok(out.includes(`npx wrangler rollback ${FIRST}`));
});

test('a deploy that fails changes nothing and says so', async () => {
  const { code, out } = await publish({ deployFails: true });
  assert.equal(code, 1, out);
  assert.match(out, /the deploy failed; version .* is still live, nothing changed/);
  assert.equal(state().live, FIRST);
});

test('--no-undo deploys without looking', async () => {
  const { code, out } = await publish({ missing: '/js/main.js' }, '--no-undo');
  assert.equal(code, 0, out);
  assert.deepEqual(calls().map((c) => c[0]), ['deploy']);
});

test('jsonc with addresses inside strings, comments and trailing commas', () => {
  const config = JSON.parse(stripJsonc('{ "a": "https://x.dev/y", // c\n /* d */ "b": [1,], }'));
  assert.deepEqual(config, { a: 'https://x.dev/y', b: [1] });
  assert.equal(publicUrl({ vars: { PUBLIC_URL: '' } }, 'https://openua.example.workers.dev/'), 'https://openua.example.workers.dev');
  assert.equal(publicUrl({ vars: { PUBLIC_URL: 'https://openua.example.dev' } }, 'https://other.dev'), 'https://openua.example.dev');
  assert.throws(() => publicUrl({}, ''), /no public address/);
});

test('the live version needs one valid id at 100 %', () => {
  assert.equal(liveVersion({ versions: [{ version_id: FIRST, percentage: 100 }] }), FIRST);
  assert.throws(() => liveVersion({ versions: [{ version_id: 'x; rm', percentage: 100 }] }), /no valid id/);
  assert.throws(() => liveVersion({}), /none/);
});

test('the assets a page and its style sheets name, on its own address only', () => {
  const html = `${PAGE}<script src="https://elsewhere.example/x.js"></script><link rel="icon" href="i.png">`;
  assert.deepEqual(assetsOf(html, 'https://o.dev/?lang=en').map((a) => `${a.kind} ${a.url}`), [
    'font https://o.dev/fonts/inter.woff2', 'style https://o.dev/tokens.css', 'script https://o.dev/js/api.js', 'script https://o.dev/js/main.js']);
  assert.deepEqual(fontsOf('src: url(fonts/a.woff2), url("b.ttf")', 'https://o.dev/css/t.css').map((a) => a.url),
    ['https://o.dev/css/fonts/a.woff2', 'https://o.dev/css/b.ttf']);
  assert.deepEqual(newProblems({ problems: ['a'], withData: 100 }, { problems: ['a', 'b'], withData: 95 }), ['b']);
});

test('the modules a script imports by a fixed path, on its own address only', () => {
  const js = "import { a } from './i18n.js';\nimport './x.js';\nexport { b } from '../y.mjs';\n"
    + "const lazy = await import('./lazy.js');\nimport c from 'https://cdn.example/c.js';\nconst text = 'a word: import';";
  assert.deepEqual(modulesOf(js, 'https://o.dev/js/main.js').map((m) => m.url),
    ['https://o.dev/js/i18n.js', 'https://o.dev/js/x.js', 'https://o.dev/y.mjs', 'https://o.dev/js/lazy.js']);
});

// A site in memory for watch(): each look is one round of answers; `rounds[i]` breaks /api/stats in look i.
function memorySite(rounds) {
  let looks = 0;
  const reply = (status, type, body) => new Response(body, { status, headers: { 'content-type': type,
    'content-security-policy': 'x', 'x-content-type-options': 'x', 'x-frame-options': 'x', 'referrer-policy': 'x' } });
  const fetcher = async (url) => {
    const path = new URL(url).pathname + new URL(url).search;
    if (path === '/') looks += 1;
    if (path === '/' || path === '/?lang=en') return reply(200, 'text/html', '<html></html>');
    if (path === '/api/health') return reply(200, 'application/json', '{"ok":true}');
    if (path === '/api/stats') return rounds[looks - 1] === 'broken' ? reply(404, 'text/plain', '') : reply(200, 'application/json', '{"lake":{"sources_with_data":9}}');
    if (path === '/api/checks') return reply(200, 'application/json', '{"a":1}');
    if (path === '/api/hubs') return reply(200, 'application/json', '[{"id":"h"}]');
    if (path === '/api/hubs/h') return reply(200, 'application/json', '{"id":"h"}');
    if (path === '/ingest/live') return reply(401, 'application/json', '{}');
    return reply(404, 'text/plain', '');
  };
  return { fetcher, looks: () => looks };
}

test('the window never ends on a clean look: one more look decides', async () => {
  const base = 'https://o.dev';
  const timing = { wait: 0, every: 0, total: 0, fresh: 0, retry: 0 };
  const quiet = () => {};
  const before = await look(base, memorySite(['ok']).fetcher, 0);
  assert.deepEqual(before.problems, []);
  const good = memorySite(['ok', 'ok']);
  assert.equal((await watch(base, before, timing, good.fetcher, quiet)).good, true);
  assert.equal(good.looks(), 2);
  const turnsBad = memorySite(['ok', 'broken']);
  assert.equal((await watch(base, before, timing, turnsBad.fetcher, quiet)).good, false);
  const bad = memorySite(['broken', 'ok']);
  assert.equal((await watch(base, before, timing, bad.fetcher, quiet)).good, false);
  assert.equal(bad.looks(), 1);
});

after(() => {
  if (root && existsSync(root)) rmSync(root, { recursive: true });
});


test('a deploy that reports an error after its version went live is checked, kept, and said so', async () => {
  const { code, out } = await publish({ deployErrorsAfter: true });
  assert.equal(code, 5, out);
  assert.equal(state().live, deployed());
  assert.match(out, /wrangler reported an error, but the site works/);
});

test('a deploy whose outcome cannot be read is checked and never called a clean success', async () => {
  const { code, out } = await publish({ statusFailsAfter: true });
  assert.equal(code, 5, out);
  assert.match(out, /live version: unknown/);
});

test('an address the checker cannot read is no reason to go back', async () => {
  const { code, out } = await publish({ oddHref: true });
  assert.equal(code, 0, out);
  assert.equal(state().live, deployed());
});

test('when the checker itself breaks, nothing is taken back and it says how to', async () => {
  const real = join(HERE, 'site-check.mjs');
  writeFileSync(join(root, 'cloudflare/site-check.mjs'), `import { spawnSync } from 'node:child_process';
if (process.argv[2] === 'watch') throw new Error('a bug in the checker');
const done = spawnSync(process.execPath, [${JSON.stringify(real)}, ...process.argv.slice(2)], { stdio: 'inherit' });
process.exitCode = done.status;
`);
  const { code, out } = await publish({});
  assert.equal(code, 4, out);
  assert.equal(state().live, deployed());
  assert.ok(!calls().some((c) => c[0] === 'rollback'));
  assert.ok(out.includes(`THE CHECK ITSELF FAILED`) && out.includes(`npx wrangler rollback ${FIRST}`), out);
});

test('losing one source of a few is no reason to go back', () => {
  assert.deepEqual(newProblems({ problems: [], withData: 5 }, { problems: [], withData: 4 }), []);
  assert.equal(newProblems({ problems: [], withData: 1000 }, { problems: [], withData: 899 }).length, 1);
  assert.deepEqual(newProblems({ problems: [], withData: 1000 }, { problems: [], withData: 900 }), []);
});
