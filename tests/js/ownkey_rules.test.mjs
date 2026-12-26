// The own-key copilot follows the rules of the site's own copilot, word for word, and has the same map.
import assert from 'node:assert/strict';
import { readFile } from 'node:fs/promises';
import { test } from 'node:test';

import { SITE, fakeNetwork } from './helpers/fake_services.mjs';

globalThis.document = { documentElement: { dataset: {} } };
const { ANSWER_RULES, HOW_TO_WORK, STAY_ON_TOPIC, SYSTEM_PROMPT, TOOLS, wrongInput } = await import('../../web/js/ownkey/rules.js');
const { inKyiv, loadMap, runTool } = await import('../../web/js/ownkey/tools.js');
const { STATUS } = await import('../../web/js/ownkey/words.js');
const { setLang } = await import('../../web/js/i18n.js');
const { forget } = await import('../../web/js/api.js');
const file = (path) => readFile(new URL(`../../${path}`, import.meta.url), 'utf8');
const [worker, engine, mapper] = await Promise.all(['cloudflare/src/copilot.js', 'openua/copilot.py', 'openua/copilot_map.py'].map(file));

test('the rules are the words of the Worker and of the engine', () => {
  for (const rules of [STAY_ON_TOPIC, ANSWER_RULES]) {
    assert.ok(rules.length > 500 && SYSTEM_PROMPT.includes(rules));
    assert.ok(worker.includes(rules), 'cloudflare/src/copilot.js');
    // The engine's own last line differs: it can also refresh a source.
    assert.ok(engine.includes(rules.split('- Your tools only read data;')[0]), 'openua/copilot.py');
  }
  assert.ok(worker.includes(HOW_TO_WORK) && SYSTEM_PROMPT.includes(HOW_TO_WORK));
});

test('the tools have the names and inputs of the Worker', () => {
  const names = [...worker.slice(worker.indexOf('const TOOLS'), worker.indexOf('const STATUS_TEXT')).matchAll(/^ {4}name: '(\w+)'/gm)].map((m) => m[1]);
  assert.deepEqual(TOOLS.map((t) => t.name), names);
  assert.deepEqual(Object.keys(STATUS).sort(), [...names].sort());
  for (const text of Object.values(STATUS)) assert.ok(worker.includes(text.uk) && worker.includes(text.en));
  for (const tool of TOOLS) assert.equal(wrongInput(tool.name, { q: 'x', source_id: 'a-b', view_id: 'a-b' }), null);
  for (const id of ['', '../x', 'A', 'a/b', 'a?b', 5, undefined]) assert.ok(wrongInput('read_view', { view_id: id }), String(id));
});

test('the language helper is the same file as the Worker\'s', async () => {
  assert.equal(await file('web/js/ownkey/copilot_lang.js'), await file('cloudflare/src/copilot_lang.js'));
});

test('the map has the words and the lines of the engine\'s', async () => {
  fakeNetwork();
  const map = await loadMap();
  const intro = [...mapper.slice(mapper.indexOf('INTRO = ('), mapper.indexOf('def _text')).matchAll(/^ {4}"((?:[^"\\]|\\.)*)"$/gm)].map((m) => JSON.parse(`"${m[1]}"`)).join('');
  assert.equal(map, `${intro}\n\nMoney / Гроші (topic finance):\n- exchange-rates: Курси валют / Exchange rates — Dollar and euro\n\nSource categories (2 sources; use as list_sources category): finance 1, macro 1.`);
});

test('tool results are short, dated, in the page language, and leave the machinery out', async () => {
  fakeNetwork();
  setLang('en');
  const view = JSON.parse(await runTool('read_view', { view_id: 'exchange-rates' }));
  assert.deepEqual(view.headline, { what: 'US dollar, official rate', value: '₴44.82', checked: '25 Dec 2026, 16:15 Kyiv' });
  assert.deepEqual([view.blocks[0].period, view.blocks[0].columns, view.blocks[0].rows[0]], ['24 Dec 2026', ['Where', 'Buys'], ['PrivatBank', '₴44.76']]);
  const source = await runTool('describe_source', { source_id: 'nbu-exchange-rates' });
  assert.match(source, /"records":45/);
  assert.match(source, /25 Dec 2026, 15:39 Kyiv/);
  assert.doesNotMatch(source, /recipe|example\.test/);
  const records = JSON.parse(await runTool('get_records', { source_id: 'nbu-exchange-rates', q: 'euro' }));
  assert.deepEqual(records.latest.rows, [{ Currency: 'Euro', Rate: '₴47.94' }]);
  const stats = await runTool('lake_stats', {});
  assert.ok(stats.length < 1000, 'not the 900 sources behind it');
  setLang('uk');
  assert.match(await runTool('read_view', { view_id: 'exchange-rates' }), /ПриватБанк.*44,76 ₴/);
  setLang('en');
});

test('a very long page is cut by whole rows, and says how many there were', async () => {
  const path = '/api/views/exchange-rates';
  const page = SITE[path];
  SITE[path] = { ...page, blocks: [{ ...page.blocks[0], rows: Array.from({ length: 3000 }, (_, i) => ({ src: `Банк ${i}`, buy: i })) }] };
  fakeNetwork();
  forget(path);
  const text = await runTool('read_view', { view_id: 'exchange-rates' });
  SITE[path] = page;
  forget(path);
  assert.ok(text.length <= 12_000);
  const [block] = JSON.parse(text).blocks;
  assert.equal(block.rows_in_full, 3000);
  assert.ok(block.rows.length > 50);
});

test('bare timestamps in raw records are UTC and become Kyiv time, as in the engine', () => {
  setLang('en');
  assert.deepEqual(inKyiv({ a: '2026-12-25T21:30:00', b: ['2026-12-25', 'x'], c: 5 }), { a: '25 Dec 2026, 23:30 Kyiv', b: ['2026-12-25', 'x'], c: 5 });
});
