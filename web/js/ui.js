// Shared renderers: tiles, blocks (stats / table / cards / bars / list), states, markdown.
import { checkedText, dateLine } from './dates.js';
import { pulseHtml } from './pulse.js';
import { lastCheck, missingText } from './fresh.js';
import { dataHtml, dataText, esc, formatText, isNumeric, localValue, toNumber, wrapUk } from './format.js';
import { pick, t, sourceName } from './i18n.js';
import { icon } from './icons.js';
import { ROWS_SHOWN, sortHeader, tableTools } from './tables.js';

export const $ = (sel, root = document) => root.querySelector(sel);
export const $$ = (sel, root = document) => [...root.querySelectorAll(sel)];

/**
 * "Ask" means search: this site has no copilot for this reader (main.js reads that from the server's stats;
 * cloudflare/src/public.js marks a guest's page at once), and they saved no key of their own (ownkey.js).
 */
export const copilotClosed = () => {
  const { ouCopilot, ouKey } = globalThis.document?.documentElement?.dataset || {};
  return ouCopilot === 'closed' && !ouKey;
};

export function skeleton(lines = 3) {
  return `<div class="skeleton" aria-hidden="true">${Array.from({ length: lines }, (_, i) => `<span style="--w:${[92, 74, 58, 81, 66][i % 5]}%"></span>`).join('')}</div>`;
}

export function emptyState(text, kind = 'info') {
  return `<p class="state state--${kind}">${icon(kind === 'error' ? 'close' : 'spark', 'state__icon')}<span>${esc(text)}</span></p>`;
}

export function crumbs(items) {
  const parts = items.map((it, i) => (i === items.length - 1
    ? `<span aria-current="page">${esc(it.label)}</span>`
    : `<a href="${esc(it.href)}">${esc(it.label)}</a>`));
  return `<nav class="crumbs" aria-label="breadcrumb">${parts.join('<span class="crumbs__sep" aria-hidden="true">/</span>')}</nav>`;
}

/** The quiet line under a number: the period and the publisher; amber when old. */
export function dateNote(item, { publisher = true } = {}) {
  const line = dateLine(item);
  if (!line) return '';
  const parts = [line.when, publisher && line.who].filter(Boolean).map((part) => `<span>${esc(part)}</span>`);
  // An element of its own: it ticks, and moves to the newest check, without a redraw (live.js).
  if (line.checked) parts.push(`<span data-check="${esc(line.checked.id)}" data-at="${esc(line.checked.at)}">${esc(checkedText(line.checked.at))}</span>`);
  if (!parts.length) return '';
  return `<span class="dateline${line.stale ? ' is-stale' : ''}">${parts.join(' ')}</span>`;
}

/** One headline number with its caption and the period it is for. */
export function headline(h, { size = 'md', dated = true } = {}) {
  if (!h || h.value == null) return '';
  return `<p class="figure figure--${size}"><span class="figure__value">${dataHtml(h, 'value', h.field, { compact: true })}</span><span class="figure__caption">${esc(pick(h.caption))}</span>${dated ? dateNote(h) : ''}</p>`;
}

/** The countdown, then Copy link and Cite: quiet at the top of a page. */
export function pageTools() {
  return `${pulseHtml()}<div class="page-tools">
    <button class="iconbtn iconbtn--sm" type="button" data-copy-link aria-label="${esc(t('copy_link'))}" title="${esc(t('copy_link'))}">${icon('link')}</button>
    <button class="iconbtn iconbtn--sm" type="button" data-cite aria-controls="cite-box" aria-expanded="false" aria-label="${esc(t('cite'))}" title="${esc(t('cite'))}">${icon('quote')}</button>
    <span class="page-tools__status" data-action-status role="status"></span>
    <div class="cite" id="cite-box" hidden><p class="cite__label">${esc(t('cite_title'))}</p><p class="cite__text" data-cite-text></p><button class="btn btn--primary btn--small" type="button" data-copy-cite>${esc(t('copy_link').split(' ')[0])}</button></div>
  </div>`;
}

/** A clickable launcher tile (topic or view): a number with its date, or one line on what is inside. */
export function tile({ href, title, summary, icon: iconName, head, size = 'm', dated = true }) {
  return `<a class="tile tile--${size}" href="${esc(href)}">
    <span class="tile__top">${iconName ? icon(iconName, 'tile__icon') : ''}<span class="tile__title" title="${esc(title)}">${esc(title)}</span>${icon('arrow', 'tile__arrow')}</span>
    ${head ? headline(head, { size: size === 'l' ? 'lg' : 'md', dated }) : ''}
    ${summary ? `<span class="tile__summary">${esc(summary)}</span>` : ''}
  </a>`;
}

