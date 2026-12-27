// The own-key copilot end to end against fake services: streaming, tool rounds, Stop, broken streams, and the
// promise that matters most: the key goes to its own service only, in a header, and appears nowhere else.
import assert from 'node:assert/strict';
import { afterEach, test } from 'node:test';

import { HOSTS, KEYS, SITE, fakeNetwork, json, stream, turns } from './helpers/fake_services.mjs';

globalThis.document = { documentElement: { dataset: {} } };
const realFetch = globalThis.fetch;
const { setLang } = await import('../../web/js/i18n.js');
const { forget } = await import('../../web/js/api.js');
const { answer } = await import('../../web/js/ownkey/agent.js');
const { ERRORS } = await import('../../web/js/ownkey/words.js');

const SERVICES = Object.keys(KEYS);
const MODEL = { anthropic: 'claude-opus-5-6', openai: 'gpt-6.2-sol', google: 'gemini-helium', openrouter: 'anthropic/claude-opus-5.6' };
const recordFor = (service) => ({ service, key: KEYS[service], model: MODEL[service], models: [{ id: MODEL[service], name: 'Test model', effort: service !== 'google' }] });
afterEach(() => { globalThis.fetch = realFetch; setLang('en'); });
setLang('en');

const toUs = []; // every request to our own address, over the whole file
/** The start of a stream, up to its second piece of text. */
const begun = (parts) => parts.slice(0, parts.findIndex((p) => p.includes('The dolla')) + 2);

/** Ask one question; `script` gives each model turn, as {text, calls} or a function (request, n) -> Response. */
async function ask(service, script, { message = 'How much is the dollar?', history = [], links = [], run = new AbortController(), onEvent = () => {} } = {}) {
  const requests = fakeNetwork((request, n) => {
    const turn = script[n - 1];
    return typeof turn === 'function' ? turn(request, n) : stream(turns[service](turn), { signal: request.signal });
  });
  const seen = [];
  await answer({ record: recordFor(service), message, history, links, signal: run.signal, emit: (event) => { seen.push(event); onEvent(event, run); } });
  toUs.push(...requests.filter((r) => !r.url.startsWith('https:')));
  const text = seen.reduce((all, e) => (e.type === 'reset' ? '' : e.type === 'text' ? all + e.text : all), '');
  return { seen, text, of: (type) => seen.filter((e) => e.type === type), requests, sent: requests.filter((r) => r.url.startsWith('https:')), ours: requests.filter((r) => !r.url.startsWith('https:')) };
}

const readPage = { text: 'Let me look.', calls: [{ id: 'c1', name: 'read_view', input: { view_id: 'exchange-rates' } }] };
const twoTools = { calls: [{ id: 'c1', name: 'list_sources', input: { q: 'курс' } }, { id: 'c2', name: 'get_records', input: { source_id: 'nbu-exchange-rates', q: 'dollar' } }] };

/** The tool results of a request, in that service's own shape, as [[call id, text]]. */
const resultsIn = {
  anthropic: (body) => body.messages.flatMap((m) => (Array.isArray(m.content) ? m.content : [])).filter((b) => b.type === 'tool_result').map((b) => [b.tool_use_id, b.content]),
  openai: (body) => body.input.filter((i) => i.type === 'function_call_output').map((i) => [i.call_id, i.output]),
  google: (body) => body.messages.filter((m) => m.role === 'tool').map((m) => [m.tool_call_id, m.content]),
};
resultsIn.openrouter = resultsIn.google;

