// What the live-site check of 25 Dec 2026 found on the portal itself, one test per finding (web/).
import assert from 'node:assert/strict';
import { readFileSync, readdirSync } from 'node:fs';
import { test } from 'node:test';

const repo = new URL('../../', import.meta.url);
const text = (path) => readFileSync(new URL(path, repo), 'utf8');
const scripts = (dir) => readdirSync(new URL(dir, repo)).filter((f) => f.endsWith('.js')).map((f) => `${dir}${f}`);

test('11: nothing a visitor reads calls the sources "official": shops, media and Telegram are among them', () => {
  for (const path of ['web/index.html', ...scripts('web/js/'), ...scripts('cloudflare/src/')]) {
    assert.doesNotMatch(text(path), /official (Ukrainian )?sources|офіційних джерел|офіційні джерела/i, path);
  }
});

test('15: the Data row under a page says "checked", with the same time as the headline above it', async () => {
  globalThis.document = { documentElement: {}, addEventListener() {} };
  const { setLang } = await import('../../web/js/i18n.js');
  const { setChecks } = await import('../../web/js/fresh.js');
  const { headline, sourceChips } = await import('../../web/js/ui.js');
  setLang('en');
  const now = Date.now();
  const iso = (msAgo) => new Date(now - msAgo).toISOString().slice(0, 19);
  // The online copy re-sends a page only when its figures change: its source list keeps the check of that push.
  const silpo = { id: 'silpo-prices-kyiv', name: 'Silpo', name_uk: 'Сільпо', updated: iso(8 * 3600_000) };
  setChecks({ 'silpo-prices-kyiv': iso(16 * 60_000) });
  try {
    const head = headline({ value: 775, field: { key: 'v', format: 'number' }, caption: { en: 'Basket' }, as_of: { value: silpo.updated, precision: 'live' }, source: silpo });
    const chips = sourceChips([silpo]);
    const words = (html) => html.match(/data-check="[^"]+" data-at="[^"]+">([^<]+)</)?.[1];
    assert.equal(words(chips), 'checked 16 min ago');
    assert.equal(words(chips), words(head));
  } finally {
    setChecks({});
  }
});