/**
 * Ready questions. Without `label` they stand under an Ask box, which already says what they are. Where the copilot
 * is closed to this reader a press searches the site (main.js), so the label says that instead.
 */
export function askChips(questions, { label = '' } = {}) {
  const list = (questions || []).map(pick).filter(Boolean);
  if (!list.length) return '';
  const closed = copilotClosed();
  const name = label ? `<span class="askrow__label">${icon(closed ? 'search' : 'chat', 'askrow__icon')}${esc(closed ? t('search_for') : label)}</span>` : '';
  return `<div class="askrow"${label ? '' : ` role="group" aria-label="${esc(t(closed ? 'try_searching' : 'try_asking'))}"`}>${name}${list.map((q) => `<button class="chip chip--ask" type="button" data-ask="${esc(q)}">${esc(q)}</button>`).join('')}</div>`;
}

/** One quiet line under pages whose titles were machine-translated (English mode only). */
export function mtNote(payload) {
  const note = t('mt_note');
  return payload && payload.machine_translated && note ? `<p class="mt-note">${esc(note)}</p>` : '';
}

/** "checked 4 min ago", as the headline says it: the page's time or the newer one from the checks list (live.js ticks it). */
export function checkedMeta(source, className) {
  const at = lastCheck(source.id, source.updated);
  return at ? `<span class="${className}" data-check="${esc(source.id)}" data-at="${esc(at)}">${esc(checkedText(at))}</span>` : '';
}

export function sourceChips(sources) {
  if (!sources || !sources.length) return '';
  const chips = sources.map((s) => `<a class="chip" href="#/s/${encodeURIComponent(s.id)}">${esc(sourceName(s))}${checkedMeta(s, 'chip__meta')}</a>`);
  return `<div class="sourcerow"><span class="sourcerow__label">${esc(t('data_from'))}</span>${chips.join('')}</div>`;
}

// ------------------------------------------------------------------ blocks
const TAKEAWAY = new Set(['table', 'list', 'bars', 'cards']);

/** Does a block carry the date and publisher the page already shows beside its headline? */
const checkedAt = (line) => (line.checked ? Date.parse(String(line.checked.at).slice(0, 16)) : NaN);

function sameDate(block, head) {
  const [a, b] = [dateLine(block), dateLine(head)];
  if (!a || !b) return false;
  if (a.text === b.text) return true;
  // the headline names the check longest ago: a live block of the same publisher checked since, and just as old
  // or not, says nothing more
  return !a.when && !b.when && a.who === b.who && a.stale === b.stale && checkedAt(a) >= checkedAt(b);
}

function blockHead(block, known) {
  const title = pick(block.title);
  const note = pick(block.note);
  const date = known && sameDate(block, known) ? '' : dateNote(block);
  const csv = TAKEAWAY.has(block.type) && block.rows && block.rows.length && !block.unavailable
    ? `<button class="takeaway" type="button" data-csv aria-label="${esc(`${t('csv_aria')}${title ? `: ${title}` : ''}`)}">${icon('download', 'takeaway__icon')}<span aria-hidden="true">${esc(t('csv'))}</span></button>`
    : '';
  if (!title && !note && !date && !csv) return '';
  return `<header class="block__head"><div class="block__heading">${title ? `<h2 class="block__title">${esc(title)}</h2>` : ''}${csv}</div>${date ? `<p class="block__date">${date}</p>` : ''}${note ? `<p class="block__note">${esc(note)}</p>` : ''}</header>`;
}

// A stat on a phone is half the screen: "356.6 / thousand t" may wrap after the number, never inside a word.
const wrapAfterNumber = (html) => html.replace(/(\d)\u00a0(?=\p{L})/u, '$1 ');

function statsBlock(block) {
  const row = block.rows[0] || {};
  const fields = block.fields.filter((f) => row[f.key] != null);
  if (!fields.length) return emptyState(t('nothing'));
  return `<dl class="stats">${fields.map((f, i) => `<div class="stat${i === 0 ? ' stat--lead' : ''}"><dt>${esc(pick(f.label))}</dt><dd>${wrapAfterNumber(dataHtml(row, f.key, f, { compact: true }))}</dd></div>`).join('')}</dl>`;
}