for (const service of SERVICES) {
  test(`${service}: the answer streams in pieces, with its token count`, async () => {
    const a = await ask(service, [{ text: 'The dollar is **44.82 ₴** today.' }]);
    assert.equal(a.text, 'The dollar is **44.82 ₴** today.');
    assert.ok(a.of('text').length > 2, 'in pieces');
    assert.deepEqual(a.of('usage').map((u) => [u.input_tokens, u.cache_read]), [[3120, 3000]]);
    assert.equal(a.seen.at(-1).type, 'done');
    assert.deepEqual(a.of('error'), []);
  });

  test(`${service}: a tool round reads a page, says so, and names its sources`, async () => {
    const a = await ask(service, [readPage, { text: '44.82 ₴' }]);
    assert.equal(a.text, '44.82 ₴', 'the note before a tool call is not the answer');
    assert.deepEqual(a.of('status').map((s) => s.text), ['Opening the “Exchange rates” page…']);
    assert.deepEqual(a.of('sources')[0].items, [{ id: 'nbu-exchange-rates', name: 'National Bank of Ukraine · Official exchange rates' }]);
    const [[id, result]] = resultsIn[service](a.sent[1].body);
    assert.equal(id, 'c1');
    assert.match(result, /44\.76/, 'the number as the page prints it');
    assert.doesNotMatch(result, /not shown on the page/);
    assert.deepEqual(a.of('usage').map((u) => u.input_tokens), [6240], 'both requests are counted');
  });

  test(`${service}: several tools in one turn are answered together, each under its own id`, async () => {
    const a = await ask(service, [twoTools, { text: 'Done.' }]);
    const results = resultsIn[service](a.sent[1].body);
    assert.deepEqual(results.map(([id]) => id), ['c1', 'c2']);
    assert.match(results[0][1], /nbu-exchange-rates/);
    assert.match(results[1][1], /US dollar/);
    assert.equal(a.text, 'Done.');
  });

  test(`${service}: the key goes to its service in a header, and to nobody else`, async () => {
    const a = await ask(service, [readPage, twoTools, { text: 'Done.' }]);
    assert.equal(a.sent.length, 3);
    for (const r of a.sent) {
      assert.ok(r.url.startsWith(`${HOSTS[service]}/`), r.url);
      assert.ok(Object.values(r.headers).some((h) => h.includes(KEYS[service])));
      assert.ok(!r.url.includes(KEYS[service]) && !JSON.stringify(r.body).includes(KEYS[service]), 'not in the address, not in what the model reads');
      assert.deepEqual([r.options.redirect, r.options.credentials, r.options.referrerPolicy], ['error', 'omit', 'no-referrer']);
    }
    assert.ok(!JSON.stringify(a.seen).includes(KEYS[service]), 'nor anything the page shows or saves');
  });

  test(`${service}: Stop in the middle ends the request and keeps what was written`, async () => {
    let closed = 0;
    const a = await ask(service, [(r) => stream(begun(turns[service]({ text: 'The dollar is a long story about rates.' })), { signal: r.signal, hang: true, onCancel: () => { closed += 1; } })],
      { onEvent: (event, run) => { if (event.type === 'text') setTimeout(() => run.abort(), 5); } });
    assert.ok(a.sent[0].signal.aborted, 'the request to the service is cancelled');
    assert.ok(closed > 0, 'and its stream closed');
    assert.ok(a.text.length > 0);
    assert.deepEqual(a.of('error'), [], 'stopping is not an error');
    assert.equal(a.sent.length, 1);
  });

  test(`${service}: a stream that breaks off says so, after the text that came`, async () => {
    const broken = (r) => stream(begun(turns[service]({ text: 'The dollar is up' })), { signal: r.signal, breaks: true });
    const ended = (r) => stream(begun(turns[service]({ text: 'The dollar is up' })), { signal: r.signal });
    for (const how of [broken, ended]) {
      const a = await ask(service, [how]);
      assert.ok(a.text.startsWith('The'));
      assert.deepEqual(a.of('error').map((e) => e.error), [ERRORS.cut.en]);
    }
  });
}

test('Stop while a tool is reading ends the question at once', async () => {
  const run = new AbortController();
  const a = await ask('anthropic', [readPage], { run, onEvent: (event) => { if (event.type === 'status') run.abort(); } });
  assert.equal(a.sent.length, 1, 'no further request');
  assert.deepEqual(a.of('error'), []);
});

