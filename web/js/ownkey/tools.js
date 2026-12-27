// What the own-key copilot can look at: only the public JSON every page of this site is drawn from. The
// tools have the names of the site's own copilot (cloudflare/src/copilot.js). Their results are short on
// purpose, values as the page prints them and long lists cut, because the visitor pays for every token.
import { get } from '../api.js';
import { formatPeriod } from '../dates.js';
import { cadence, dataText, formatDateTime, localValue } from '../format.js';
import { lastCheck } from '../fresh.js';
import { lang, pick, sourceName } from '../i18n.js';
import { PAGE_FIELDS, SOURCE_FIELDS, corpus, hasData, sourceDoc } from '../search.js';
import { loadChecks } from '../sources.js';
import { chipName, localize } from './copilot_lang.js';
import { LIST_LIMIT, RECORDS_SHOWN, SEARCH_LIMIT } from './rules.js';

export const RESULT_CHARS = 12_000; // half of what the site's own copilot reads at once
const LIST_VIEWS_LIMIT = 12;
const SAMPLE_RECORDS = 3;
const TOP_SOURCES = 10;

// ------------------------------------------------------------------ values as people see them
const plain = (text) => String(text).replace(/[\u00a0\u202f]/g, ' ');
const kyivTime = (value) => (value ? `${plain(formatDateTime(value))} Kyiv` : '');

/** A value the way the page prints it ("44.82 ₴", "25 Dec 2026"); times are marked Kyiv; links stay whole. */
function cell(row, key, field = {}) {
  const { value } = localValue(row, key);
  if (value === null || value === undefined || value === '') return '';
  if (field.format === 'link') return String(value).slice(0, 300);
  if (field.format === 'datetime' || field.format === 'ago') return kyivTime(value);
  return plain(dataText(row, key, field));
}

const TIMESTAMP = /^\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}(:\d{2}(\.\d+)?)?$/;

/** Raw records keep their own fields; bare timestamps are UTC, so they are turned into Kyiv time (as openua/copilot.py). */
export function inKyiv(value) {
  if (Array.isArray(value)) return value.map(inKyiv);
  if (value && typeof value === 'object') return Object.fromEntries(Object.entries(value).map(([k, v]) => [k, inKyiv(v)]));
  return typeof value === 'string' && TIMESTAMP.test(value) ? kyivTime(value.replace(' ', 'T')) : value;
}

/** JSON short enough to pay for: the longest of `lists` ({rows}) is halved until it fits, and says how long it was. */
function fit(result, lists = []) {
  let text = JSON.stringify(result);
  while (text.length > RESULT_CHARS) {
    const longest = lists.filter((l) => l.rows.length > 1).sort((a, b) => JSON.stringify(b.rows).length - JSON.stringify(a.rows).length)[0];
    if (!longest) return `${text.slice(0, RESULT_CHARS - 7)}… [cut]`;
    longest.rows_in_full ??= longest.rows.length;
    longest.rows = longest.rows.slice(0, Math.ceil(longest.rows.length / 2));
    text = JSON.stringify(result);
  }
  return text;
}

/** One public page of JSON. A missing one is the model's mistake (a wrong id), anything else is the site's. */
async function page(path, missing) {
  try {
    return await get(path);
  } catch (error) {
    throw new Error(error.status === 404 ? missing : 'this part of the site did not load; try once more or use another source');
  }
}

/**
 * The address of a page or a source, only for a name in the lists this page already holds. The model writes the
 * name, and it could write the visitor's question there: a name we do not know is never asked from our server.
 */
async function addressOf(kind, id) {
  const known = (await corpus())[kind];
  if (!known.some((item) => item.id === id)) throw new Error(`unknown ${kind === 'views' ? 'page' : 'source'} ${id}`);
  return `/api/${kind}/${encodeURIComponent(id)}`;
}

const own = (item, key) => (lang() === 'uk' && item[`${key}_uk`]) || item[key] || '';

