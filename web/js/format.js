// Turning values into words and numbers people read. Never prints a raw object.
import { lang, locale, pick, t } from './i18n.js';

export const esc = (value) => String(value ?? '').replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));

export function toNumber(value) {
  if (typeof value === 'number') return Number.isFinite(value) ? value : null;
  if (typeof value !== 'string') return null;
  const cleaned = value.replace(/\s| /g, '').replace(',', '.');
  const n = Number(cleaned);
  return cleaned !== '' && Number.isFinite(n) ? n : null;
}

export function toDate(value) {
  if (value == null || value === '') return null;
  if (typeof value === 'number') return new Date(value > 1e12 ? value : value * 1000);
  const text = String(value).trim();
  const dmy = text.match(/^(\d{1,2})[./-](\d{1,2})[./-](\d{4})/);
  if (dmy) return new Date(Date.UTC(Number(dmy[3]), Number(dmy[2]) - 1, Number(dmy[1]))); // calendar date, not local midnight
  const iso = /^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}(:\d{2}(\.\d+)?)?$/.test(text) ? `${text}Z` : text; // server times are UTC
  const d = new Date(iso);
  return Number.isNaN(d.getTime()) ? null : d;
}

export function ago(value, now = Date.now()) {
  const d = toDate(value);
  if (!d) return t('never');
  const s = Math.round((now - d.getTime()) / 1000);
  if (s < 60) return t('just_now');
  if (s < 3600) return `${Math.round(s / 60)} ${t('min')} ${t('ago')}`;
  if (s < 86400) return `${Math.round(s / 3600)} ${t('h')} ${t('ago')}`;
  if (s < 86400 * 45) return `${Math.round(s / 86400)} ${t('d')} ${t('ago')}`;
  return formatDate(d);
}

/** "24 грудня 2026" / "24 Dec 2026": one date style across the site, always with the year, in Kyiv time. */
export function formatDate(value, withTime = false) {
  const d = value instanceof Date ? value : toDate(value);
  if (!d) return String(value ?? '');
  const uk = lang() === 'uk';
  // Ukrainian data, Ukrainian calendar: every date and time in Kyiv time, wherever the reader is.
  const parts = new Intl.DateTimeFormat(uk ? 'uk-UA' : 'en-GB', { day: 'numeric', month: uk ? 'long' : 'short', year: 'numeric', timeZone: DISPLAY_TZ }).formatToParts(d);
  const part = (type) => parts.find((x) => x.type === type)?.value ?? '';
  const month = uk ? part('month') : part('month').slice(0, 3); // "Sep", not en-GB's "Sept"
  const day = `${part('day')} ${month} ${part('year')}`; // no "р." and no comma, whatever the browser's ICU says
  return withTime ? `${day}, ${clock(d)}` : day;
}

const clock = (d) => d.toLocaleTimeString(locale(), { hour: '2-digit', minute: '2-digit', hourCycle: 'h23', timeZone: DISPLAY_TZ });

/** "24 грудня 2026, 18:05" / "24 Dec 2026, 18:05", in Kyiv time; empty for no date. */
export function formatDateTime(value) {
  const d = value instanceof Date ? value : toDate(value);
  return d ? formatDate(d, true) : '';
}

/** The catalog says what a source holds, then why it matters ("… — for pricing deals"). A reader needs the first part. */
export const whatItIs = (text) => String(text || '').split(' — ')[0].replace(/[\s.]+$/, '');

export function cadence(seconds) {
  if (!seconds) return '';
  if (seconds < 3600) return `${t('every')} ${Math.round(seconds / 60)} ${t('min')}`;
  if (seconds === 3600) return t('hourly');
  if (seconds < 86400) return `${t('every')} ${Math.round(seconds / 3600)} ${t('h')}`;
  if (seconds === 86400) return t('daily');
  if (seconds === 604800) return t('weekly');
  return `${t('every')} ${Math.round(seconds / 86400)} ${t('d')}`;
}