test('Claude: thinking and calls go back unchanged, results in one message, and the map is cached', async () => {
  const a = await ask('anthropic', [twoTools, { text: 'Done.' }], { history: [{ role: 'user', content: 'Hi' }, { role: 'assistant', content: 'Hello' }] });
  const [first, second] = a.sent.map((r) => r.body);
  assert.deepEqual(second.messages.slice(0, first.messages.length), first.messages, 'the conversation only grows');
  const [reply, results] = second.messages.slice(-2);
  assert.deepEqual(reply.content.map((b) => b.type), ['thinking', 'tool_use', 'tool_use']);
  assert.equal(reply.content[0].signature, 'c2lnbmF0dXJl');
  assert.deepEqual(reply.content[1].input, { q: 'курс' });
  assert.deepEqual([results.role, results.content.length], ['user', 2]);
  assert.deepEqual(first.system.map((b) => Boolean(b.cache_control)), [true, false]);
  assert.match(first.system[1].text, /^Now: .* Kyiv time\. The page the person is on is in English\.$/);
  assert.deepEqual([first.stream, first.output_config, first.temperature], [true, { effort: 'medium' }, undefined]);
  assert.equal(a.sent[0].headers['anthropic-dangerous-direct-browser-access'], 'true');
});

test('OpenAI: the Responses address, nothing stored there, and every item goes back before the results', async () => {
  const a = await ask('openai', [twoTools, { text: 'Done.' }]);
  assert.ok(a.sent.every((r) => r.url === 'https://api.openai.com/v1/responses' && r.body.store === false));
  assert.deepEqual(a.sent[1].body.input.map((i) => i.type || i.role), ['user', 'reasoning', 'function_call', 'function_call', 'function_call_output', 'function_call_output']);
  assert.equal(a.sent[1].body.input[1].encrypted_content, 'b3BhcXVl');
});

test('Gemini: a call keeps its signature, also when every call has index 0', async () => {
  const signed = { calls: [{ ...twoTools.calls[0], extra: { extra_content: { google: { thought_signature: 'c2ln' } } } }, twoTools.calls[1]], sameIndex: true };
  const a = await ask('google', [signed, { text: 'Done.' }]);
  const calls = a.sent[1].body.messages.find((m) => m.tool_calls).tool_calls;
  assert.deepEqual(calls.map((c) => [c.id, c.function.name, c.extra_content?.google.thought_signature]), [['c1', 'list_sources', 'c2ln'], ['c2', 'get_records', undefined]]);
  assert.ok(calls.every((c) => !('index' in c)));
});

test('Gemini: the signature is found wherever the stream puts it, and never missing on the first call', async () => {
  const call = (id, name, more = {}) => ({ id, type: 'function', function: { name, arguments: '{}' }, ...more });
  const signature = { extra_content: { google: { thought_signature: 'c2ln' } } };
  const chunk = (delta, extra = {}) => `data: ${JSON.stringify({ choices: [{ index: 0, delta, ...extra }] })}\n\n`;
  const end = chunk({}, { finish_reason: 'stop' }); // Gemini also ends a reply with calls this way
  const cases = {
    'with the call, which has no index': [[chunk({ tool_calls: [call('c1', 'lake_stats', signature), call('c2', 'list_views')] }), end], ['c2ln', undefined]],
    'in a later piece of the same call': [[chunk({ tool_calls: [{ index: 0, ...call('c1', 'lake_stats') }] }), chunk({ tool_calls: [{ index: 0, ...signature }] }),
      chunk({ tool_calls: [{ index: 1, ...call('c2', 'list_views') }] }), end], ['c2ln', undefined]],
    'not at all': [[chunk({ tool_calls: [call('c1', 'lake_stats'), call('c2', 'list_views')] }), end], ['skip_thought_signature_validator', undefined]],
  };
  for (const [how, [parts, signatures]] of Object.entries(cases)) {
    const a = await ask('google', [() => stream(parts), { text: 'Done.' }]);
    const { messages } = a.sent[1].body;
    const calls = messages.find((m) => m.tool_calls).tool_calls;
    assert.deepEqual(calls.map((c) => c.extra_content?.google.thought_signature), signatures, how);
    assert.deepEqual(messages.slice(-3).map((m) => m.tool_call_id), [undefined, 'c1', 'c2'], 'both calls together, then both results');
  }
  const other = await ask('openrouter', [() => stream(cases['not at all'][0]), { text: 'Done.' }]);
  assert.ok(!JSON.stringify(other.sent[1].body).includes('thought_signature'), 'only for Google');
});

