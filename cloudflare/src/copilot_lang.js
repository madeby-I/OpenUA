// The copilot's language: the Worker's copy of openua/copilot_lang.py (read its docstring). Tool results
// reach the model in the reader's language, the prompt ends with today and the page language, and source
// chips name the publisher first. Change both together.

const EN = '__en';
const MONTHS = ['January', 'February', 'March', 'April', 'May', 'June', 'July', 'August', 'September', 'October', 'November', 'December'];

export const pickLang = (lang) => (lang === 'en' ? 'en' : 'uk');

const isBilingual = (v) => {
  const keys = Object.keys(v);
  return keys.length > 0 && keys.every((k) => (k === 'uk' || k === 'en') && (v[k] === null || typeof v[k] === 'string'));
};

/** A copy in one language: `x` becomes `x__en` in English, {uk, en} labels are picked, twins dropped. */
export function localize(payload, lang) {
  const l = pickLang(lang);
  if (Array.isArray(payload)) return payload.map((v) => localize(v, l));
  if (!payload || typeof payload !== 'object') return payload;
  if (isBilingual(payload)) return payload[l] || payload.uk || payload.en || '';
  const out = {};
  for (const [key, value] of Object.entries(payload)) {
    if (key.endsWith(EN) || key === 'machine_translated') continue;
    const twin = payload[key + EN];
    out[key] = l === 'en' && twin !== undefined && twin !== null && twin !== '' ? twin : localize(value, l);
  }
  return out;
}

/** A JSON tool result in one language; text that is not JSON passes through unchanged. */
export function localizeText(text, lang) {
  try {
    return JSON.stringify(localize(JSON.parse(text), lang));
  } catch (_) {
    return text;
  }
}

/** The uncached tail of the system prompt: today in Kyiv and the page language. */
export function contextLine(lang, now = new Date()) {
  const part = (type) => new Intl.DateTimeFormat('en-GB', { timeZone: 'Europe/Kyiv', [type]: 'numeric', hourCycle: 'h23' })
    .formatToParts(now).find((p) => p.type === type).value;
  const [day, month, year] = [part('day'), Number(part('month')), part('year')];
  const time = new Intl.DateTimeFormat('en-GB', { timeZone: 'Europe/Kyiv', hour: '2-digit', minute: '2-digit', hourCycle: 'h23' }).format(now);
  return `Now: ${day} ${MONTHS[month - 1]} ${year}, ${time} Kyiv time. The page the person is on is in ${pickLang(lang) === 'en' ? 'English' : 'Ukrainian'}.`;
}

const WORD = /[\p{L}\p{N}]+/gu;
const words = (text) => String(text || '').toLowerCase().match(WORD) || [];
const initials = (publisher) => (String(publisher).match(/[\p{L}]+/gu) || [])
  .filter((w) => w.length > 2 || w[0] !== w[0].toLowerCase()).map((w) => w[0]).join('').toLowerCase();

/** Publisher first ("Minfin · Fuel prices"), unless the name already names it by first word or initials. */
export function chipName(name, publisher = '') {
  const n = String(name || '').trim();
  const p = String(publisher || '').trim();
  const pw = words(p);
  if (!pw.length) return n;
  const inName = new Set(words(n));
  return inName.has(pw[0]) || inName.has(initials(p)) ? n : `${p} · ${n}`;
}