// ------------------------------------------------------------------ the tools
async function listSources({ q = '', category = '' }) {
  const { sources, ranker } = await corpus();
  const wanted = category.trim().toLowerCase();
  const inCategory = wanted ? sources.filter((s) => String(s.category).toLowerCase() === wanted) : sources;
  const byWords = ranker.concepts(q).length > 0;
  const found = byWords ? ranker.rank(inCategory.map(sourceDoc), SOURCE_FIELDS, q, hasData) : inCategory;
  const list = {
    rows: found.slice(0, byWords ? SEARCH_LIMIT : LIST_LIMIT)
      .map((s) => [s.id, sourceName(s), own(s, 'publisher'), s.category, s.state?.total_records || 0, kyivTime(lastCheck(s.id, s.state?.last_success_at))]),
  };
  const result = { total: found.length, columns: ['source_id', 'name', 'publisher', 'category', 'records', 'last_checked'], sources: list };
  if (found.length > list.rows.length) result.hint = byWords ? 'The best matches. Change the words, or give a category, to see others.' : 'Cut. Use q (key words) and/or category.';
  return fit(result, [list]);
}

async function listViews({ q = '' }) {
  const { views, ranker } = await corpus();
  const found = q.trim() ? ranker.rank(views, PAGE_FIELDS, q).slice(0, LIST_VIEWS_LIMIT) : views;
  const list = { rows: found.map((v) => [v.id, v.topic?.en || pick(v.topic), v.title?.uk || pick(v.title), v.summary?.en || pick(v.summary)]) };
  return fit({ columns: ['view_id', 'topic', 'title', 'summary'], pages: list }, [list]);
}

/** The columns a block shows, in the page's order: a table's fields, or the parts of a card. */
function columnsOf(block) {
  const { card } = block;
  if (!card) return (block.fields || []).map((f) => ({ key: f.key, name: pick(f.label) || f.key, field: f }));
  const text = (key, name) => (key ? [{ key, name, field: { format: 'text' } }] : []);
  const spec = (field, name) => (field ? [{ key: field.key, name: pick(field.label) || name, field }] : []);
  return [...text(card.title, 'title'), ...text(card.subtitle, 'subtitle'), ...spec(card.value, 'value'), ...spec(card.date, 'date'),
    ...spec(card.badge, 'kind'), ...(card.meta || []).flatMap((m) => spec(m, m.key)), ...(card.link ? [{ key: card.link, name: 'link', field: { format: 'link' } }] : [])];
}

/** What a figure is for, when it was checked, and whether it is older than usual: the line under it on the page. */
function dated(item) {
  const live = !item.as_of || item.as_of.precision === 'live';
  const checked = lastCheck(item.checked_source || item.source?.id, item.checked); // the page's own time is a floor
  return {
    ...(live ? {} : { period: plain(formatPeriod(item.as_of)) }),
    ...(checked ? { checked: kyivTime(checked) } : {}),
    ...(item.stale ? { older_than_usual: true } : {}),
    ...(item.source ? { publisher: own(item.source, 'name') } : {}),
  };
}

async function readView({ view_id: id }) {
  const view = await page(await addressOf('views', id), `unknown page ${id}`);
  const { headline } = view;
  const blocks = (view.blocks || []).map((block) => {
    const about = { title: pick(block.title), ...(block.note ? { note: pick(block.note) } : {}) };
    if (block.unavailable) return { ...about, unavailable: true, rows: [] };
    const columns = columnsOf(block);
    return { ...about, ...dated(block), columns: columns.map((c) => c.name), rows: (block.rows || []).map((r) => columns.map((c) => cell(r, c.key, c.field))) };
  });
  return fit({
    title: pick(view.title), summary: pick(view.summary),
    ...(headline ? { headline: { what: pick(headline.caption), value: cell(headline, 'value', headline.field), ...dated(headline) } } : {}),
    blocks, sources: (view.sources || []).map((s) => s.id),
  }, blocks);
}