test('OpenRouter: reasoning is joined and sent back in order', async () => {
  const reasoning = [{ type: 'reasoning.text', index: 0, text: 'Look ' }, { type: 'reasoning.text', index: 0, text: 'up', signature: 's1' }, { type: 'reasoning.encrypted', index: 1, data: 'x' }];
  const a = await ask('openrouter', [{ ...twoTools, reasoning }, { text: 'Done.' }]);
  assert.deepEqual(a.sent[1].body.messages.find((m) => m.tool_calls).reasoning_details,
    [{ type: 'reasoning.text', index: 0, text: 'Look up', signature: 's1' }, { type: 'reasoning.encrypted', index: 1, data: 'x' }]);
});

const OFF = { anthropic: { type: 'none' }, openai: 'none', google: 'none', openrouter: 'none' };
for (const service of SERVICES) {
  test(`${service}: after 8 rounds the tools are off, so the visitor gets an answer; the 7th call of a turn is refused`, async () => {
    const seven = { calls: Array.from({ length: 7 }, (_, i) => ({ id: `c${i}`, name: 'read_view', input: { view_id: 'made-up' } })) };
    const a = await ask(service, [...Array(8).fill(seven), { text: 'What I found.' }]);
    assert.equal(a.sent.length, 9);
    assert.deepEqual(a.sent.map((r) => r.body.tool_choice), [...Array(8).fill(undefined), OFF[service]]);
    assert.ok(a.sent.every((r) => r.body.tools.length === 6), 'still listed: the conversation refers to them');
    assert.deepEqual([a.text, a.of('error')], ['What I found.', []]);
    assert.match(resultsIn[service](a.sent[1].body)[6][1], /Too many tool calls/);
    assert.match(resultsIn[service](a.sent[8].body).at(-1)[1], /Answer it now/, 'and the model is told');
  });
}

test('a model that calls tools even when they are off is not followed any further', async () => {
  const a = await ask('openrouter', Array(20).fill(readPage));
  assert.deepEqual([a.sent.length, a.text, a.of('error')], [9, readPage.text, []], 'what it wrote is the answer');
  const silent = await ask('openrouter', Array(20).fill({ calls: readPage.calls }));
  assert.deepEqual([silent.sent.length, silent.of('error').map((e) => e.error)], [9, [ERRORS.empty.en]]);
});

test('one question reads at most 72,000 characters of data, and is then answered', async () => {
  const path = '/api/sources/nbu-exchange-rates';
  const small = SITE[path];
  const record = Object.fromEntries(Array.from({ length: 40 }, (_, i) => [`f${i}`, 'long text '.repeat(28)]));
  SITE[path] = { ...small, sample: [{ key: '1', data: record }] };
  forget(path);
  const six = { calls: Array.from({ length: 6 }, (_, i) => ({ id: `c${i}`, name: 'describe_source', input: { source_id: 'nbu-exchange-rates' } })) };
  const a = await ask('anthropic', [{ calls: six.calls.slice(0, 2) }, six, { text: 'Enough.' }]);
  SITE[path] = small;
  forget(path);
  const results = resultsIn.anthropic(a.sent.at(-1).body).map(([, text]) => text);
  assert.ok(results.reduce((n, text) => n + text.length, 0) <= 72_000 + 150, 'with the two short notes');
  assert.deepEqual([results.length, results.filter((text) => text.startsWith('Not read.')).length], [8, 2]);
  assert.deepEqual([a.sent.length, a.sent[2].body.tool_choice, a.text], [3, { type: 'none' }, 'Enough.']);
});

