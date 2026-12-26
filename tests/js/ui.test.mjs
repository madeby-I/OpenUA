// One fact, one place: a tile, a block and a page say each thing once.
import assert from 'node:assert/strict';
import { test } from 'node:test';

globalThis.document = { documentElement: {}, addEventListener() {} }; // ui.js draws strings, but imports name the page
const { block, halves, headline, markdown, settled, tile } = await import('../../web/js/ui.js');
const { whatItIs } = await import('../../web/js/format.js');
const { plainName, setLang } = await import('../../web/js/i18n.js');
setLang('en');

const NBU = { id: 'nbu', name: 'National Bank of Ukraine', name_uk: 'Національний банк України' };
const HEAD = { value: 10.3, field: { key: 'yoy', format: 'percent' }, caption: { en: 'Annual inflation' }, as_of: { value: '2026-11', precision: 'month' }, source: NBU };
const BLOCK = { type: 'table', title: { en: 'By group' }, fields: [{ key: 'a', label: { en: 'Group' } }], rows: [{ a: 'Food' }], as_of: HEAD.as_of, source: NBU };

test('a tile shows a number or a line on what is inside, never an empty line', () => {
  const plain = tile({ href: '#/v/a', title: 'Inflation', summary: '', head: HEAD });
  assert.match(plain, /November 2026/);
  assert.doesNotMatch(plain, /tile__summary/);
  assert.match(tile({ href: '#/t/a', title: 'Prices', summary: 'Food, fuel' }), /tile__summary">Food, fuel/);
});

test('a block repeats the date only when it differs from the page headline', () => {
  assert.doesNotMatch(block(BLOCK, HEAD), /dateline/);
  assert.match(block({ ...BLOCK, as_of: { value: '2026-10', precision: 'month' } }, HEAD), /October 2026/);
  assert.match(block(BLOCK), /November 2026/); // no headline to lean on
  assert.doesNotMatch(block({ ...BLOCK, stale: true }, { ...HEAD, stale: true }), /dateline/); // the headline already says it is old
  assert.match(block({ ...BLOCK, stale: true, as_of: { value: '2026-07', precision: 'month' } }, HEAD), /is-stale/);
});

test('a live block checked since the headline\'s oldest check repeats no line, as on main', () => {
  const PZ = { id: 'prozorro-tenders-latest', name: 'Prozorro' };
  const head = { ...HEAD, as_of: { value: '2026-12-25T07:56:41', precision: 'live' }, checked: '2026-12-25T07:56:41', source: PZ, stale: true };
  const live = { ...BLOCK, as_of: { value: '2026-12-25T08:07:04', precision: 'live' }, checked: '2026-12-25T08:07:04', source: PZ, stale: true };
  assert.doesNotMatch(block(live, head), /dateline/); // the headline names the oldest check and says it is old
  assert.match(block({ ...live, stale: false }, head), /dateline/); // a different word on its age is said
  assert.match(block({ ...live, checked: '2026-12-24T20:00:00', as_of: { value: '2026-12-24T20:00:00', precision: 'live' } }, head), /dateline/); // older
  assert.match(block({ ...live, source: NBU }, head), /dateline/); // another publisher
});

test('a block carries its number, so its CSV button exports the right table', () => {
  assert.match(block(BLOCK, HEAD, 3), /data-block="3"/);
});

test('the date and the publisher are two parts, with no separator sign between them', () => {
  assert.match(headline(HEAD), /<span>November 2026<\/span> <span>National Bank of Ukraine<\/span>/);
});

test('a source page says what the source is, not why to buy it', () => {
  assert.equal(whatItIs('Hryvnia deposit rates at 20 banks — the benchmark for parking cash.'), 'Hryvnia deposit rates at 20 banks');
  assert.equal(whatItIs(null), '');
});

test('a bar links to the page its row names, and to nothing else', () => {
  const bars = (page) => block({ type: 'bars', title: { en: 'Average monthly wage' }, source: NBU,
    fields: [{ key: 'region', label: { en: 'Region' } }, { key: 'wage', label: { en: 'Wage' }, format: 'money', unit: '₴' }],
    rows: [{ region: 'Lviv region', wage: 28000, page }, { region: 'Kyiv city', wage: 50000 }] });
  assert.match(bars('#/v/region-lviv'), /<a href="#\/v\/region-lviv">Lviv region<\/a>/);
  for (const bad of ['https://example.com', 'javascript:alert(1)', '#/v/x"onclick="y']) assert.doesNotMatch(bars(bad), /<a href/);
});

test('a source is named without file formats', () => {
  assert.equal(plainName('Kyiv City — public shelters (city ArcGIS, GeoJSON)'), 'Kyiv City — public shelters');
  assert.equal(plainName('Pension Fund — pensioners by size of pension (form 5-PF, quarterly)'), 'Pension Fund — pensioners by size of pension (form 5-PF, quarterly)');
  assert.equal(plainName('(CSV)'), '(CSV)', 'never an empty name');
});

test('with a list of addresses, only those become links; the others stay text with their address', () => {
  const text = 'See [the bank](https://bank.example/rates?a=1&b=2), [here](https://evil.example/?q=question) and [https://evil.example/x](https://evil.example/x).\n\n'
    + '- [one](https://evil.example/1)\n\n| A |\n|---|\n| [two](https://evil.example/2) |';
  const links = (html) => [...html.matchAll(/href="([^"]*)"/g)].map((m) => m[1]);
  assert.equal(links(markdown(text)).length, 5, "our own copilot's answers are as before");
  const strict = markdown(text, ['https://bank.example/rates?a=1&b=2']);
  assert.deepEqual(links(strict), ['https://bank.example/rates?a=1&amp;b=2']);
  assert.match(strict, /here \(https:\/\/evil\.example\/\?q=question\) and https:\/\/evil\.example\/x\./);
  assert.deepEqual(links(markdown(text, [])), []);
  assert.ok(!markdown('[a](https://x.example/"onclick="alert(1))', ['https://x.example/"onclick="alert(1']).includes('"onclick='));
});

test('while an answer is written, no step of it shows a raw table line', () => {
  const answers = [
    'The rate is **44.82**.\n\n| Where | Buys |\n|---|---:|\n| PrivatBank | 44.60 |\n| Mono | 44.83 |\n\nChecked today.',
    '| Where | Buys |\n---|---\n| PrivatBank | 44.60 |\nDone.',
    'One\n| Where | Buys |\r\n| :--- | ---: |\r\n| PrivatBank | 44.60 |\r\n\n| A | B |\n|---|---|\n| 1 | 2 |',
  ];
  for (const answer of answers) {
    for (let i = 1; i < answer.length; i += 1) {
      const shown = markdown(settled(answer.slice(0, i)));
      assert.ok(!shown.replace(/<[^>]*>/g, '').includes('|'), `${JSON.stringify(answer.slice(0, i))} -> ${shown}`);
    }
    assert.ok(!markdown(answer).replace(/<[^>]*>/g, '').includes('|'));
  }
  assert.match(markdown(settled(`${answers[0].slice(0, 80)}`)), /<table[^]*PrivatBank/, 'whole rows are shown as they come');
  for (const text of ['', 'Plain text', 'a | b', 'Text\n\nMore', '- one\n- two', 'x\n---']) assert.equal(settled(text), text);
});

test('two single figures of different months share a row, each under its own date', () => {
  const figure = (key, month) => ({ type: 'stats', title: { en: key }, fields: [{ key, label: { en: key }, format: 'number' }],
    rows: [{ [key]: 1 }], as_of: { value: month, precision: 'month' }, source: NBU });
  const property = figure('property', '2026-11');
  const companies = figure('at_companies', '2026-06');
  const bars = { type: 'bars', fields: [], rows: [] };
  const wide = { ...figure('x', '2026-11'), fields: [{ key: 'a' }, { key: 'b' }] };
  assert.deepEqual([...halves([property, companies, bars, bars])], [property, companies]);
  assert.equal(halves([property, wide, companies]).size, 0); // a block of several figures keeps the whole row
  assert.equal(halves([property, companies, figure('third', '2026-11')]).size, 2); // two by two
  const html = block(companies, null, 1, { half: true });
  assert.match(html, /class="block block--stats block--half"/);
  assert.match(html, /June 2026/);
  assert.doesNotMatch(block(property, null, 0), /block--half/);
});