const NARROW = typeof window !== 'undefined' && window.matchMedia ? window.matchMedia('(max-width: 560px)') : { matches: false };
const cardsShown = () => (NARROW.matches ? 4 : 6); // phones start shorter
const AMOUNT = /^[+\u2212-]?[₴$€£]?[\d\s\u00a0\u202f,.]+\s?(%|₴|\$|€|млн|млрд|трлн|тис\.?|грн|[KMBT]|m|bn|thousand|million|billion|trillion)?[\s₴$€%]*$/;

function moreButton(total, shown) {
  if (total <= shown) return '';
  return `<p class="block__more"><button class="btn btn--quiet btn--small" type="button" data-more>${esc(t('show_all'))} (${total})</button></p>`;
}

/**
 * A table that stacks into labelled rows on phones (no sideways scrolling). With `values` (raw cell values)
 * its headers sort and each row carries its place in the data (data-i) for the CSV.
 */
export function stackTable(headers, rows, { numeric = [], ariaLabel = '', shown = Infinity, values = null } = {}) {
  const head = headers.map((h, i) => `<th scope="col" class="${numeric[i] ? 'num' : ''}">${values ? sortHeader(h, numeric[i]) : h}</th>`).join('');
  const raw = (r, i) => (values ? ` data-v="${esc(values[r][i] ?? '')}"` : '');
  const body = rows.map((cells, r) => `<tr class="${r >= shown ? 'is-extra' : ''}"${values ? ` data-i="${r}"` : ''}>${cells.map((cell, i) => (i === 0
    ? `<th scope="row"${raw(r, i)}>${cell}</th>`
    : `<td class="${numeric[i] ? 'num' : ''}" data-label="${esc(stripTags(headers[i]))}"${raw(r, i)}>${cell}</td>`)).join('')}</tr>`).join('');
  return `<div class="table-wrap" tabindex="0" role="region" aria-label="${esc(ariaLabel)}"><table class="table table--stack"><thead><tr>${head}</tr></thead><tbody>${body}</tbody></table></div>`;
}

const stripTags = (html) => String(html).replace(/<[^>]*>/g, '');

/** The value a column sorts by: the number itself, or the text the reader sees. */
const sortValue = (row, f) => (isNumeric(f) && !f.map ? toNumber(row[f.key]) ?? '' : dataText(row, f.key, f));

function tableBlock(block) {
  const cols = block.fields;
  const labels = cols.map((f) => pick(f.label));
  const rows = block.rows.map((r) => cols.map((f) => dataHtml(r, f.key, f)));
  const values = block.rows.map((r) => cols.map((f) => sortValue(r, f)));
  return tableTools(labels, block.rows.length, pick(block.title))
    + stackTable(labels.map(esc), rows, { numeric: cols.map(isNumeric), ariaLabel: pick(block.title), shown: ROWS_SHOWN, values })
    + moreButton(block.rows.length, ROWS_SHOWN);
}

/** A readable card from a row and a card spec (title/subtitle/value/date/badge/meta/link). */
export function cardFromParts(parts, { extra = false, index = null } = {}) {
  const { title, subtitle, value, date, badge, meta = [], link } = parts;
  const metaHtml = meta.filter((m) => m.value != null && m.value !== '').map((m) => `<span class="card__meta-item">${m.label ? `<span class="card__meta-label">${esc(pick(m.label))}</span> ` : ''}${dataHtml(m, 'value', m)}</span>`).join('');
  const titleHtml = dataHtml(parts, 'title', { format: 'text' });
  const url = link && /^https?:\/\//i.test(String(link.value || '')) ? String(link.value) : '';
  const full = esc(dataText(parts, 'title', { format: 'text' })); // a title cut to three lines shows whole on hover or press
  return `<article class="card${extra ? ' is-extra' : ''}"${index != null ? ` data-i="${index}"` : ''}>
    ${badge && badge.value != null ? `<span class="badge">${dataHtml(badge, 'value', { ...badge, format: badge.map ? badge.format : 'code' })}</span>` : ''}
    <h3 class="card__title" title="${full}"${url ? '' : ' tabindex="0"'}>${url ? `<a href="${esc(url)}" target="_blank" rel="noopener">${titleHtml}\u00a0↗</a>` : titleHtml}</h3>
    ${subtitle && subtitle.value ? `<p class="card__subtitle">${dataHtml(subtitle, 'value', subtitle)}</p>` : ''}
    ${value && value.value != null ? `<p class="card__value">${dataHtml(value, 'value', value, { compact: true })}${value.label && value.format === 'number' ? `<span class="card__value-label">${esc(pick(value.label))}</span>` : ''}</p>` : ''}
    ${metaHtml || (date && date.value) ? `<p class="card__meta">${date && date.value ? `<span class="card__meta-item">${dataHtml(date, 'value', date)}</span>` : ''}${metaHtml}</p>` : ''}
  </article>`;
}

