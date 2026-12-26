// ⌘K: find a page or a source by meaning, in either language. Pages first, then sources; asking the
// copilot is one clear option at the end, never what Enter does by default.
import { get } from './api.js';
import { esc } from './format.js';
import { lang, pick, sourceName, t } from './i18n.js';
import { icon } from './icons.js';
import { hasOwnKey } from './ownkey.js';
import { loadSources, offReason } from './sources.js';
import { $, copilotClosed } from './ui.js';

const MAX_PAGES = 6;
const MAX_SOURCES = 6;
const SOURCES_AHEAD = 3; // sources that beat every page go first, but never so many that the pages fall off a phone screen
const LABELS = {
  uk: { pages: 'Сторінки', sources: 'Дані', more: 'Ще дані', ask: 'Запитати копілота', none: 'Нічого не знайшли. Спробуйте інше слово або запитайте копілота.' },
  en: { pages: 'Pages', sources: 'Data', more: 'More data', ask: 'Ask the copilot', none: 'Nothing found. Try another word, or ask the copilot.' },
};
let items = [];
let index = 0;
let cache = null;

/** Topics, pages, sources and the word ranker, loaded once: what search and the own-key copilot look through. */
export async function corpus() {
  if (cache) return cache;
  const [hubs, sources, words] = await Promise.all([get('/api/hubs'), loadSources(),
    fetch(new URL('./search_words.json', import.meta.url)).then((r) => r.json())]);
  const hubDetails = await Promise.all(hubs.map((h) => get(`/api/hubs/${encodeURIComponent(h.id)}`).catch(() => null)));
  const views = hubDetails.filter(Boolean).flatMap((h) => h.tiles.map((v) => ({ ...v, hub: h.id, topic: h.title, hubTitle: h.title })));
  cache = { hubs, views, sources, ranker: makeRanker(words) };
  return cache;
}

export const sourceHaystack = (s) => `${s.name} ${s.name_uk} ${s.publisher} ${s.publisher_uk || ''} ${s.business_value_uk || ''} ${(s.tags || []).join(' ')}`;

export const sourceDoc = (s) => ({ ...s, tags: s.tags, about: `${s.publisher || ''} ${s.publisher_uk || ''} ${s.business_value_uk || ''}` });
export const hasData = (s) => Boolean(s.state && s.state.total_records);
const publisher = (s) => (lang() === 'uk' && s.publisher_uk) || s.publisher || '';

/** Results for a query: pages, then sources, then the one "Ask" option. Empty query: the topics. */
export function match(query, c) {
  const q = String(query || '').trim();
  if (!q) return c.hubs.map((h) => ({ href: `#/t/${h.id}`, icon: h.icon, title: pick(h.title), sub: pick(h.summary) }));
  const foundPages = c.ranker.rank(c.views, PAGE_FIELDS, q).slice(0, MAX_PAGES);
  const pages = foundPages
    .map((v) => ({ href: `#/v/${v.id}`, icon: 'chart', title: pick(v.title), sub: [pick(v.hubTitle), v.summary && pick(v.summary)].filter(Boolean).join(' · '), group: 'pages' }));
  const shown = (s) => hasData(s) && !offReason(s);
  const foundSources = c.ranker.rank(c.sources.map(sourceDoc), SOURCE_FIELDS, q, shown).slice(0, MAX_SOURCES);
  const sources = foundSources
    .map((s) => ({ href: `#/s/${s.id}`, icon: 'book', title: sourceName(s), sub: [publisher(s), offReason(s) && t('off')].filter(Boolean).join(' · '), group: 'sources' }));
  // Where the site has no copilot for this reader, the last option is to ask with a key of their own.
  const own = copilotClosed();
  const ask = [{ ask: q, own, icon: own ? 'key' : 'chat', title: `${own ? t('own_key') : LABELS[lang()].ask}: «${q}»`, group: 'ask' }];
  // Enter opens the first result: a source that matches more of the words ("import duty") goes before the pages.
  // Only the sources that do (a place name: "outages Odesa"), at most a few: the page for the other words stays in sight.
  const pageHits = foundPages.map((v) => c.ranker.matched(v, PAGE_FIELDS, q));
  const sourceHits = foundSources.map((s) => c.ranker.matched(s, SOURCE_FIELDS, q));
  const pageWords = pageHits[0] || 0;
  const better = sourceHits.map((n, i) => (n > pageWords ? i : -1)).filter((i) => i >= 0);
  if (!better.length || !shown(foundSources[0]) || better[0] !== 0) return [...pages, ...sources, ...ask];
  if (!pages.length) return [...sources, ...ask];
  const ahead = better.slice(0, SOURCES_AHEAD);
  // Then the best page, still in sight on a phone; then the rest by matched words, so flat listings for "ціни на
  // квартири Київ" (3 of 3) stay above "Ціни на пальне" (1 of 3). Equal counts keep pages first, in the ranker's order.
  const rest = [
    ...pages.slice(1).map((p, i) => ({ item: p, hits: pageHits[i + 1] })),
    ...sources.map((s, i) => ({ item: { ...s, group: 'more' }, hits: sourceHits[i], i })).filter(({ i }) => !ahead.includes(i)),
  ].sort((a, b) => b.hits - a.hits).map(({ item }) => item);
  return [...ahead.map((i) => sources[i]), pages[0], ...rest, ...ask];
}