test('22: every page has its own tab title; the copilot keeps a neutral one', async () => {
  const { setLang } = await import('../../web/js/i18n.js');
  const { pageTitle, homeTitle } = await import('../../web/js/title.js');
  setLang('en');
  assert.equal(pageTitle('v', 'Energy  use\n'), 'Energy use — OpenUA');
  assert.equal(pageTitle('t', 'Finance'), 'Finance — OpenUA');
  assert.equal(pageTitle('about', 'About OpenUA'), 'About OpenUA', 'the name once');
  assert.equal(pageTitle('ask', 'How do I pay less tax on my flat?'), 'Copilot — OpenUA', 'never a chat title');
  assert.equal(pageTitle('v', ''), 'OpenUA');
  assert.equal(pageTitle(''), null);
  assert.equal(homeTitle(true), "OpenUA — Ukraine's data. Every 15 minutes.");
  setLang('uk');
  assert.equal(pageTitle('ask', 'Моє питання'), 'Копілот — OpenUA');
  // The router sets it from the page it has just drawn.
  assert.match(text('web/js/main.js'), /document\.title = pageTitle\(page, \$\('h1', target\)/);
  // The copilot's window is titled before anything is drawn in it, and keeps its title when the language changes.
  assert.match(text('web/js/main.js'), /const page = parts\[0\] \|\| '';\n  if \(page === 'ask'\) document\.title = pageTitle\('ask'\);/);
  assert.match(text('web/js/main.js'), /document\.title = pageTitle\(parse\(\)\.parts\[0\] === 'ask' \? 'ask' : ''\)/);
});

test('23: a place name in the query does not push the page for the other words off a phone screen', async () => {
  const { makeRanker, match } = await import('../../web/js/search.js');
  const json = (path) => JSON.parse(text(path));
  const hubs = readdirSync(new URL('views/', repo)).filter((f) => f.endsWith('.json')).map((f) => json(`views/${f}`));
  const views = hubs.flatMap((h) => h.views.map((v) => ({ id: v.id, title: v.title, summary: v.summary, topic: h.title, hubTitle: h.title })));
  const loaded = readdirSync(new URL('catalog/', repo)).filter((f) => f.endsWith('.json')).flatMap((f) => json(`catalog/${f}`))
    .filter((s) => s && s.id).map((s) => ({ ...s, state: { total_records: 10 } })); // as on the live site: they hold data
  const corpus = { hubs, views, sources: loaded, ranker: makeRanker(json('web/js/search_words.json')) };
  for (const query of ['відключення світла одеса', 'відключення світла у києві', 'power outages Odesa']) {
    const found = match(query, corpus);
    const shown = found.slice(0, 4).map((r) => r.href); // what a 375 px phone shows above the keyboard
    assert.ok(shown.includes('#/v/energy-outages'), `${query}: ${shown.join(', ')}`);
    assert.equal(found[0].group, 'sources', `${query}: the source that names the place is still what Enter opens`);
  }
});

test('23: after the sources ahead and the best page, results go by how many words they match', async () => {
  const { makeRanker, match, sourceDoc, PAGE_FIELDS, SOURCE_FIELDS } = await import('../../web/js/search.js');
  const json = (path) => JSON.parse(text(path));
  const hubs = readdirSync(new URL('views/', repo)).filter((f) => f.endsWith('.json')).map((f) => json(`views/${f}`));
  const views = hubs.flatMap((h) => h.views.map((v) => ({ id: v.id, title: v.title, summary: v.summary, topic: h.title, hubTitle: h.title })));
  const sources = readdirSync(new URL('catalog/', repo)).filter((f) => f.endsWith('.json')).flatMap((f) => json(`catalog/${f}`))
    .filter((s) => s && s.id).map((s) => ({ ...s, state: { total_records: 10 } }));
  const ranker = makeRanker(json('web/js/search_words.json'));
  const corpus = { hubs, views, sources, ranker };
  const byHref = new Map([...views.map((v) => [`#/v/${v.id}`, [v, PAGE_FIELDS]]), ...sources.map((s) => [`#/s/${s.id}`, [sourceDoc(s), SOURCE_FIELDS]])]);
  const at = (found, href) => found.findIndex((r) => r.href === href);
  // Review finding 4: the flat listings (3 of 3 words) fell to 11-12, below "Ціни на пальне" (1 word).
  const flats = match('ціни на квартири Київ', corpus);
  for (const listing of ['#/s/domria-kyiv-flats-sale-latest', '#/s/domria-kyiv-flats-rent-latest']) {
    assert.ok(at(flats, listing) >= 0 && at(flats, listing) < at(flats, '#/v/prices-fuel'), flats.map((r) => r.href).join(', '));
    assert.ok(at(flats, listing) < 7, `${listing} at ${at(flats, listing) + 1}`);
  }
  // The official alert history fell from 3 to 9, below "Weather and air".
  const alerts = match('air alerts Kyiv', corpus);
  assert.ok(at(alerts, '#/s/vadimkin-air-raid-history-official') < at(alerts, '#/v/agro-weather'), alerts.map((r) => r.href).join(', '));
  for (const [query, found] of [['ціни на квартири Київ', flats], ['air alerts Kyiv', alerts]]) {
    const ahead = found.findIndex((r) => r.group === 'pages') + 1; // the sources ahead, then the best page
    const hits = found.slice(ahead).filter((r) => r.href).map((r) => { const [item, fields] = byHref.get(r.href); return ranker.matched(item, fields, query); });
    assert.deepEqual(hits, [...hits].sort((a, b) => b - a), `${query}: ${hits.join(' ')}`);
  }
});

test('24: big numbers on a phone break between words, and a bar leaves room for its longest value', async () => {
  globalThis.document = { documentElement: {}, addEventListener() {} };
  const { setLang } = await import('../../web/js/i18n.js');
  const { block } = await import('../../web/js/ui.js');
  setLang('en');
  const bars = {
    type: 'bars', title: { en: 'Where businesses use the most electricity' },
    fields: [{ key: 'region', label: { en: 'Region' } }, { key: 'kwh', label: { en: 'Used' }, format: 'number', unit: 'kW·h' }],
    rows: [{ region: 'Dnipropetrovsk region', kwh: 12.4e9 }, { region: 'Odesa region', kwh: 1.9e9 }],
  };
  const html = block(bars);
  const room = Number(html.match(/class="bars" style="--value-ch:(\d+)"/)?.[1]);
  const values = [...html.matchAll(/class="bar__value">([^<]+)</g)].map((m) => m[1]);
  assert.ok(values.length === 2 && values.every((v) => v.length <= room), `${room} for ${values.join(' | ')}`);
  const css = text('web/styles.css');
  const rule = (selector) => css.match(new RegExp(`^${selector.replace(/[.]/g, '\\.')} \\{[^}]*\\}`, 'm'))?.[0] || '';
  assert.match(rule('.bar__fill'), /var\(--value-ch/, 'the longest bar is sized to leave room for the value');
  assert.doesNotMatch(rule('.stat dd'), /overflow-wrap:\s*anywhere/, '"356.6 thousan / d t" broke inside a word');
  // "356.6 thousand" was one unbreakable piece wider than half a phone: it may now wrap after the number.
  const stats = block({ type: 'stats', title: { en: 'Used in a month' }, fields: [{ key: 'diesel', label: { en: 'Diesel' }, format: 'number', unit: 'тис. т', digits: 1 }], rows: [{ diesel: 356.6 }] });
  assert.match(stats, /<dd>356\.6 thousand\u00a0t<\/dd>/);
});

test('24: a unit never splits: "27.5 thousand t" keeps its words together; a stat may wrap only after the number', async () => {
  globalThis.document = { documentElement: {}, addEventListener() {} };
  const { setLang } = await import('../../web/js/i18n.js');
  const { formatText } = await import('../../web/js/format.js');
  const { block } = await import('../../web/js/ui.js');
  try {
    setLang('en');
    // On a phone: "27.5 thousand / t" and "601.6 million / m³"; at 1440 "356.6 thousand / t" (review finding 3).
    assert.equal(formatText(27.5, { format: 'number', unit: 'тис. т', digits: 1 }), '27.5\u00a0thousand\u00a0t');
    assert.equal(formatText(601.6, { format: 'number', unit: 'млн м³', digits: 1 }), '601.6\u00a0million\u00a0m³');
    assert.equal(formatText(2.67, { format: 'money', unit: 'трлн ₴', digits: 2 }), '₴2.67\u00a0trillion');
    assert.equal(formatText('27,5 тис. т'), '27.5\u00a0thousand\u00a0t', 'an amount written into a text value');
    const stats = block({ type: 'stats', title: { en: 'Imports' }, fields: [{ key: 'v', label: { en: 'Petrol' }, format: 'number', unit: 'тис. т', digits: 1 }], rows: [{ v: 27.5 }] });
    assert.match(stats, /<dd>27\.5 thousand\u00a0t<\/dd>/, 'the only break left is after the number');
    setLang('uk');
    assert.equal(formatText(27.5, { format: 'number', unit: 'тис. т', digits: 1 }), '27,5\u00a0тис.\u00a0т');
  } finally {
    setLang('en');
  }
});

test('25: a wrong address gets a heading and the ways on, not two words', async () => {
  const { setLang } = await import('../../web/js/i18n.js');
  const { notFoundHtml } = await import('../../web/js/notfound.js');
  const hubs = [{ id: 'finance', title: { uk: 'Фінанси', en: 'Finance' } }, { id: 'energy', title: { uk: 'Енергетика', en: 'Energy' } }];
  for (const [lang, heading] of [['en', 'There is no such page'], ['uk', 'Такої сторінки немає']]) {
    setLang(lang);
    const html = notFoundHtml(hubs);
    assert.match(html, new RegExp(`<h1 class="page-head__title">${heading}</h1>`));
    assert.match(html, /data-open-search/, 'search');
    assert.match(html, /href="#\/data"/, 'all data');
    assert.match(html, /href="#\/t\/finance"/, 'the topics');
    assert.match(html, /href="#\/"/, 'home');
  }
  assert.match(notFoundHtml([]), /<h1/, 'a heading even when the topics cannot load');
  const main = text('web/js/main.js');
  assert.match(main, /return notFound\(target\);\n\}/, 'an unknown page');
  assert.match(main, /error\.status === 404\) await notFound\(target\)/, 'an unknown topic, page or source');
  assert.match(main, /#view \[data-open-search\]/, 'the search button works on a drawn page');
});

test('27: where the copilot is closed, ready questions say they search; with a key of their own they ask', async () => {
  const dataset = { ouCopilot: 'closed' };
  globalThis.document = { documentElement: { dataset }, addEventListener() {} };
  const { setLang } = await import('../../web/js/i18n.js');
  const { askChips } = await import('../../web/js/ui.js');
  const questions = [{ en: 'Which regions use the most electricity?', uk: 'Які області споживають найбільше електрики?' }];
  try {
    setLang('en');
    assert.match(askChips(questions, { label: 'Ask the copilot' }), /askrow__label">.*Search for<\/span>/);
    assert.doesNotMatch(askChips(questions, { label: 'Ask the copilot' }), /copilot/i, 'a press opens search');
    assert.match(askChips(questions), /aria-label="Try searching"/);
    setLang('uk');
    assert.match(askChips(questions, { label: 'Запитайте копілота' }), /Пошукати<\/span>/);
    setLang('en');
    dataset.ouKey = '1'; // a key of their own: the same press asks
    assert.match(askChips(questions, { label: 'Ask the copilot' }), /Ask the copilot<\/span>/);
    assert.match(askChips(questions), /aria-label="Try asking"/);
  } finally {
    delete globalThis.document.documentElement.dataset.ouKey;
  }
  // A source page's "what is new" question cannot be searched: closed, it waits in the own-key form.
  assert.match(text('web/js/pages.js'), /copilotClosed\(\)\s*\? `<button class="chip chip--ask" type="button" data-own-key=/);
  assert.match(text('web/js/main.js'), /askWithOwnKey\(own\.dataset\.ownKey/);
});

test('26: in a number the hryvnia sign has its own span, with a gap before the first digit', async () => {
  const { setLang } = await import('../../web/js/i18n.js');
  const { formatHtml, formatText } = await import('../../web/js/format.js');
  setLang('en');
  assert.equal(formatHtml(1447, { format: 'money', unit: '₴' }), '<span class="num-cur">₴</span>1,447');
  assert.equal(formatHtml(108.1e6, { format: 'money', unit: '₴' }, { compact: true }), '<span class="num-cur">₴</span>108.1M');
  assert.match(formatHtml(-1.71, { format: 'change', unit: '₴', digits: 2 }), /−<span class="num-cur">₴<\/span>1\.71/);
  assert.equal(formatText(1447, { format: 'money', unit: '₴' }), '₴1,447', 'plain text (CSV, labels) stays as it was');
  assert.match(text('web/styles.css'), /^\.num-cur \{ margin-inline-end: [\d.]+em; \}/m);
  setLang('uk');
  assert.doesNotMatch(formatHtml(1447, { format: 'money', unit: '₴' }), /num-cur/, 'Ukrainian puts the sign after, with a space');
});

test('9: CSV and Cite say "official rate for" tomorrow\'s NBU rate, as the page does; other days ahead say "from"', async () => {
  globalThis.document = { documentElement: { dataset: {} }, addEventListener() {} };
  const { setLang } = await import('../../web/js/i18n.js');
  const { dateLine } = await import('../../web/js/dates.js');
  const { blockCsv, citation } = await import('../../web/js/export.js');
  const tomorrow = new Date(Date.now() + 24 * 3600_000).toLocaleDateString('sv', { timeZone: 'Europe/Kyiv' });
  const dated = (id, publisher) => ({ type: 'table', title: { en: 'Rate', uk: 'Курс' }, fields: [{ key: 'r', label: { en: 'Rate', uk: 'Курс' } }], rows: [{ r: 41.5 }], as_of: { value: tomorrow, precision: 'day' }, source: { id, name: publisher, name_uk: publisher } });
  const csvDate = (block) => blockCsv(block).split('\r\n').find((l) => /^(Data date|Дата даних),/.test(l));
  try {
    for (const [lang, rate, from] of [['en', 'official rate for', 'from'], ['uk', 'офіційний курс на', 'з']]) {
      setLang(lang);
      const nbu = dated('nbu-exchange-rates', 'National Bank of Ukraine');
      const page = dateLine(nbu).when;
      assert.ok(page.startsWith(`${rate} `), page);
      assert.ok(csvDate(nbu).includes(page), `${csvDate(nbu)} | page: ${page}`); // was "from 27 Dec 2026"
      assert.ok(citation({ title: 'Exchange rates', items: [nbu], url: 'https://example.org/' }).includes(page));
      assert.doesNotMatch(csvDate(nbu), /National Bank/, 'the publisher has its own CSV line');
      const fairs = dated('kyiv-fairs', 'Kyiv City');
      assert.ok(csvDate(fairs).includes(`,${from} `), csvDate(fairs));
    }
  } finally {
    setLang('en');
  }
});
