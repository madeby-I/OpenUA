// English mode: `<field>__en` stands in for the Ukrainian original, which stays in the tooltip.
import assert from 'node:assert/strict';
import { test } from 'node:test';

globalThis.document = { documentElement: {} };
const { setLang, preferredLang, t } = await import('../../web/js/i18n.js');
const { dataHtml, dataText, localValue } = await import('../../web/js/format.js');

const row = { name: 'Хліб пшеничний', name__en: 'Wheat bread', city: 'Пирятин', price: 25.5 };

function inEnglish(fn) {
  setLang('en');
  try { fn(); } finally { setLang('uk'); }
}

test('English mode shows the translation and keeps the original in the tooltip', () => {
  inEnglish(() => {
    assert.deepEqual(localValue(row, 'name'), { value: 'Wheat bread', original: 'Хліб пшеничний' });
    assert.equal(dataHtml(row, 'name'), '<span title="Хліб пшеничний">Wheat bread</span>');
    assert.equal(dataText(row, 'name'), 'Wheat bread');
  });
});

test('Ukrainian mode never shows the English key', () => {
  setLang('uk');
  assert.equal(dataHtml(row, 'name'), 'Хліб пшеничний');
  assert.deepEqual(localValue(row, 'name'), { value: 'Хліб пшеничний', original: null });
});

test('text that stays Ukrainian in English mode is marked lang="uk"', () => {
  inEnglish(() => {
    assert.equal(dataHtml(row, 'city'), '<span lang="uk">Пирятин</span>');
    assert.equal(dataHtml(row, 'price', { format: 'money', unit: '₴', digits: 1 }).replace(/\s/g, ' '), '<span class="num-cur">₴</span>25.5');
  });
});

test('data text is escaped on both sides of the tooltip', () => {
  inEnglish(() => {
    const html = dataHtml({ a: '<b>"Ок"</b>', a__en: '<i>OK</i>' }, 'a');
    assert.equal(html, '<span title="&lt;b&gt;&quot;Ок&quot;&lt;/b&gt;">&lt;i&gt;OK&lt;/i&gt;</span>');
  });
});

test('a map word wins over a translation key', () => {
  inEnglish(() => {
    const field = { map: { active: { uk: 'Діє', en: 'Active' } } };
    assert.equal(dataHtml({ s: 'active' }, 's', field), 'Active');
  });
});

test('default language: Ukrainian for uk/ru browsers, English for everybody else', () => {
  assert.equal(preferredLang(['uk-UA', 'en']), 'uk');
  assert.equal(preferredLang(['ru-RU']), 'uk');
  assert.equal(preferredLang(['en-US', 'uk']), 'uk'); // Ukrainian anywhere in the list: a Ukrainian reader
  assert.equal(preferredLang(['en-US']), 'en');
  assert.equal(preferredLang(['de-DE', 'fr']), 'en');
  assert.equal(preferredLang(['pl-PL', 'ru']), 'en'); // Russian only counts as the first choice
  assert.equal(preferredLang([]), 'en');
  assert.equal(preferredLang(['en-US'], 'uk'), 'uk'); // a saved choice always wins
});

test('the language switch names the other language in that language', () => {
  setLang('uk');
  assert.equal(t('switch_lang'), 'English');
  inEnglish(() => assert.equal(t('switch_lang'), 'Українська'));
});

test('the machine translation note exists in English only', () => {
  inEnglish(() => assert.equal(t('mt_note'), 'Titles translated automatically from Ukrainian.'));
  setLang('uk');
  assert.equal(t('mt_note'), '');
});

test('English dates read the American way, with 24-hour Kyiv time like the rest of the site', async () => {
  const { formatText } = await import('../../web/js/format.js');
  inEnglish(() => {
    const text = formatText('2026-12-27T18:00:00Z', { format: 'datetime' }).replace(/\s/g, ' ');
    assert.equal(text.replace(/[\u00a0\u202f]/g, ' '), '27 Dec 2026, 20:00'); // one style, always with the year
  });
});

test('English puts the currency first, Ukrainian last', async () => {
  const { formatText } = await import('../../web/js/format.js');
  const money = (n, unit, extra = {}, opts = {}) => formatText(n, { format: 'money', unit, ...extra }, opts);
  inEnglish(() => {
    assert.equal(money(51999, '$'), '$51,999');
    assert.equal(money(-250, '₴'), '-₴250');
    assert.equal(money(2.67, 'трлн ₴', { digits: 2 }), '₴2.67\u00a0trillion');
    assert.equal(money(26403, '₴/міс'), '₴26,403/mo');
    assert.equal(money(369.5e6, '₴', {}, { compact: true }), '₴369.5M');
    assert.equal(formatText(0.4, { format: 'change', unit: '₴', digits: 1 }), '+₴0.4');
    assert.equal(formatText('1,5 млн $', {}), '$1.5\u00a0million'); // an amount typed into a text value
    assert.equal(formatText('12 400 ₴/т', {}), '₴12,400/t');
    assert.equal(formatText(12.5, { format: 'number', unit: '%' }), '12.5\u00a0%'); // only money moves
  });
  assert.equal(money(51999, '$').replace(/\s/g, ' '), '51 999 $');
});

test('units and dates written in Ukrainian read in English', async () => {
  const { formatText } = await import('../../web/js/format.js');
  inEnglish(() => {
    assert.equal(formatText(1.5, { format: 'change', unit: 'п.п.' }), '+1.50\u00a0points');
    assert.equal(formatText(3, { format: 'number', unit: 'n.n.' }), '3\u00a0points');
    assert.equal(formatText(12400, { format: 'money', unit: '₴/т' }), '₴12,400/t');
    assert.equal(formatText('5 годин', {}), '5\u00a0hours');
    assert.equal(formatText('З 30 жовтня 2026', {}), 'From 30 October 2026'); // not "3 30 October 2026"
    assert.equal(formatText('Сільпо', {}), 'Сільпо'); // a name stays as written
  });
});