async function describeSource({ source_id: id }) {
  const s = await page(await addressOf('sources', id), `unknown source ${id}`);
  const { state = {}, policy = {} } = s;
  const sample = { rows: (s.sample || []).slice(0, SAMPLE_RECORDS).map((r) => inKyiv(localize(r.data ?? r, lang()))) };
  return fit({
    id: s.id, name: sourceName(s), publisher: own(s, 'publisher'), about: own(s, 'business_value'), website: s.website, docs: s.docs_url,
    licence: own(s, 'license'), published: s.upstream_refresh, we_check: cadence(s.check_seconds), status: s.status, records: state.total_records || 0,
    last_checked: kyivTime(lastCheck(s.id, state.last_success_at)), last_changed: kyivTime(state.last_change_at),
    ...(s.fetchable === false ? { not_fetched_because: s.fetchable_reason } : {}), ...(policy.reason ? { not_shown_because: pick(policy.reason) } : {}),
    ...(s.notes ? { notes: s.notes } : {}), fields: (s.schema || []).map((c) => c.column), sample,
  }, [sample]);
}

/** A record of a source page's preview as {label: value}. */
function previewRecord(item, titleField) {
  const record = { [pick(titleField?.label) || 'title']: cell(item, 'title', titleField || {}) };
  const add = (part, name) => {
    const value = part ? cell(part, 'value', part) : '';
    if (value) record[pick(part.label) || name] = value;
  };
  for (const slot of ['subtitle', 'value', 'date', 'badge']) add(item[slot], slot);
  (item.meta || []).forEach((part, i) => add(part, `more_${i + 1}`));
  add(item.link && { ...item.link, format: 'link' }, 'link');
  return record;
}

async function getRecords({ source_id: id, limit = RECORDS_SHOWN, q = '' }) {
  const at = await addressOf('sources', id);
  const [s, preview] = await Promise.all([page(at, `unknown source ${id}`), page(`${at}/preview`, `unknown source ${id}`)]);
  const needle = q.trim().toLowerCase();
  const wanted = (record) => !needle || JSON.stringify(record).toLowerCase().includes(needle);
  const shown = (preview.items || []).map((item) => previewRecord(item, preview.title_field)).filter(wanted);
  const raw = (s.sample || []).map((r) => inKyiv(localize(r.data ?? r, lang()))).filter(wanted);
  const latest = { rows: shown.slice(0, Math.min(Math.max(limit, 1), RECORDS_SHOWN)) };
  const full = { rows: raw.slice(0, needle ? raw.length : SAMPLE_RECORDS) };
  return fit({
    source: s.id, name: sourceName(s), publisher: own(s, 'publisher'), records_in_total: s.state?.total_records || 0, last_checked: kyivTime(lastCheck(s.id, s.state?.last_success_at)),
    ...(preview.reason || s.policy?.reason ? { not_shown_because: pick(preview.reason || s.policy.reason) } : {}),
    ...(needle ? { searched_only: `the newest ${RECORDS_SHOWN} records` } : {}), latest, with_all_fields: full,
  }, [latest, full]);
}

async function lakeStats() {
  const s = await page('/api/stats', 'no statistics');
  return fit({
    sources: s.sources, categories: s.categories, sources_with_data: s.lake?.sources_with_data, records: s.lake?.records,
    data_updated: kyivTime(s.updated), checked_every: cadence(s.round_seconds), sources_that_need_a_key: s.needs_key, last_check_results: s.by_last_status,
    most_records: (s.lake?.per_source || []).slice(0, TOP_SOURCES).map((p) => [p.source_id, p.records]),
  });
}

const RUN = { list_sources: listSources, list_views: listViews, read_view: readView, describe_source: describeSource, get_records: getRecords, lake_stats: lakeStats };

/** Run a tool whose input was checked (rules.js wrongInput). Returns text for the model. */
export async function runTool(name, input) {
  await loadChecks(); // pages and sources carry older check times than this list; without it those stand
  return RUN[name](input);
}

// ------------------------------------------------------------------ the map in the prompt
const MAP_INTRO = `OpenUA map: the portal's topics and their pages, then the source categories.
- To answer from a page, call read_view with its page id (the id before the colon).
- list_views(q) searches the pages; list_sources(q, category) finds any source by words in Ukrainian
  or English (word beginnings and synonyms, best match first). Pass what the data is about
  ("бензин", "tender winners"); places and dates are inside the records: filter them with get_records.`;

