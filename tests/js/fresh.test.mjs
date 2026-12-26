// Run: node --test tests/js/*.mjs   (no dependencies)
import assert from 'node:assert/strict';
import { test } from 'node:test';

globalThis.document = { documentElement: {} }; // i18n.setLang writes <html lang>
const { setLang } = await import('../../web/js/i18n.js');
setLang('uk');
const { distinctNumbers, freshness, freshText, isBehind, latest, leftOut, missingText, reportedAt, setDemo, ENGINE_SILENT_MS } = await import('../../web/js/fresh.js');
const { formatDateTime } = await import('../../web/js/format.js');
const { expandSources } = await import('../../web/js/sources.js');

const NOW = Date.parse('2026-12-24T16:10:00Z'); // 18:10 in Kyiv
const MIN = 60_000;
const plain = (s) => s.replace(/[\u00a0\u202f]/g, ' ');

test('a fresh copy says how long ago the data was checked, from the data, not the page load', () => {
  const line = freshness({ dataAt: '2026-12-24T16:06:00', reportedAt: '2026-12-24T16:08:00Z', now: NOW });
  assert.deepEqual(line, { kind: 'ago', at: '2026-12-24T16:06:00' });
  assert.equal(freshText(line, NOW), 'Перевірено 4 хв тому');
  assert.equal(freshText(freshness({ dataAt: '2026-12-24T16:09:40', now: NOW }), NOW), 'Перевірено щойно');
  setLang('en');
  try {
    assert.equal(freshText(line, NOW), 'Checked 4 min ago');
  } finally {
    setLang('uk');
  }
});

test('an engine silent for over 3 hours gets an honest date instead of "N min ago"', () => {
  const silent = freshness({ dataAt: '2026-12-24T12:05:00', reportedAt: '2026-12-24T12:06:00Z', now: NOW });
  assert.equal(silent.kind, 'asof');
  assert.equal(plain(freshText(silent, NOW)), 'Дані на 24 грудня 2026, 14:05'); // Kyiv time
  setLang('en');
  try {
    assert.equal(plain(freshText(silent, NOW)), 'Data as of 24 Dec 2026, 14:05'); // one date style
  } finally {
    setLang('uk');
  }
  const justInside = freshness({ dataAt: '2026-12-24T13:20:00', reportedAt: new Date(NOW - ENGINE_SILENT_MS + MIN).toISOString(), now: NOW });
  assert.equal(justInside.kind, 'ago');
  // No time at all: say nothing rather than guess.
  assert.deepEqual(freshness({ now: NOW }), { kind: 'none', at: null });
});

test('the engine\'s last report comes from the live copy, else an old snapshot, else the page itself', () => {
  assert.equal(reportedAt({ live: { reported_at: 'A' }, snapshot_at: 'B' }), 'A');
  assert.equal(reportedAt({ snapshot_at: 'B' }), 'B');
  assert.equal(reportedAt({}), null); // the local install is the engine
  assert.equal(latest(['2026-12-24T10:00:00', null, '2026-12-24T16:00:00', 'junk']), '2026-12-24T16:00:00');
  assert.equal(latest([]), null);
});

test('a source far behind its own refresh interval is flagged, a slow but punctual one is not', () => {
  const hourly = 3600;
  assert.equal(isBehind({ updated: '2026-12-24T15:00:00', every: hourly }, NOW), false); // 70 min, fine
  assert.equal(isBehind({ updated: '2026-12-24T11:00:00', every: hourly }, NOW), true); // 5 h for an hourly source
  assert.equal(isBehind({ updated: '2026-12-20T16:00:00', every: 7 * 86400 }, NOW), false); // weekly, 4 days old
  assert.equal(isBehind(null, NOW), false);
  assert.equal(isBehind({ updated: null, every: hourly }, NOW), false);
});

test('dates with time read like people write them', () => {
  assert.equal(plain(formatDateTime('2026-12-24T16:05:00Z')), '24 грудня 2026, 18:05');
  assert.equal(formatDateTime(null), '');
});

test('the slim source table expands into the objects the pages use', () => {
  const doc = {
    fields: ['id', 'name', 'name_uk', 'publisher', 'category', 'tags', 'records', 'updated'],
    publishers: [['National Bank', 'НБУ']],
    rows: [['nbu-rates', 'NBU rates', 'Курси НБУ', 0, 'finance', ['fx'], 45, '2026-12-24T16:00:00']],
  };
  assert.deepEqual(expandSources(doc), [{
    id: 'nbu-rates', name: 'NBU rates', name_uk: 'Курси НБУ', publisher: 'National Bank', publisher_uk: 'НБУ',
    category: 'finance', tags: ['fx'], off: null, state: { total_records: 45, last_success_at: '2026-12-24T16:00:00' }, // a list without the column: nothing is off
  }]);
  assert.deepEqual(expandSources([{ id: 'full' }]), [{ id: 'full' }]); // an old full list passes through
});

test('a page without data is an outage on the live site and a gap in the demo', () => {
  setLang('en');
  assert.equal(missingText(), 'This data is temporarily unavailable.');
  setDemo(true);
  assert.equal(missingText(), 'Not in the demo data.');
  setDemo(false);
  setLang('uk');
});

test('the front page never shows the same number twice', () => {
  const topic = (id, value, asOf) => ({ id, headline: value === undefined ? null : { value, as_of: { value: asOf } } });
  const hubs = [topic('prices', 12, '2026-11'), topic('news'), topic('economy', 12, '2026-11'), topic('jobs', 12, '2026-12'), topic('energy', null)];
  assert.deepEqual(distinctNumbers(hubs).map((h) => h.id), ['prices', 'jobs']);
});

test('only the demo gathers its missing blocks; an outage on the real site stays where it is', () => {
  const blocks = [{ id: 1 }, { id: 2, unavailable: true }];
  assert.deepEqual(leftOut(blocks), []);
  setDemo(true);
  assert.deepEqual(leftOut(blocks).map((b) => b.id), [2]);
  setDemo(false);
});