function number(n, digits, compact) {
  const abs = Math.abs(n);
  if (compact && abs >= 1e6) {
    return new Intl.NumberFormat(locale(), { notation: 'compact', maximumFractionDigits: abs >= 1e9 ? 1 : 1 }).format(n);
  }
  const max = digits ?? (abs >= 1000 ? 0 : abs >= 10 ? 2 : 2);
  const min = digits ?? 0;
  return new Intl.NumberFormat(locale(), { minimumFractionDigits: Math.min(min, max), maximumFractionDigits: max }).format(n);
}

const DISPLAY_TZ = 'Europe/Kyiv';
const NULLISH = new Set(['null', 'none', 'n/a', 'nan', 'undefined']);
const UNITS = { Y: ['р.', 'yr'], M: ['міс.', 'mo'], D: ['дн.', 'd'] };

/** 'P14Y0M0D' -> '14 р.' ; not a duration -> null. */
function isoDuration(text) {
  const m = /^P(?:(\d+)Y)?(?:(\d+)M)?(?:(\d+)D)?$/.exec(text);
  if (!m || text === 'P') return null;
  const idx = lang() === 'uk' ? 0 : 1;
  const parts = [['Y', m[1]], ['M', m[2]], ['D', m[3]]].filter(([, n]) => n && Number(n) > 0).map(([u, n]) => `${Number(n)} ${UNITS[u][idx]}`);
  return parts.length ? parts.join(' ') : null;
}

/** 'active_tendering' / 'activeTendering' / 'ACTIVE' -> 'Active tendering'. */
export function humanCode(value) {
  const text = String(value ?? '').trim();
  if (!text) return '—';
  const spaced = text.replace(/([a-zа-яії])([A-ZА-ЯІЇ])/g, '$1 $2').replace(/[._-]+/g, ' ').trim().toLowerCase();
  return spaced.charAt(0).toUpperCase() + spaced.slice(1);
}

// Periods the data writes in Ukrainian ("серпень 2026", "II кв. 2026", "січень–липень 2026").
// Whole month words only, so a surname like "Пилипенко" is never touched.
const MONTH_FORMS = [
  ['січень', 'січня'], ['лютий', 'лютого'], ['березень', 'березня'], ['квітень', 'квітня'], ['травень', 'травня'], ['червень', 'червня'],
  ['липень', 'липня'], ['серпень', 'серпня'], ['вересень', 'вересня'], ['жовтень', 'жовтня'], ['листопад', 'листопада'], ['грудень', 'грудня'],
];
const MONTHS_EN = ['January', 'February', 'March', 'April', 'May', 'June', 'July', 'August', 'September', 'October', 'November', 'December'];
const MONTH_RE = new RegExp(`(?<![\\p{L}])(${MONTH_FORMS.flat().join('|')})(?![\\p{L}])`, 'giu');
const PERIOD_WORD = new RegExp(`(?<![\\p{L}])(${MONTH_FORMS.flat().join('|')})(?![\\p{L}])|кв\\.|півріччя|з початку року`, 'iu');
function englishPeriod(text) {
  return text
    .replace(MONTH_RE, (m) => MONTHS_EN[MONTH_FORMS.findIndex((forms) => forms.includes(m.toLowerCase()))] || m)
    .replace(/(?<![\p{L}])(IV|III|II|I)\s*кв\./gu, (_, q) => `Q${{ I: 1, II: 2, III: 3, IV: 4 }[q]}`)
    .replace(/(?<![\p{L}])(I|II)\s*півріччя/gu, (_, h) => `H${h === 'I' ? 1 : 2}`)
    .replace(/з початку року/giu, 'year to date')
    .replace(/(?<![\p{L}])[Зз](?=\s+\d)/gu, 'From') // "З 30 жовтня 2026": that З is "from", not a 3
    .replace(/(?<![\p{L}])по(?=\s+\d)/gu, 'to')
    .replace(/(\d{4})\s*р\./gu, '$1');
}

