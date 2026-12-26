// The small line under every number: what period it is for, who publishes it, and whether it is old.
import assert from 'node:assert/strict';
import { test } from 'node:test';

globalThis.document = { documentElement: {} };
const { setLang } = await import('../../web/js/i18n.js');
const { formatDate, formatDateTime } = await import('../../web/js/format.js');
const { checkedText, dateLine, formatPeriod } = await import('../../web/js/dates.js');
const { setChecks } = await import('../../web/js/fresh.js');

const NOW = Date.parse('2026-12-24T17:40:00Z'); // 19:40 in Kyiv
const NBU = { id: 'nbu', name: 'National Bank of Ukraine', name_uk: 'Національний банк України' };
const plain = (s) => s.replace(/[\u00a0\u202f]/g, ' ');

function inEnglish(fn) {
  setLang('en');
  try { fn(); } finally { setLang('uk'); }
}

test('one date style across the site, always with the year', () => {
  setLang('uk');
  assert.equal(plain(formatDate('2026-12-24')), '24 грудня 2026');
  assert.equal(plain(formatDateTime('2026-12-24T16:05:00Z')), '24 грудня 2026, 18:05');
  inEnglish(() => {
    assert.equal(plain(formatDate('2026-12-24')), '24 Dec 2026');
    assert.equal(plain(formatDateTime('2026-12-24T16:05:00Z')), '24 Dec 2026, 18:05');
  });
});

test('periods read as people say them', () => {
  setLang('uk');
  assert.equal(formatPeriod({ value: '2026-11', precision: 'month' }), 'листопад 2026');
  assert.equal(formatPeriod({ value: '2026-Q3', precision: 'quarter' }), 'III квартал 2026');
  inEnglish(() => {
    assert.equal(formatPeriod({ value: '2026-11', precision: 'month' }), 'November 2026');
    assert.equal(formatPeriod({ value: '2026-Q3', precision: 'quarter' }), 'Q3 2026');
    assert.equal(formatPeriod({ value: '2025', precision: 'year' }), '2025');
    assert.equal(plain(formatPeriod({ value: '2026-12-24', precision: 'day' })), '24 Dec 2026');
  });
});

test('a dated number names its period and publisher', () => {
  inEnglish(() => {
    const line = dateLine({ as_of: { value: '2026-11', precision: 'month' }, stale: false, source: NBU }, NOW);
    assert.deepEqual(line, { when: 'November 2026', who: 'National Bank of Ukraine', text: 'November 2026 · National Bank of Ukraine', date: 'November 2026', stale: false, checked: null });
  });
  setLang('uk');
  assert.equal(dateLine({ as_of: { value: '2026-11', precision: 'month' }, source: NBU }, NOW).text, 'листопад 2026 · Національний банк України');
});

test('an old number says it is the latest published', () => {
  inEnglish(() => {
    const line = dateLine({ as_of: { value: '2026-08', precision: 'month' }, stale: true, source: NBU }, NOW);
    assert.equal(line.text, 'latest published: August 2026 · National Bank of Ukraine');
    assert.equal(line.stale, true);
  });
});

test('live data and pages without as_of say "checked", never "updated"', () => {
  inEnglish(() => {
    const many = dateLine({ as_of: { value: '2026-12-24T17:38:00', precision: 'live' }, source: { name: 'Ukrainska Pravda', more: 10 } }, NOW);
    assert.match(many.text, /Ukrainska Pravda \+ 10 more$/);
    const live = dateLine({ as_of: { value: '2026-12-24T17:38:00', precision: 'live' }, source: { name: 'Silpo' } }, NOW);
    assert.equal(plain(live.text), 'checked 24 Dec 2026, 19:38 · Silpo'); // a citation needs the date
    assert.deepEqual([live.when, live.checked.at], ['', '2026-12-24T17:38:00']); // the page says "checked 2 min ago"
    assert.equal(checkedText(live.checked.at, NOW), 'checked 2 min ago');
    const undated = dateLine({ as_of: null, checked: '2026-12-23T17:38:00', source: NBU }, NOW);
    assert.equal(plain(undated.text), 'checked 23 Dec 2026, 19:38 · National Bank of Ukraine');
    const tile = dateLine({ updated: '2026-12-24T17:38:00' }, NOW); // older payloads: the page's last check
    assert.equal(plain(tile.text), 'checked 24 Dec 2026, 19:38');
    assert.equal(dateLine({}, NOW), null);
  });
});