// ---- ranking: the browser copy of cloudflare/src/search.js (read openua/search.py), fed the same words
// (search_words.json, a copy of openua/search_words.json that a test keeps equal).
const MIN_STEM = 3;
const PREFIX_FACTOR = 0.8;
const SYNONYM_FACTOR = 0.9;
const COVERAGE_BONUS = 2.0;
const TOKEN = /[\p{L}\p{N}]+/gu;
const APOSTROPHES = /[’'ʼ`´]/g;
const CYRILLIC = /[а-яіїєґё]/;

export const PAGE_FIELDS = [['id', 3.0], ['title', 3.0], ['summary', 2.0], ['topic', 1.5]];
export const SOURCE_FIELDS = [['id', 3.0], ['name', 3.0], ['name_uk', 3.0], ['tags', 2.5], ['category', 1.5], ['about', 1.0]];

const normalize = (text) => String(text ?? '').toLowerCase().replace(APOSTROPHES, '').replaceAll('ё', 'е').replaceAll('ґ', 'г');
const tokens = (text) => normalize(text).match(TOKEN) || [];
const fieldText = (v) => (v && typeof v === 'object' ? (Array.isArray(v) ? v : Object.values(v)).filter(Boolean).join(' ') : String(v ?? ''));

/** A ranker over the given words file: {rank(items, fields, query, hasData)}. */
export function makeRanker(words) {
  const suffixes = Object.fromEntries(Object.entries(words.suffixes).map(([k, list]) => [k, [...list].sort((a, b) => b.length - a.length)]));
  const stem = (word) => {
    if (word.length <= MIN_STEM) return word;
    if (CYRILLIC.test(word)) return suffixes.cyrillic.reduce((w, s) => (w === word && word.endsWith(s) && word.length - s.length >= MIN_STEM ? word.slice(0, -s.length) : w), word);
    if (word.endsWith('ies') && word.length > 4) return `${word.slice(0, -3)}y`;
    if (word.endsWith('ss')) return word;
    return suffixes.latin.reduce((w, s) => (w === word && s !== 'ies' && word.endsWith(s) && word.length - s.length >= MIN_STEM ? word.slice(0, -s.length) : w), word);
  };
  const stopwords = new Set(words.stopwords.map(normalize));
  const groups = new Map();
  for (const group of words.synonyms) {
    const stems = new Set(group.flatMap((w) => tokens(w).map(stem)));
    for (const s of stems) groups.set(s, new Set([...(groups.get(s) || []), ...stems]));
  }
  const concepts = (query) => {
    const seen = new Set();
    return tokens(query).filter((t) => !stopwords.has(t) && (t.length >= 2 || /^\d$/.test(t))).map(stem)
      .filter((s) => !seen.has(s) && seen.add(s)).map((s) => ({ asked: s, alternatives: new Set([...(groups.get(s) || []), s]) }));
  };
  const match = (alt, token) => (token === alt || stem(token) === alt ? 1 : alt.length >= MIN_STEM && token.startsWith(alt) ? PREFIX_FACTOR : 0);
  const score = (doc, wanted) => {
    let total = 0;
    let matched = 0;
    for (const c of wanted) {
      let best = 0;
      for (const alt of c.alternatives) {
        if (!doc.hay.includes(alt)) continue;
        const factor = alt === c.asked ? 1 : SYNONYM_FACTOR;
        for (const [weight, list] of doc.fields) for (const t of list) best = Math.max(best, weight * match(alt, t) * factor);
      }
      if (best) { total += best + COVERAGE_BONUS; matched += 1; }
    }
    return [total, matched];
  };
  /** Items matching the query, best first (a cut-off drops weak matches far below the best). */
  const rank = (items, fields, query, hasData = null) => {
    const wanted = concepts(query);
    if (!wanted.length) return [];
    const scored = [];
    items.forEach((item, position) => {
      const parts = fields.map(([name, weight]) => [weight, tokens(fieldText(item[name]))]);
      const [total, matched] = score({ fields: parts, hay: parts.map(([, t]) => t.join(' ')).join(' ') }, wanted);
      if (total) scored.push([-total, -matched, hasData && hasData(item) ? -1 : 0, position, item]);
    });
    scored.sort((a, b) => a[0] - b[0] || a[1] - b[1] || a[2] - b[2] || a[3] - b[3]);
    return scored.map((row) => row[4]);
  };
  /** How many words of the query an item matches. */
  const matched = (item, fields, query) => {
    const parts = fields.map(([name, weight]) => [weight, tokens(fieldText(item[name]))]);
    return score({ fields: parts, hay: parts.map(([, t]) => t.join(' ')).join(' ') }, concepts(query))[1];
  };
  return { rank, concepts, matched };
}

/** One line of the results. Asking with the visitor's own key is private: the testers' script skips it. */
export const optionHtml = (it, i, selected) => `<button type="button" class="cmdk__item${it.ask ? ' cmdk__item--ask' : ''}" role="option" id="cmdk-${i}" aria-selected="${selected}" data-i="${i}"${it.ask && (it.own || hasOwnKey()) ? ' data-private' : ''}>${icon(it.icon, 'cmdk__icon')}<span class="cmdk__text"><span class="cmdk__title">${esc(it.title)}</span><span class="cmdk__sub">${esc(it.sub || '')}</span></span></button>`;

export function initSearch({ onAsk, onOwnKey }) {
  const root = $('#cmdk');
  const input = $('#cmdk-input');
  const list = $('#cmdk-results');
  /** Opens empty, or with a question already typed. */
  const open = async (query = '') => {
    root.classList.add('is-open');
    root.setAttribute('aria-hidden', 'false');
    document.documentElement.classList.add('is-locked');
    input.value = query;
    input.focus();
    try { draw(match(input.value, await corpus())); } catch (_) { list.innerHTML = ''; }
  };
  const close = () => {
    root.classList.remove('is-open');
    root.setAttribute('aria-hidden', 'true');
    document.documentElement.classList.remove('is-locked');
  };
  const draw = (next) => {
    items = next;
    index = items.length && !items[0].ask ? 0 : -1; // the best result is highlighted; "Ask" never by default
    const words = LABELS[lang()];
    let group = '';
    list.innerHTML = items.map((it, i) => {
      const heading = it.group && it.group !== group && it.group !== 'ask' ? `<p class="cmdk__group" role="presentation">${esc(words[it.group])}</p>` : '';
      const empty = it.ask && i === 0 ? `<p class="cmdk__empty">${esc(words.none)}</p>` : '';
      group = it.group || group;
      return `${heading}${empty}${optionHtml(it, i, i === index)}`;
    }).join('') || `<p class="cmdk__empty">${esc(t('no_results'))}</p>`;
  };
  const choose = (i) => {
    const it = items[i];
    if (!it) return;
    close();
    if (it.ask) (it.own ? onOwnKey : onAsk)(it.ask); else location.hash = it.href;
  };
  const move = (delta) => {
    if (!items.length) return;
    index = index < 0 ? (delta > 0 ? 0 : items.length - 1) : (index + delta + items.length) % items.length;
    list.querySelectorAll('.cmdk__item').forEach((el, i) => el.setAttribute('aria-selected', String(i === index)));
    list.querySelector(`#cmdk-${index}`)?.scrollIntoView({ block: 'nearest' });
  };
  input.addEventListener('input', async () => { try { draw(match(input.value, await corpus())); } catch (_) { /* offline */ } });
  input.addEventListener('keydown', (e) => {
    if (e.key === 'ArrowDown') { e.preventDefault(); move(1); }
    else if (e.key === 'ArrowUp') { e.preventDefault(); move(-1); }
    else if (e.key === 'Enter') { e.preventDefault(); if (index >= 0) choose(index); }
    else if (e.key === 'Escape') close();
  });
  list.addEventListener('click', (e) => { const b = e.target.closest('[data-i]'); if (b) choose(Number(b.dataset.i)); });
  root.addEventListener('click', (e) => { if (e.target.matches('[data-close]')) close(); });
  document.addEventListener('keydown', (e) => {
    if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === 'k') { e.preventDefault(); if (root.classList.contains('is-open')) close(); else open(); }
    else if (e.key === 'Escape' && root.classList.contains('is-open')) close();
  });
  return { open, close };
}