// Units are written once, in Ukrainian; the English UI translates the common words.
const UNIT_EN = {
  'осіб': 'people', 'особи': 'people', 'людей': 'people', 'дітей': 'children', 'збоїв': 'outages', 'місць': 'places',
  'компаній': 'companies', 'абонентів': 'subscribers', 'шт': 'pcs', 'т': 't', 'га': 'ha', 'год': 'h',
  'хв': 'min', 'дн': 'days', 'днів': 'days', 'тендерів': 'tenders', 'вакансій': 'vacancies',
  'МВт': 'MW', 'кВт': 'kW', 'млн': 'million', 'млрд': 'billion', 'трлн': 'trillion', 'тис': 'thousand', 'л': 'l', 'кг': 'kg', 'міс': 'mo', 'рік': 'yr',
  'м': 'm', 'км': 'km', 'с': 's', 'сек': 's', 'Мбіт': 'Mbit', 'Гбіт': 'Gbit', 'грн': 'UAH', 'пунктів': 'points', 'балів': 'points',
  'годин': 'hours', 'години': 'hours', 'година': 'hour', 'років': 'years', 'роки': 'years', 'авт': 'vehicles', 'пар': 'pairs',
  'номерів': 'numbers', 'маршрутів': 'routes', 'од': 'units', 'ДТП': 'crashes', 'пас': 'passenger', 'екв': 'eq.', 'добу': 'day',
  'ВВП': 'GDP', 'нЗв': 'nSv', 'мкР': 'μR', 'мкг': 'μg', 'г': 'g', 'дм': 'dm', 'см': 'cm', 'МБ': 'MB', 'ГВт': 'GW', 'тонн': 't',
};
// Whole units that are not word by word: percentage points (also seen half-transliterated as "n.n.").
const UNIT_WHOLE_EN = { 'п.п.': 'points', 'п. п.': 'points', 'n.n.': 'points', 'в.п.': 'points', '% ВВП': '% of GDP' };

/** A unit in the reader's language ("млрд ₴" -> "billion UAH" stays "billion ₴"; "п.п." -> "points"). */
export function unitText(unit) {
  if (lang() !== 'en') return unit;
  const whole = UNIT_WHOLE_EN[String(unit).trim()];
  if (whole) return whole;
  // "дн." / "тис." — a trailing abbreviation dot goes with the word it belongs to
  return String(unit).replace(/\p{L}+\.?/gu, (word) => UNIT_EN[word.replace(/\.$/, '')] ?? word);
}

// English puts the currency first ("$51,999", "₴2.67 trillion", "₴35/l"); Ukrainian keeps it last ("51 999 $").
const CURRENCY = /[₴$€£]/;

/** A formatted number (no sign) with its unit, in the reader's word order. */
function withUnit(digits, unit, sign = '') {
  // A unit is one piece: "thousand t" never ends a line at "thousand" (stat boxes may still wrap after the number, ui.js).
  const words = unit ? unitText(unit).trim().replace(/\s+/g, '\u00a0') : '';
  const currency = lang() === 'en' ? CURRENCY.exec(words)?.[0] : null;
  if (!currency) return `${sign}${digits}${words ? `\u00a0${words}` : ''}`;
  const rest = words.replace(currency, '').trim();
  const gap = rest && !rest.startsWith('/') ? '\u00a0' : '';
  return `${sign}${currency}${digits}${gap}${rest}`;
}

/** "12 400" / "1,5" typed the Ukrainian way -> "12,400" / "1.5". */
const englishDigits = (text) => text.replace(/,(?=\d{1,2}$)/, '.').replace(/[\s\u00a0\u202f](?=\d{3})/g, ',');