/** The map of openua/copilot_map.py (same words and lines), from the lists the search already loads. */
export function mapText({ hubs, views, sources }) {
  const text = (value, l) => (value && typeof value === 'object' ? value[l] || value.en || value.uk || '' : String(value ?? ''));
  const lines = [MAP_INTRO, ''];
  for (const hub of hubs) {
    lines.push(`${text(hub.title, 'en')} / ${text(hub.title, 'uk')} (topic ${hub.id}):`);
    for (const v of views) if (v.hub === hub.id) lines.push(`- ${v.id}: ${text(v.title, 'uk')} / ${text(v.title, 'en')} — ${text(v.summary, 'en')}`);
  }
  const counts = new Map();
  for (const s of sources) counts.set(s.category, (counts.get(s.category) || 0) + 1);
  const list = [...counts].sort((a, b) => b[1] - a[1] || (a[0] < b[0] ? -1 : 1)).map(([name, n]) => `${name} ${n}`).join(', ');
  lines.push('', `Source categories (${sources.length} sources; use as list_sources category): ${list}.`);
  return lines.join('\n');
}

export const loadMap = async () => mapText(await corpus());

// ------------------------------------------------------------------ what the reader sees
/** "National Bank of Ukraine (source: Ukrstat)" -> "National Bank of Ukraine" (as openua/asof.py). */
const shortPublisher = (name) => String(name || '').split(/\s+[(—–]|\s+-\s+/)[0].trim();

/** Source chips under an answer, publisher first. */
export async function chips(ids) {
  const { sources } = await corpus();
  return ids.map((id) => sources.find((s) => s.id === id)).filter(Boolean)
    .map((s) => ({ id: s.id, name: chipName(own(s, 'name'), shortPublisher(own(s, 'publisher'))) }));
}

/** The sources a tool call reads, for the status line and the chips. */
export async function sourcesOf(name, input) {
  if (name === 'describe_source' || name === 'get_records') return [input.source_id];
  if (name !== 'read_view') return [];
  return ((await addressOf('views', input.view_id).then((at) => get(at)).catch(() => null))?.sources || []).map((s) => s.id);
}

// ------------------------------------------------------------------ links in an answer
const normal = (address) => { try { return new URL(address).href; } catch (_) { return ''; } };

/** The web addresses in a tool's result (JSON text), without the full stop or bracket a sentence puts after one. */
export const addressesIn = (text) => (text.match(/https?:\/\/[^\s"<>\\]+/g) || []).map((address) => address.replace(/[.,;:!?)\]}»”’']+$/, ''));

const OWN_PAGES = new Set(['', '#/', '#/data', '#/about', '#/developers']);

/** A page of this site that exists. Its name is checked too: a made-up one would carry words to our server. */
async function isOwnPage(address) {
  const site = globalThis.location?.origin;
  const { hash, href } = new URL(address);
  if (!site || href !== `${site}/${hash}`) return false;
  const [, kind, id] = /^#\/([tvs])\/([\w-]+)$/.exec(hash) || [];
  if (!kind) return OWN_PAGES.has(hash);
  const { hubs, views, sources } = await corpus();
  return { t: hubs, v: views, s: sources }[kind].some((item) => item.id === id);
}

/** Of the addresses an answer links to, as it wrote them: those among `seen` (what the data gave) and our own pages. */
export async function linksIn(answer, seen) {
  const known = new Set([...seen].map(normal));
  const written = [...new Set([...answer.matchAll(/\]\((https?:[^)\s]+)\)/g)].map((m) => m[1]))].filter(normal);
  const kept = await Promise.all(written.map(async (address) => known.has(normal(address)) || isOwnPage(address)));
  return written.filter((_, i) => kept[i]);
}

/** The title of a page, for the status line. */
export async function pageTitle(id) {
  const { views } = await corpus();
  return pick(views.find((v) => v.id === id)?.title);
}
