// The Worker copilot's search (src/search.js) over the repository's catalog and views: the same 30
// questions as tests/test_search.py, and the same rankings, so the two copilots stay in step.
import assert from 'node:assert/strict';
import { readFileSync, readdirSync } from 'node:fs';
import { test } from 'node:test';

import { PAGE_FIELDS, SOURCE_FIELDS, index, pageDocs, rank, sourceDoc, stem, tokens } from '../src/search.js';

const repo = new URL('../../', import.meta.url);
const read = (path) => JSON.parse(readFileSync(new URL(path, repo), 'utf8'));
const CASES = read('tests/fixtures/copilot_questions.json');
const files = (dir) => readdirSync(new URL(dir, repo)).filter((f) => f.endsWith('.json') && f !== 'policy.json').sort().map((f) => read(`${dir}/${f}`));

// The same fields online.brief() writes into c:sources (_tags, _about).
const briefs = files('catalog').flatMap((d) => (Array.isArray(d) ? d : d.sources)).map((s) => ({
  id: s.id, name: s.name, name_uk: s.name_uk, category: s.category,
  _tags: [...(s.tags || []), s.subcategory || ''].join(' ').trim(),
  _about: ['publisher', 'publisher_uk', 'business_value_uk'].map((k) => s[k] || '').join(' ').trim(),
}));
const SOURCES = index(briefs.map(sourceDoc), SOURCE_FIELDS);
const topics = files('views').sort((a, b) => (a.order || 0) - (b.order || 0))
  .map((h) => ({ id: h.id, title: h.title, pages: (h.views || []).map((v) => ({ id: v.id, title: v.title, summary: v.summary })) }));
const PAGES = index(pageDocs(topics), PAGE_FIELDS);

test('the stemmer gives the same stems as the Python one', () => {
  for (const [word, expected] of CASES.stems) assert.equal(stem(tokens(word)[0]), expected, word);
});

test('15 questions find their portal page in the top 3', () => {
  for (const c of CASES.pages) {
    const top = rank(PAGES, c.q).slice(0, 3).map((p) => p.id);
    assert.ok(top.some((id) => c.expect.includes(id)), `${c.q} -> ${top}`);
  }
});

test('15 questions find their source in the top 5', () => {
  for (const c of CASES.sources) {
    const top = rank(SOURCES, c.q).slice(0, 5).map((s) => s.id);
    assert.ok(top.some((id) => c.expect.includes(id)), `${c.q} -> ${top}`);
  }
});

test('rankings match the Python search exactly', () => {
  for (const { q, pages, sources } of CASES.orders) {
    assert.deepEqual(rank(PAGES, q).slice(0, pages.length).map((p) => p.id), pages, q);
    assert.deepEqual(rank(SOURCES, q).slice(0, sources.length).map((s) => s.id), sources, q);
  }
});

test('word beginnings, not substrings; synonyms across languages', () => {
  const docs = index([{ id: 'a', name: 'Конкурс проєктів' }, { id: 'b', name: 'Курси валют' }], SOURCE_FIELDS);
  assert.deepEqual(rank(docs, 'курс').map((d) => d.id), ['b']);
  assert.ok(['prices-fuel', 'energy-fuel'].includes(rank(PAGES, 'petrol')[0].id));
});

// ------------------------------------------------------------------ through the copilot's tools
import { Snapshot } from '../src/copilot.js';

const filesEnv = (files) => ({ ASSETS: { async fetch(r) { const p = new URL(r.url).pathname; return p in files ? new Response(files[p]) : new Response('', { status: 404 }); } } });

test('list_sources ranks the c:sources lines and never shows the search-only fields', async () => {
  const lines = briefs.map((b) => JSON.stringify({ ...b, records: b.id.startsWith('minfin') ? 10 : 0 })).join('\n');
  const snapshot = new Snapshot(filesEnv({ '/_c/sources.ndjson': lines }), 'https://x.dev');
  const out = JSON.parse(await snapshot.listSources('Біржова ціна газу'));
  assert.equal(out.sources[0].id, 'ueex-natural-gas-quotations');
  assert.equal(out.sources[0]._tags, undefined);
  assert.equal(out.sources[0]._about, undefined);
  const energy = JSON.parse(await snapshot.listSources('газ', 'energy'));
  assert.ok(energy.sources.length && energy.sources.every((s) => s.category === 'energy'));
  const all = await snapshot.listSources(''); // no words: every source in catalog order, clipped for the model
  assert.ok(all.startsWith(`{"total":${briefs.length},"shown":120,`));
});

test('list_views searches the pages of the map, and passes an older index through', async () => {
  const snapshot = new Snapshot(filesEnv({ '/_c/views_index.txt': JSON.stringify(topics) }), 'https://x.dev');
  const found = JSON.parse(await snapshot.views('Коли вимкнуть світло?'));
  assert.equal(found[0].view_id, 'energy-outages');
  assert.deepEqual(Object.keys(found[0]), ['topic', 'view_id', 'title', 'summary']);
  assert.equal(JSON.parse(await snapshot.views('')).length, pageDocs(topics).length);
  const old = new Snapshot(filesEnv({ '/_c/views_index.txt': '[{"topic":"Finance","view_id":"x"}]' }), 'https://x.dev');
  assert.equal(await old.views('курс'), '[{"topic":"Finance","view_id":"x"}]');
});
