// Run: node --test tests/js/   (no dependencies)
import assert from 'node:assert/strict';
import { test } from 'node:test';

globalThis.document = { documentElement: {} }; // i18n.setLang writes <html lang>
const { setLang } = await import('../../web/js/i18n.js');
setLang('uk');
const { formatText, formatHtml, humanCode, toDate, cadence } = await import('../../web/js/format.js');

const NBSP = / | /g;
const plain = (s) => s.replace(NBSP, ' ');

test('money gets grouping, digits and unit', () => {
  assert.equal(plain(formatText(44.8414, { format: 'money', unit: '₴', digits: 2 })), '44,84 ₴');
  assert.equal(plain(formatText('1 250,5', { format: 'number', digits: 1 })), '1 250,5');
});

test('big sums compact only when asked', () => {
  assert.match(plain(formatText(6585495.95, { format: 'money', unit: '₴' }, { compact: true })), /^6,6 млн ₴$/);
  assert.equal(plain(formatText(6585495.95, { format: 'money', unit: '₴', digits: 0 })), '6 585 496 ₴');
});

test('codes become words through a map, else humanized', () => {
  const map = { 'active.tendering': { uk: 'Приймає пропозиції', en: 'Accepting bids' } };
  assert.equal(formatText('active.tendering', { format: 'text', map }), 'Приймає пропозиції');
  assert.equal(humanCode('active_tendering'), 'Active tendering');
  assert.equal(humanCode('activeTendering'), 'Active tendering');
});

test('null-ish values and objects never leak', () => {
  assert.equal(formatText(null), '—');
  assert.equal(formatText('null'), '—');
  assert.equal(formatText({ a: 1 }), '—');
});

test('ISO durations and dates read as words', () => {
  assert.equal(formatText('P14Y0M0D'), '14 р.');
  assert.equal(toDate('28.09.2026').getUTCDate(), 28);
  // dates are calendar days in Kyiv time: never shift a day for a reader in the Americas or Asia
  assert.match(formatText('2026-09-22', { format: 'date' }), /^22 /);
  assert.match(formatText('22.09.2026', { format: 'date' }), /^22 /);
  assert.match(formatText('24-09-2001'), /^24 вересня 2001/); // day-month-year with dashes in a text slot
  assert.match(formatText('2026-09-29T22:00:00', { format: 'date' }), /^30 /); // 22:00 UTC = 01:00 next day in Kyiv
  assert.equal(toDate(1788732538648).getUTCFullYear(), 2026);
});

test('change carries a direction class; links are anchors only for http(s)', () => {
  assert.match(formatHtml(0.5, { format: 'change', digits: 1 }), /change--neutral/); // no colour unless the page says which way is good
  assert.match(formatHtml(0.5, { format: 'change', better: 'down' }), /change--bad/); // a price rise
  assert.match(formatHtml(-2, { format: 'change', better: 'down' }), /change--good/);
  assert.match(formatHtml(3, { format: 'change', better: 'up' }), /change--good.*↑/);
  assert.equal(formatHtml('javascript:alert(1)', { format: 'link' }), '');
  assert.match(formatHtml('https://prozorro.gov.ua/tender/1', { format: 'link' }), /href="https:\/\/prozorro/);
});

test('refresh cadence in words', () => {
  assert.equal(cadence(3600), 'щогодини');
  assert.equal(cadence(900), 'кожні 15 хв');
});

test('numbers in text slots are formatted, years are not', () => {
  assert.equal(plain(formatText(29.38956666429834)), '29,39');
  assert.equal(plain(formatText(32644843.0)), '32 644 843');
  assert.equal(formatText(2025), '2025');
});

test('English mode translates Ukrainian periods but never touches names', async () => {
  const { setLang } = await import('../../web/js/i18n.js');
  setLang('en');
  try {
    assert.equal(formatText('серпень 2026'), 'August 2026');
    assert.equal(formatText('II кв. 2026'), 'Q2 2026');
    assert.equal(formatText('Пилипенко Олег'), 'Пилипенко Олег');
  } finally {
    setLang('uk');
  }
});

test('search matches word starts, Ukrainian endings and everyday synonyms', async () => {
  const { searchMatch } = await import('../../web/js/format.js');
  assert.equal(searchMatch('валюта', 'Курси валют'), true);
  assert.equal(searchMatch('бензин', 'Мінфін — середні ціни на пальне'), true);
  assert.equal(searchMatch('курс', 'Київ — результати конкурсів'), false);
});

test('a link to another page of this site opens in the same tab; nothing else that is not http(s)', () => {
  const html = formatHtml('#/v/region-kharkiv', { format: 'link' });
  assert.match(html, /href="#\/v\/region-kharkiv"/);
  assert.doesNotMatch(html, /target=/);
  assert.equal(formatHtml('#/v/x"><script>', { format: 'link' }), '');
  assert.equal(formatHtml('#/s/some-source', { format: 'link' }), '');
});