test('a value that holds until the next change says since when', () => {
  const rate = { as_of: { value: '2026-10-30', precision: 'day', since: true }, source: NBU };
  inEnglish(() => assert.equal(plain(dateLine(rate, NOW).when), 'unchanged since 30 Oct 2026'));
  setLang('uk');
  assert.equal(plain(dateLine(rate, NOW).when), 'без змін з 30 жовтня 2026');
});

test('a rate that starts tomorrow says which day it is for', () => {
  inEnglish(() => {
    const line = dateLine({ as_of: { value: '2026-12-25', precision: 'day' }, source: { ...NBU, id: 'nbu-exchange-rates' } }, NOW);
    assert.equal(plain(line.text), 'official rate for 25 Dec 2026 · National Bank of Ukraine');
  });
});

test('any other day ahead is "from", never an exchange rate (site finding 9: Kyiv fairs)', () => {
  const fairs = { as_of: { value: '2026-12-26', precision: 'day' }, source: { id: 'kyiv-fair-trade-zones-upcoming', name: 'Kyiv City', name_uk: 'Київ' } };
  inEnglish(() => assert.equal(plain(dateLine(fairs, NOW).when), 'from 26 Dec 2026'));
  setLang('uk');
  assert.equal(plain(dateLine(fairs, NOW).when), 'з 26 грудня 2026');
  assert.doesNotMatch(dateLine({ ...fairs, source: NBU }, NOW).text, /курс/, 'another National Bank figure is no rate either');
});

test('an undated number far behind its checks turns amber', () => {
  inEnglish(() => {
    const line = dateLine({ checked: '2026-12-20T08:00:00', behind: { updated: '2026-12-20T08:00:00', every: 3600 } }, NOW);
    assert.equal(line.stale, true);
  });
});

test('a CSV holds the shown rows, human headers, then source, date and link', async () => {
  const { blockCsv, citation } = await import('../../web/js/export.js');
  const block = {
    type: 'table', source: NBU, as_of: { value: '2026-11', precision: 'month' }, stale: false,
    fields: [{ key: 'city', label: { uk: 'Місто', en: 'City' } }, { key: 'price', label: { uk: 'Ціна', en: 'Price' }, format: 'money', unit: '₴' }],
    rows: [{ city: 'Київ', city__en: 'Kyiv', price: 41.5 }, { city: 'Одеса', city__en: 'Odesa', price: 40 }, { city: 'Львів, центр', price: 39 }],
  };
  inEnglish(() => {
    const csv = blockCsv(block, [1, 2], { url: 'https://x.test/#/v/a' });
    assert.ok(csv.startsWith('\ufeff'));
    assert.deepEqual(csv.slice(1).trim().split('\r\n'), [
      'City,Price (₴)', 'Odesa,40', '"Львів, центр",39', '',
      'Source,National Bank of Ukraine', 'Data date,November 2026', 'Link,https://x.test/#/v/a',
    ]);
    const cite = citation({ title: 'Inflation', items: [block], url: 'https://x.test/#/v/a', now: new Date('2026-12-25T10:00:00Z') });
    assert.equal(cite.replace(/[\u00a0\u202f]/g, ' '), '“Inflation”. National Bank of Ukraine, November 2026. OpenUA, https://x.test/#/v/a (accessed 25 Dec 2026).');
  });
});

test('September is "Sep" like every other month', () => {
  inEnglish(() => assert.equal(plain(formatDate('2026-09-26')), '26 Sep 2026'));
});

test('a live number read from two sources says when the older one was checked', () => {
  // Prozorro's portal checked at 09:07, the latest tenders at 21:39: the line must not say "11 min ago"
  setChecks({ portal: '2026-12-24T07:07:00Z', latest: '2026-12-24T17:29:00Z' });
  try {
    inEnglish(() => {
      const head = { as_of: { value: '2026-12-24T07:07:00Z', precision: 'live' }, stale: true,
        source: { id: 'latest', name: 'Prozorro' }, checked: '2026-12-24T07:07:00Z', checked_source: 'portal' };
      const line = dateLine(head, NOW);
      assert.deepEqual(line.checked, { id: 'portal', at: '2026-12-24T07:07:00Z' });
      assert.equal(checkedText(line.checked.at, NOW), 'checked 11 h ago');
      assert.equal(line.stale, true);
    });
  } finally {
    setChecks({});
  }
});