function cardsBlock(block) {
  const spec = block.card;
  const at = (field) => (field ? { ...field, value: undefined } : null);
  const shown = cardsShown();
  const cards = block.rows.map((r, i) => {
    const read = (field) => (field ? { ...at(field), value: r[field.key], value__en: r[`${field.key}__en`] } : null);
    return cardFromParts({
      title: r[spec.title],
      title__en: r[`${spec.title}__en`],
      subtitle: spec.subtitle ? { value: r[spec.subtitle], value__en: r[`${spec.subtitle}__en`], format: 'text' } : null,
      value: read(spec.value),
      date: read(spec.date),
      badge: read(spec.badge),
      meta: (spec.meta || []).map(read),
      link: spec.link ? { value: r[spec.link] } : null,
    }, { extra: i >= shown, index: i });
  });
  return `<div class="cards">${cards.join('')}</div>${moreButton(cards.length, shown)}`;
}

const PAGE_LINK = /^#\/v\/[a-z0-9-]+$/;

function barsBlock(block) {
  const [labelField, valueField] = block.fields;
  const rows = block.rows.map((r, i) => ({ r, i })).filter(({ r }) => toNumber(r[valueField.key]) != null);
  if (!rows.length) return emptyState(t('nothing'));
  const max = Math.max(...rows.map(({ r }) => Math.abs(toNumber(r[valueField.key])))) || 1;
  const longest = Math.max(...rows.map(({ r }) => formatText(toNumber(r[valueField.key]), valueField, { compact: true }).length));
  const items = rows.map(({ r, i }) => {
    const v = toNumber(r[valueField.key]);
    const label = dataText(r, labelField.key, labelField);
    const { original } = localValue(r, labelField.key);
    const shown = formatText(v, valueField, { compact: true });
    const ratio = Math.max(0.015, Math.abs(v) / max); // share of the longest bar
    const text = wrapUk(esc(label));
    const name = PAGE_LINK.test(r.page || '') ? `<a href="${esc(r.page)}">${text}</a>` : text; // the row has its own page
    return `<li class="bar"${name === text ? ' tabindex="0"' : ''} data-i="${i}" aria-label="${esc(`${label}: ${shown}`)}">
      <span class="bar__label" title="${esc(original ?? label)}">${name}</span>
      <span class="bar__track"><span class="bar__fill" style="--p:${ratio.toFixed(4)}"></span><span class="bar__value">${esc(shown)}</span></span>
      <span class="bar__tip" role="tooltip">${esc(label)} · ${esc(shown)}</span>
    </li>`;
  });
  return `<ol class="bars" style="--value-ch:${longest}">${items.join('')}</ol>`;
}

function listBlock(block) {
  const [main, ...rest] = block.fields;
  return `<ul class="rows">${block.rows.map((r, i) => `<li class="rows__item" data-i="${i}"><span class="rows__main">${dataHtml(r, main.key, main)}</span>${rest.map((f) => `<span class="rows__side${isNumeric(f) ? ' num' : ''}">${dataHtml(r, f.key, f)}</span>`).join('')}</li>`).join('')}</ul>`;
}

const RENDERERS = { stats: statsBlock, table: tableBlock, cards: cardsBlock, bars: barsBlock, list: listBlock };

const oneFigure = (b) => Boolean(b) && b.type === 'stats' && (b.fields || []).length === 1;

/** Blocks of one figure each that follow one another share a row, two by two: figures of different months
    (crime forms 1 and 5) sit side by side, each under its own date, instead of one alone in a full-width box. */
export function halves(blocks) {
  const paired = new Set();
  for (let i = 0; i < blocks.length - 1; i += 1) {
    if (!paired.has(blocks[i]) && oneFigure(blocks[i]) && oneFigure(blocks[i + 1])) {
      paired.add(blocks[i]).add(blocks[i + 1]);
      i += 1;
    }
  }
  return paired;
}