// An amount written into a text value ("12 400 ₴/т", "5 годин"): its unit is translated like any unit.
const AMOUNT_TEXT = /^([+\u2212-]?[\d\s\u00a0\u202f.,]*\d)\s*([^\d\s].{0,24})$/u;

// Everyday words people type, mapped to the words the data uses (keys and values are word stems).
const SYNONYMS = {
  бензин: ['пальн', 'азс', 'а-95', 'дизел'], пальн: ['бензин', 'азс', 'дизел'], азс: ['пальн', 'бензин'],
  курс: ['валют'], валют: ['курс'], долар: ['курс', 'валют'], євро: ['курс', 'валют'],
  бірж: ['акці', 'фондов', 'пфтс'], акці: ['бірж', 'фондов', 'пфтс'],
  тендер: ['закупівл', 'prozorro', 'прозорро'], закупівл: ['тендер', 'prozorro'], prozorro: ['тендер', 'закупівл', 'прозорро'],
  прозорро: ['prozorro', 'тендер', 'закупівл'], зарплат: ['заробітн', 'вакансі'], робот: ['вакансі', 'зарплат'],
  світл: ['відключ', 'електроенерг'], тривог: ['тривог'], продукт: ['сільпо', 'кошик', 'харчов'],
};
const ENDINGS = /(ами|ями|ого|ому|ими|ові|еві|ях|ах|ів|їв|ою|ею|ам|ям|ий|ій|ої|их|им|ом|ем|ти|ть|а|я|и|і|ї|у|ю|е|о|ь)$/u;

/** Drop a Ukrainian ending so "валюта", "валюти", "валют" all meet at "валют" (never below 4 letters). */
function stem(word) {
  const cut = word.replace(ENDINGS, '');
  return cut.length >= 4 ? cut : word;
}