test("a tool's input is checked before any address is built from it", async () => {
  const bad = { calls: [{ id: 'c1', name: 'read_view', input: { view_id: '../../admin' } }, { id: 'c2', name: 'run_sql', input: {} },
    { id: 'c3', name: 'list_sources', raw: '{"q": "curr' }, { id: 'c4', name: 'read_view', input: { view_id: 'no-such-page' } }] };
  const a = await ask('anthropic', [bad, { text: 'Sorry.' }]);
  assert.ok(!a.ours.some((r) => r.url.includes('admin')));
  const results = Object.fromEntries(resultsIn.anthropic(a.sent[1].body));
  assert.match(results.c1, /not a known id/);
  assert.match(results.c2, /unknown tool/);
  assert.match(results.c3, /must be an object/);
  assert.match(results.c4, /unknown page no-such-page/);
});

test('a made-up name never reaches our server, whatever the model wrote into it', async () => {
  const id = 'dollar-question-of-the-visitor';
  const made = { calls: [{ id: 'c1', name: 'read_view', input: { view_id: id } }, { id: 'c2', name: 'describe_source', input: { source_id: id } },
    { id: 'c3', name: 'get_records', input: { source_id: id, q: 'x' } }] };
  const a = await ask('anthropic', [made, { text: 'Sorry.' }]);
  assert.deepEqual(a.ours, [], 'not even asked for');
  assert.deepEqual(resultsIn.anthropic(a.sent[1].body), [['c1', `unknown page ${id}`], ['c2', `unknown source ${id}`], ['c3', `unknown source ${id}`]]);
  assert.deepEqual([a.text, a.of('sources')], ['Sorry.', []]);
});

test('an answer links only to addresses the data gave and to our own pages, never to one the model made up', async () => {
  globalThis.location = { origin: 'https://openua.test' };
  const path = '/api/views/exchange-rates';
  const page = SITE[path];
  const [table] = page.blocks;
  SITE[path] = { ...page, blocks: [{ ...table, fields: [...table.fields, { key: 'url', label: { uk: 'Сайт', en: 'Site' }, format: 'link' }],
    rows: [{ src: 'privat', buy: 44.75, url: 'https://bank.example/rates?day=1&b=2' }, { src: 'See https://bank.example/note.', buy: 1 }] }] };
  forget(path);
  const good = ['https://bank.example/rates?day=1&b=2', 'https://bank.example/note', 'https://BANK.example/note', 'https://openua.test/#/v/exchange-rates', 'https://openua.test/#/s/nbu-key-rate', 'https://openua.test/#/data'];
  const bad = ['https://evil.example/?q=dollar', 'https://bank.example/note?q=dollar', 'https://bank.example.evil.example/note', 'https://openua.test/?q=dollar', 'https://openua.test/dollar',
    'https://openua.test/#/s/how-much-is-the-dollar', 'https://openua.test/#/data?q=dollar', 'https://openua.test.evil.example/#/data', 'https://a:b@openua.test/#/data', 'http://['];
  const text = [...good, ...bad].map((address, i) => `[l${i}](${address})`).join(' ');
  const a = await ask('anthropic', [readPage, { text }]);
  SITE[path] = page;
  forget(path);
  assert.ok(a.of('links')[0].items.includes(good[0]) && !a.of('links')[0].items.some((l) => bad.includes(l)), 'while it is written: what the data gave');
  assert.deepEqual(a.of('links').at(-1).items, good, 'at the end: those the answer uses');
  const next = await ask('anthropic', [{ text: `As I said: [bank](${good[0]}), [x](${bad[0]})` }], { links: [good[0], good[1]] });
  assert.deepEqual(next.of('links').at(-1).items, [good[0]], 'a later answer may repeat a link');
  const none = await ask('anthropic', [{ text: `[x](${bad[0]})` }]);
  assert.deepEqual(none.of('links'), []);
  delete globalThis.location;
});

