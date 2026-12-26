// The search box finds pages by meaning in both languages, lists pages before sources, and never makes
// "Ask the copilot" the default (web/js/search.js). The words are the copilots' own (openua/search_words.json).
import assert from 'node:assert/strict';
import { readFileSync, readdirSync } from 'node:fs';
import { test } from 'node:test';

import { makeRanker, match } from '../../web/js/search.js';

const repo = new URL('../../', import.meta.url);
const read = (path) => JSON.parse(readFileSync(new URL(path, repo), 'utf8'));
const words = read('web/js/search_words.json');
const ranker = makeRanker(words);
const hubs = readdirSync(new URL('views/', repo)).filter((f) => f.endsWith('.json')).map((f) => read(`views/${f}`));
const views = hubs.flatMap((h) => h.views.map((v) => ({ id: v.id, title: v.title, summary: v.summary, topic: h.title, hubTitle: h.title })));
const sources = readdirSync(new URL('catalog/', repo)).filter((f) => f.endsWith('.json')).flatMap((f) => read(`catalog/${f}`));
const corpus = { hubs, views, sources, ranker };

test('the browser search reads the same words as the copilots', () => {
  assert.deepEqual(words, read('openua/search_words.json'));
});

const PAGES = {
  yuan: 'exchange-rates', юань: 'exchange-rates', wheat: 'agro-grain-prices', пшениця: 'agro-grain-prices',
  rent: 'realestate-housing-prices', оренда: 'realestate-housing-prices', 'квартири Одеса': 'realestate-housing-prices',
  medicine: 'health-affordable-medicines', ліки: 'health-affordable-medicines', taxes: 'government-business-rules', податки: 'government-business-rules',
};

for (const [query, page] of Object.entries(PAGES)) {
  test(`"${query}" finds the ${page} page among the first results`, () => {
    const found = match(query, corpus).filter((r) => r.group === 'pages').slice(0, 3).map((r) => r.href);
    assert.ok(found.includes(`#/v/${page}`), `${query}: ${found.join(', ')}`);
  });
}

test('pension finds the pension page first, and the pension data', () => {
  for (const query of ['pension', 'пенсія']) {
    const found = match(query, corpus);
    assert.equal(found[0].href, '#/v/jobs-pensions', query);
    const source = found.find((r) => r.group === 'sources');
    assert.ok(source && /pension|пенс/i.test(`${source.title} ${source.href}`), `${query}: ${source && source.title}`);
  }
});

test('a source that matches more of the words goes before the pages', () => {
  const small = {
    hubs: [], ranker,
    views: [{ id: 'trade-import', title: { en: 'Import', uk: 'Імпорт' }, summary: { en: 'What Ukraine buys', uk: '' }, topic: { en: '', uk: '' }, hubTitle: { en: '', uk: '' } }],
    sources: [{ id: 'duties', name: 'Import duty rates by product', category: 'trade', total_records: 5, state: { total_records: 5 } }],
  };
  assert.deepEqual(match('import duty', small).map((r) => r.group), ['sources', 'pages', 'ask']);
  assert.deepEqual(match('import', small).map((r) => r.group), ['pages', 'sources', 'ask']);
});

test('a switched-off source says so in search and never jumps ahead of the pages', () => {
  const small = {
    hubs: [], ranker,
    views: [{ id: 'trade-import', title: { en: 'Import', uk: 'Імпорт' }, summary: { en: 'What Ukraine buys', uk: '' }, topic: { en: '', uk: '' }, hubTitle: { en: '', uk: '' } }],
    sources: [{ id: 'duties', name: 'Import duty rates by product', publisher: 'Customs', category: 'trade', state: { total_records: 5 },
      off: { uk: 'Сайт відмовляє.', en: 'The site refuses.' } }],
  };
  const found = match('import duty', small);
  assert.deepEqual(found.map((r) => r.group), ['pages', 'sources', 'ask']);
  assert.match(found[1].sub, /^Customs · (Switched off|Вимкнено)$/);
});

test('pages come first, sources next, and asking is the one last option', () => {
  const results = match('fuel prices', corpus);
  const groups = results.map((r) => r.group);
  assert.equal(groups.at(-1), 'ask');
  assert.equal(groups.filter((g) => g === 'ask').length, 1);
  assert.ok(groups.indexOf('pages') < groups.indexOf('sources'));
  assert.deepEqual(match('xqzzv', corpus).map((r) => r.group), ['ask'], 'nonsense: only the ask option, which Enter does not pick');
});

test('where the copilot is closed to guests, search offers it only with their own key', () => {
  globalThis.document = { documentElement: { dataset: { ouCopilot: 'closed' } } };
  const ask = () => match('import', corpus).filter((r) => r.group === 'ask').map((r) => [r.own, r.icon]);
  try {
    assert.deepEqual(ask(), [[true, 'key']], 'leads to the key form');
    document.documentElement.dataset.ouKey = '1';
    assert.deepEqual(ask(), [[false, 'chat']], 'with a key saved: asks');
  } finally {
    delete globalThis.document;
  }
});
