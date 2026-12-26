// What period a number is FOR, in one quiet line: "November 2026  National Bank of Ukraine".
// The period comes from the data itself (the view's as_of, see docs/VIEWS_SCHEMA.md); a page that does not
// declare one shows when its source was last checked, and says "checked", never "updated". A monthly figure
// can be weeks old and still the newest there is, so every line also says how long ago we looked.
import { ago, formatDate, formatDateTime } from './format.js';
import { isBehind, lastCheck } from './fresh.js';
import { lang, t } from './i18n.js';

const MONTHS = {
  uk: ['січень', 'лютий', 'березень', 'квітень', 'травень', 'червень', 'липень', 'серпень', 'вересень', 'жовтень', 'листопад', 'грудень'],
  en: ['January', 'February', 'March', 'April', 'May', 'June', 'July', 'August', 'September', 'October', 'November', 'December'],
};
const ROMAN = ['I', 'II', 'III', 'IV'];
const KYIV_DAY = new Intl.DateTimeFormat('en-CA', { timeZone: 'Europe/Kyiv', year: 'numeric', month: '2-digit', day: '2-digit' });

/** "листопад 2026", "Q3 2026", "24 Dec 2026", … from {value, precision}. */
export function formatPeriod(asOf) {
  if (!asOf || !asOf.value) return '';
  const value = String(asOf.value);
  const uk = lang() === 'uk';
  switch (asOf.precision) {
    case 'month': {
      const [year, month] = value.split('-');
      return `${MONTHS[uk ? 'uk' : 'en'][Number(month) - 1] || month} ${year}`;
    }
    case 'quarter': {
      const [year, q] = value.split('-Q');
      return uk ? `${ROMAN[Number(q) - 1]} квартал ${year}` : `Q${q} ${year}`;
    }
    case 'year': return value;
    case 'day': return formatDate(value);
    default: return formatDateTime(value); // time, live
  }
}

/** The publisher's short name in the reader's language, and how many others the number is drawn from. */
export function publisherName(source) {
  if (!source) return '';
  const name = (lang() === 'uk' && source.name_uk) || source.name || '';
  if (!source.more) return name;
  return lang() === 'uk' ? `${name} і ще ${source.more}` : `${name} + ${source.more} more`;
}

const isTomorrowOrLater = (asOf, now) => asOf.precision === 'day' && String(asOf.value) > KYIV_DAY.format(new Date(now));
// Only the National Bank sets a rate the evening before the day it is for: any other day ahead is "from".
const OFFICIAL_RATES = new Set(['nbu-exchange-rates']);

/** "checked 4 min ago". */
export const checkedText = (at, now = Date.now()) => `${t('checked_at')} ${ago(at, now)}`;

/**
 * {when, who, text, stale, checked} for a headline or block payload, or null when there is nothing to say.
 * `checked` = {id, at}: the source, and when it was last checked (the page writes "checked 4 min ago" and
 * keeps it ticking). `text` adds the publisher; `date` is the period alone, or the date of the check without one,
 * for a citation or a CSV.
 */
export function dateLine(item, now = Date.now()) {
  if (!item) return null;
  const who = publisherName(item.source);
  const asOf = item.as_of;
  const dated = Boolean(asOf && asOf.value && asOf.precision !== 'live');
  const checkedId = item.checked_source || item.source?.id; // a live number names the source checked longest ago
  const at = lastCheck(checkedId, item.checked || (asOf && !dated ? asOf.value : null) || item.updated);
  let text;
  let stale = Boolean(item.stale);
  if (dated) {
    const period = formatPeriod(asOf);
    if (asOf.since) text = `${t('since')} ${period}`;
    else if (stale) text = `${t('latest_published')}: ${period}`;
    else if (isTomorrowOrLater(asOf, now)) text = `${t(OFFICIAL_RATES.has(item.source?.id) ? 'rate_for' : 'from_day')} ${period}`;
    else text = period;
  } else {
    if (at) text = `${t('checked_at')} ${formatDateTime(at)}`;
    if (!asOf) stale = stale || isBehind(item.behind, now);
  }
  const line = [text, who].filter(Boolean).join(' · ');
  if (!line) return null;
  return { when: dated ? text : '', who, text: line, date: text || '', stale, checked: at ? { id: checkedId || '', at } : null };
}