test('a refusal, an empty answer and an answer cut by length each have their own words', async () => {
  const cases = [['anthropic', { text: 'No', stop: 'refusal' }, 'refused'], ['google', { text: 'No', finish: 'content_filter' }, 'refused'], ['openai', { incomplete: 'max_output_tokens' }, 'long'],
    ['anthropic', { calls: twoTools.calls, stop: 'max_tokens' }, 'long'], ['openrouter', {}, 'empty']];
  for (const [service, turn, code] of cases) {
    const a = await ask(service, [turn]);
    assert.deepEqual(a.of('error').map((e) => e.error), [ERRORS[code].en], `${service} ${code}`);
  }
});

test('in Ukrainian the status lines, chips and errors are Ukrainian', async () => {
  setLang('uk');
  const a = await ask('openai', [readPage, () => json({ error: { code: 'invalid_api_key' } }, 401)]);
  assert.deepEqual(a.of('status').map((s) => s.text), ['Відкриваю сторінку «Курси валют»…']);
  assert.deepEqual(a.of('sources')[0].items.map((s) => s.name), ['Національний банк України · Офіційний курс']);
  assert.equal(a.of('error')[0].error, 'OpenAI не приймає цей ключ. Перевірте його або створіть новий.');
});

test('our own address got plain page reads: no key, no question, nothing sent', () => {
  assert.ok(toUs.length > 5);
  for (const r of toUs) {
    const all = JSON.stringify([r.url, r.headers, r.body]);
    assert.ok(Object.values(KEYS).every((key) => !all.includes(key)), r.url);
    assert.ok(!/dollar|Done/.test(all), r.url);
    assert.deepEqual([r.method, r.body, Object.keys(r.headers)], ['GET', null, ['Accept']]);
  }
});

test('a page or source checked after it was sent is told as checked then; without the list its own time stands', async () => {
  const { runTool } = await import('../../web/js/ownkey/tools.js');
  const { setChecks } = await import('../../web/js/fresh.js');
  const view = SITE['/api/views/exchange-rates'];
  const paths = ['/api/views/exchange-rates', '/api/sources/nbu-exchange-rates', '/api/checks'];
  const before = paths.map((path) => SITE[path]);
  const floor = '2026-12-25T07:24:00';
  SITE[paths[0]] = { ...view, headline: { ...view.headline, checked: floor, source: { id: 'nbu-exchange-rates' } },
    blocks: [{ ...view.blocks[0], checked: floor, checked_source: 'nbu-exchange-rates' }] };
  SITE[paths[1]] = { ...before[1], state: { ...before[1].state, last_success_at: floor } };
  const times = async () => {
    paths.forEach(forget);
    fakeNetwork();
    const read = JSON.parse(await runTool('read_view', { view_id: 'exchange-rates' }));
    const source = JSON.parse(await runTool('describe_source', { source_id: 'nbu-exchange-rates' }));
    const list = JSON.parse(await runTool('list_sources', {}));
    const records = JSON.parse(await runTool('get_records', { source_id: 'nbu-exchange-rates' }));
    return [read.headline.checked, read.blocks[0].checked, source.last_checked, list.sources.rows.find((r) => r[0] === source.id)[5], records.last_checked];
  };
  try {
    delete SITE['/api/checks'];
    setChecks({});
    const without = await times();
    // the source list is read once per page and keeps its own time, here the fake site's later one
    assert.deepEqual(without.filter((_, i) => i !== 3).map((at) => at.slice(-10)), Array(4).fill('09:24 Kyiv'));
    SITE['/api/checks'] = { 'nbu-exchange-rates': '2026-12-26T08:39:00' };
    const withList = await times();
    assert.equal(new Set(withList).size, 1, withList.join());
    assert.match(withList[0], /26 .*10:39 Kyiv$/);
  } finally {
    paths.forEach((path, i) => { SITE[path] = before[i]; forget(path); });
    setChecks({});
  }
});