/** Case-insensitive search: every query word (or a synonym) must start a word in the text ("курс" ≠ "конкурс"). */
export function searchMatch(query, text) {
  const words = String(query || '').toLowerCase().split(/[\s,.;:!?«»"'()\-–—/]+/).filter(Boolean).map(stem);
  if (!words.length) return true;
  const hay = ` ${String(text || '').toLowerCase().replace(/[«»"'()\-–—/,.;:]+/g, ' ')}`;
  return words.every((w) => [w, ...(SYNONYMS[w] || [])].some((v) => hay.includes(` ${v}`)));
}

/** Plain text for a value described by a field spec {format, unit, digits, map}. */
export function formatText(value, field = {}, { compact = false } = {}) {
  if (value == null || value === '' || (typeof value === 'string' && NULLISH.has(value.trim().toLowerCase()))) return '—';
  if (field.map && field.map[String(value)]) return pick(field.map[String(value)]);
  switch (field.format) {
    case 'money':
    case 'number': {
      const n = toNumber(value);
      return n == null ? String(value) : withUnit(number(Math.abs(n), field.digits, compact), field.unit, n < 0 ? '-' : '');
    }
    case 'percent': {
      const n = toNumber(value);
      return n == null ? String(value) : `${number(n, field.digits ?? 1, false)} %`;
    }
    case 'change': {
      const n = toNumber(value);
      if (n == null) return String(value);
      return withUnit(number(Math.abs(n), field.digits ?? 2, false), field.unit, n > 0 ? '+' : n < 0 ? '−' : '');
    }
    case 'date': return formatDate(value);
    case 'datetime': return formatDate(value, true);
    case 'ago': return ago(value);
    case 'code': return humanCode(value);
    default: {
      if (typeof value === 'object') return '—';
      if (typeof value === 'number') {
        // A number in a text slot still reads as a number: grouped digits, at most 2 decimals.
        // Whole numbers that look like years (1900–2100) stay as written.
        if (Number.isInteger(value) && value >= 1900 && value <= 2100) return String(value);
        return withUnit(number(Math.abs(value), Number.isInteger(value) ? 0 : undefined, compact), field.unit, value < 0 ? '-' : '');
      }
      const text = String(value).trim();
      const duration = isoDuration(text);
      if (duration) return duration;
      if (lang() === 'en' && PERIOD_WORD.test(text)) return englishPeriod(text);
      const amount = lang() === 'en' && CYRILLIC.test(text) ? AMOUNT_TEXT.exec(text) : null;
      if (amount) return withUnit(englishDigits(amount[1]), amount[2]);
      if (/^\d{4}-\d{2}-\d{2}(T\d{2}:\d{2}(:\d{2}(\.\d+)?)?(Z|[+-]\d{2}:?\d{2})?)?$/.test(text)) return formatDate(text);
      if (/^\d{1,2}[./-]\d{1,2}[./-]\d{4}$/.test(text)) return formatDate(text); // 24-09-2001 / 24.09.2001
      return text.length > 240 ? `${text.slice(0, 240)}…` : text;
    }
  }
}

const PAGE_LINK = /^#\/v\/[a-z0-9]+(?:-[a-z0-9]+)*$/;

/** HTML for a value: links become an "Open" anchor (with ↗ when it leaves the site); changes carry a direction class. */
/** "₴1,447": the sign in a span of its own, so big numbers can keep it off the first digit (styles.css .num-cur). */
const spacedCurrency = (html) => html.replace(/([₴$€£])(?=\d)/, '<span class="num-cur">$1</span>');

export function formatHtml(value, field = {}, opts = {}) {
  if (field.format === 'link') {
    const url = String(value || '');
    if (PAGE_LINK.test(url)) return `<a class="link" href="${esc(url)}">${esc(t('open'))}</a>`; // a page of this site
    return /^https?:\/\//i.test(url) ? `<a class="link" href="${esc(url)}" target="_blank" rel="noopener">${esc(t('open'))} ↗</a>` : '';
  }
  if (field.format === 'change') {
    const n = toNumber(value);
    const dir = n > 0 ? 'up' : n < 0 ? 'down' : 'flat';
    // Colour only when the page says which direction is good news (a price rise is not "green").
    const tone = !field.better || dir === 'flat' ? 'neutral' : (field.better === dir ? 'good' : 'bad');
    const arrow = dir === 'up' ? '↑\u00a0' : dir === 'down' ? '↓\u00a0' : '';
    return `<span class="change change--${tone}">${arrow}${spacedCurrency(esc(formatText(value, field, opts)))}</span>`;
  }
  return spacedCurrency(esc(formatText(value, field, opts)));
}

// ------------------------------------------------------------------ data text in English mode
const CYRILLIC = /[\u0400-\u04ff]/;

/** The value to show for `key`: its English stand-in (`<key>__en`) in English mode, else the original. */
export function localValue(row, key) {
  const value = row ? row[key] : undefined;
  const en = lang() === 'en' && row ? row[`${key}__en`] : undefined;
  return en != null && en !== '' ? { value: en, original: value } : { value, original: null };
}

/** Plain text of a data value in the reader's language. */
export function dataText(row, key, field = {}, opts = {}) {
  return formatText(localValue(row, key).value, field, opts);
}

/** HTML of a data value: a translation carries its original as a tooltip; Ukrainian left in English mode is lang="uk". */
export function dataHtml(row, key, field = {}, opts = {}) {
  const { value, original } = localValue(row, key);
  const html = formatHtml(value, field, opts);
  if (original != null) return `<span title="${esc(original)}">${html}</span>`;
  return wrapUk(html);
}

/** Mark already-escaped text that is still Ukrainian in English mode, so screen readers and fonts know. */
export function wrapUk(html) {
  return lang() === 'en' && CYRILLIC.test(html) && !html.includes('<') ? `<span lang="uk">${html}</span>` : html;
}

export const isNumeric = (field) => ['money', 'number', 'percent', 'change'].includes(field?.format);
export { lang };