export function block(b, known = null, index = 0, { half = false } = {}) {
  const render = RENDERERS[b.type];
  let body;
  if (b.unavailable) body = emptyState(missingText(), 'warn');
  else if (!b.rows || !b.rows.length) body = emptyState(t('nothing'));
  else body = render ? render(b) : '';
  return `<section class="block block--${esc(b.type)}${half ? ' block--half' : ''}" data-block="${index}">${blockHead(b, known)}${body}</section>`;
}

// ------------------------------------------------------------------ markdown (copilot answers)
/** `allowed`: the addresses (escaped) that become links, the others stay text; null = every one. */
function inline(s, allowed) {
  return esc(s)
    .replace(/\*\*([^*]+)\*\*/g, '<b>$1</b>')
    .replace(/`([^`]+)`/g, '$1')
    .replace(/\[([^\]]+)\]\((https?:[^)\s]+)\)/g, (_, label, address) => {
      if (!allowed || allowed.has(address)) return `<a class="link" href="${address}" target="_blank" rel="noopener">${label}</a>`;
      return label === address ? label : `${label} (${address})`;
    });
}

/**
 * An answer that is still being written, or broke off: without its last table line until that line is whole, and
 * without a table's heading until the line under it has come. Both would be shown as raw "| Where | Buys |".
 */
export function settled(text) {
  const lines = String(text || '').split('\n');
  const isRow = (line) => /^\||^\s*:?-+:?\s*\|/.test(line || '');
  const last = lines.length - 1; // not ended yet; empty right after a line break
  if (!isRow(lines[last]) && !(isRow(lines[last - 1]) && /^[\s:|-]*$/.test(lines[last]))) return lines.join('\n');
  let first = last;
  while (isRow(lines[first - 1])) first -= 1;
  const isTable = last - first >= 2 && /^\|?\s*:?-+/.test(lines[first + 1]);
  return lines.slice(0, isTable ? last : first).join('\n');
}

/** An answer as HTML. `links`: the only addresses that may become links, or null when its writer checked them (our copilot). */
export function markdown(text, links = null) {
  const allowed = links && new Set(links.map((address) => esc(address)));
  const words = (s) => inline(s, allowed);
  const lines = String(text || '').split('\n');
  let html = '';
  let i = 0;
  while (i < lines.length) {
    const line = lines[i];
    if (line.startsWith('```')) { i++; while (i < lines.length && !lines[i].startsWith('```')) i++; i++; continue; } // code never shown to users
    if (/^\|.*\|\s*$/.test(line) && i + 1 < lines.length && /^\|?\s*:?-+/.test(lines[i + 1])) {
      const head = line.split('|').slice(1, -1).map((c) => c.trim());
      i += 2;
      const body = [];
      while (i < lines.length && /^\|.*\|\s*$/.test(lines[i])) body.push(lines[i++].split('|').slice(1, -1).map((c) => c.trim()));
      // a column whose cells are mostly amounts stays on one line ("8,0 млн ₴", never "8,0 млн / ₴")
      const numeric = head.map((_, c) => body.filter((r) => AMOUNT.test(r[c] || '')).length >= Math.max(1, body.length * 0.6));
      html += stackTable(head.map(words), body.map((r) => r.map(words)), { numeric }).replace('table table--stack', 'table table--stack table--compact');
      continue;
    }
    if (/^\s*([-*]|\d+\.) /.test(line)) {
      const items = [];
      while (i < lines.length && /^\s*([-*]|\d+\.) /.test(lines[i])) items.push(lines[i++].replace(/^\s*([-*]|\d+\.) /, ''));
      html += `<ul>${items.map((x) => `<li>${words(x)}</li>`).join('')}</ul>`;
      continue;
    }
    if (/^#{1,4} /.test(line)) { html += `<p class="md-h">${words(line.replace(/^#+ /, ''))}</p>`; i++; continue; }
    if (!line.trim()) { i++; continue; }
    const para = [line];
    i++;
    while (i < lines.length && lines[i].trim() && !/^(\||```|\s*([-*]|\d+\.) |#{1,4} )/.test(lines[i])) para.push(lines[i++]);
    html += `<p>${words(para.join(' '))}</p>`;
  }
  return html;
}
