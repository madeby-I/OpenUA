// User pages: home, topic, view, source, all data (the copilot's full window is askwin.js). No SQL, ids or raw records here.
import { get } from './api.js';
import { cadence, dataHtml, esc, formatDate, formatDateTime, formatText, searchMatch, whatItIs } from './format.js';
import { distinctNumbers, freshness, freshText, latest, leftOut, missingText, reportedAt } from './fresh.js';
import { categoryName, pick, sourceName, sourcesCount, t } from './i18n.js';
import { icon } from './icons.js';
import { sourceHaystack } from './search.js';
import { promiseText, pulseHtml } from './pulse.js';
import { loadChecks, loadSource, loadSources, neverChecked, offNote, offReason } from './sources.js';
import { setPage } from './export.js';
import { $, askChips, block, cardFromParts, checkedMeta, copilotClosed, crumbs, dateNote, emptyState, halves, headline, mtNote, pageTools, skeleton, sourceChips, stackTable, tile } from './ui.js';

const ALL_PAGE = 60;
const PREVIEW_CARDS = 6;

export async function loadHubs() {
  const hubs = await get('/api/hubs');
  return hubs;
}

function hubForCategory(hubs, category) {
  return hubs.find((h) => (h.categories || []).includes(category)) || null;
}

const bentoSize = (i, n) => {
  if (i === 0) return 'l';
  if (n > 6 && (i === 3 || i === 8)) return 'm';
  return 's';
};

// ------------------------------------------------------------------ home
export async function home(view, ctx) {
  view.innerHTML = `
    <section class="hero">
      <div class="hero__copy">
        <h1 class="hero__title" data-promise>${esc(promiseText())}</h1>
        <p class="hero__sub">${esc(t('home_line'))} <a class="link" href="#/about">${esc(t('about'))}</a></p>
        ${pulseHtml({ large: true })}
        <div class="hero__ask" data-home-chat></div>
      </div>
      <aside class="now" aria-labelledby="now-title">
        <h2 class="now__title" id="now-title">${esc(t('now'))}</h2>
        <div data-now>${skeleton(4)}</div>
      </aside>
    </section>
    <section class="section" aria-labelledby="topics-title">
      <h2 class="section__title" id="topics-title">${esc(t('topics_title'))}</h2>
      <div class="bento" data-topics>${skeleton(3)}</div>
    </section>`;
  mountHomeAsk($('[data-home-chat]', view), ctx);
  const [hubs, stats] = await Promise.all([loadHubs(), get('/api/stats').catch(() => ({})), loadChecks()]);
  const now = distinctNumbers(hubs).slice(0, 5);
  if (stats.demo) $('#now-title', view).textContent = `${t('sample_of')} ${formatDate(stats.snapshot_at)}`;
  $('[data-now]', view).innerHTML = now.length
    ? `<ul class="now__list">${now.map((h) => `<li><a class="now__item" href="#/t/${encodeURIComponent(h.id)}"><span class="now__value">${dataHtml(h.headline, 'value', h.headline.field, { compact: true })}</span><span class="now__caption">${esc(pick(h.headline.caption))}</span>${dateNote(h.headline, { publisher: false })}</a></li>`).join('')}</ul>${freshLine(now, stats)}`
    : emptyState(t('nothing'));
  // The green "live" dot goes quiet when the engine has not reported for hours.
  $('.now', view).classList.toggle('is-stale', Boolean(stats.demo) || freshness({ reportedAt: reportedAt(stats) }).kind === 'asof');
  $('[data-topics]', view).innerHTML = hubs.map((h, i) => tile({
    href: `#/t/${encodeURIComponent(h.id)}`, title: pick(h.title), summary: pick(h.summary), icon: h.icon,
    head: i === 0 ? h.headline : null, dated: false, size: bentoSize(i, hubs.length), // "Right now" dates it
  })).join('');
}

/** Under "Right now", only when the engine went silent: how old these numbers are (ticks via data-fresh). */
function freshLine(items, stats) {
  const dataAt = latest(items.map((h) => h.headline.updated)) || stats.updated || null;
  const reported = reportedAt(stats);
  const line = freshness({ dataAt, reportedAt: reported });
  if (line.kind !== 'asof') return '';
  const text = freshText(line);
  return `<p class="now__fresh" data-fresh data-at="${esc(dataAt || '')}" data-reported="${esc(reported || '')}">${esc(text)}</p>`;
}

function mountHomeAsk(root, ctx) {
  const closed = copilotClosed(); // then the box searches, and says so
  root.innerHTML = `
    <form class="askbox" data-askbox>
      <label class="sr-only" for="home-ask">${esc(t(closed ? 'find' : 'ask'))}</label>
      ${icon(closed ? 'search' : 'chat', 'askbox__icon')}
      <input id="home-ask" class="askbox__input" type="text" autocomplete="off" placeholder="${esc(t(closed ? 'search' : 'ask_placeholder'))}">
      <button class="btn btn--primary" type="submit">${esc(t(closed ? 'find' : 'ask'))}</button>
    </form>
    <p class="askbox__own" ${closed ? '' : 'hidden'}><button class="btn btn--quiet btn--small" type="button" data-own-key>${icon('key')}${esc(t('own_key'))}</button></p>
    ${askChips(ctx.suggestions().slice(0, 3).map((q) => ({ uk: q, en: q })))}`;
  $('[data-askbox]', root).addEventListener('submit', (e) => {
    e.preventDefault();
    const q = $('#home-ask', root).value.trim();
    if (q) ctx.ask(q);
  });
}

/** "Not in the demo data: People, Jobs." */
function leftOutText(blocks) {
  const titles = blocks.map((b) => pick(b.title)).filter(Boolean);
  return titles.length ? `${t('not_in_demo').replace(/\.$/, '')}: ${titles.join(', ')}` : t('not_in_demo');
}

// ------------------------------------------------------------------ topic (hub)
export async function hub(view, id) {
  view.innerHTML = skeleton(5);
  const [data, hubs] = await Promise.all([get(`/api/hubs/${encodeURIComponent(id)}`), loadHubs(), loadChecks()]);
  const meta = hubs.find((h) => h.id === id);
  const tiles = data.tiles.map((v, i) => tile({
    href: `#/v/${encodeURIComponent(v.id)}`, title: pick(v.title), summary: v.headline ? '' : pick(v.summary),
    head: v.headline, size: v.size || (i === 0 ? 'l' : 'm'),
  }));
  const available = data.sources.filter((s) => s.available);
  setPage({ id, title: pick(data.title), headline: null, blocks: data.tiles.map((v) => v.headline).filter(Boolean) });
  view.innerHTML = `
    <div class="page-top">${crumbs([{ href: '#/', label: t('back_topics') }, { label: pick(data.title) }])}${pageTools()}</div>
    <header class="page-head">
      <span class="page-head__icon">${icon(data.icon)}</span>
      <h1 class="page-head__title">${esc(pick(data.title))}</h1>
    </header>
    ${tiles.length ? `<div class="bento bento--views">${tiles.join('')}</div>` : ''}
    ${alsoList(data.also || [])}
    ${askChips(data.ask, { label: t('ask_about') })}
    <details class="section sources-toggle">
      <summary>${esc(t('all_in_topic'))} <span class="section__count">${available.length}</span></summary>
      ${sourceList(available.length ? available : data.sources, { limit: 10 })}
      ${meta ? `<p class="section__more"><a class="link" href="#/data?topic=${encodeURIComponent(id)}">${esc(t('show_all'))}</a></p>` : ''}
    </details>`;
}

/** Pages of other topics that people look for on this one (the topic's `also`). */
function alsoList(pages) {
  if (!pages.length) return '';
  return `<section class="section" aria-labelledby="also-title">
      <h2 class="section__title" id="also-title">${esc(t('also_title'))}</h2>
      <ul class="srclist">${pages.map((p) => `<li><a class="srclist__item" href="#/v/${encodeURIComponent(p.id)}">
        <span class="srclist__name">${esc(pick(p.title))}</span>
        <span class="srclist__meta">${esc(p.topic ? pick(p.topic.title) : '')}</span>
        ${icon('arrow', 'srclist__arrow')}
      </a></li>`).join('')}</ul>
    </section>`;
}

function sourceList(sources, { limit = Infinity } = {}) {
  if (!sources.length) return emptyState(t('nothing'));
  const shown = sources.slice(0, limit);
  return `<ul class="srclist">${shown.map((s) => `<li><a class="srclist__item" href="#/s/${encodeURIComponent(s.id)}">
      <span class="srclist__name">${esc(sourceName(s))}</span>
      ${(s.available && checkedMeta(s, 'srclist__meta')) || `<span class="srclist__meta">${esc(t(s.off ? 'off' : 'never'))}</span>`}
      ${icon('arrow', 'srclist__arrow')}
    </a></li>`).join('')}</ul>`;
}

// ------------------------------------------------------------------ view
export async function viewPage(view, id) {
  view.innerHTML = skeleton(6);
  const [data, hubs] = await Promise.all([get(`/api/views/${encodeURIComponent(id)}`), loadHubs(), loadChecks()]);
  const hubId = data.hub && typeof data.hub === 'object' ? data.hub.id : data.hub;
  const parent = hubs.find((h) => h.id === hubId);
  setPage({ id: data.id, title: pick(data.title), headline: data.headline, blocks: data.blocks });
  const gone = leftOut(data.blocks);
  const half = halves(data.blocks.filter((b) => !gone.includes(b)));
  view.innerHTML = `
    <div class="page-top">${crumbs([{ href: '#/', label: t('back_topics') }, ...(parent ? [{ href: `#/t/${encodeURIComponent(parent.id)}`, label: pick(parent.title) }] : []), ...(data.parent ? [{ href: `#/v/${encodeURIComponent(data.parent.id)}`, label: pick(data.parent.title) }] : []), { label: pick(data.title) }])}${pageTools()}</div>
    <header class="page-head page-head--view">
      <h1 class="page-head__title">${esc(pick(data.title))}</h1>
      ${headline(data.headline, { size: 'xl' })}
    </header>
    <div class="blocks">${data.blocks.map((b, i) => (gone.includes(b) ? '' : block(b, data.headline, i, { half: half.has(b) }))).join('')}${gone.length ? emptyState(leftOutText(gone), 'warn') : ''}</div>
    ${askChips(data.ask, { label: t('ask_about') })}
    ${sourceChips(data.sources)}
    ${mtNote(data)}`;
}

// ------------------------------------------------------------------ source
function stateNote(d) {
  if (offReason(d)) return offNote(d);
  if (d.status === 'needs-key' && !d.fetchable) return t('needs_key');
  if (d.status === 'docs-only' || d.status === 'disabled') return t('docs_only');
  if (d.state && d.state.last_status === 'error') return t('geo');
  return t('not_loaded');
}

function facts(d, hubs, uk) {
  const topic = hubForCategory(hubs, d.category);
  const rows = [
    [t('publisher'), esc((uk && d.publisher_uk) || d.publisher || '—')],
    [t('updated'), d.state && d.state.last_success_at ? esc(formatDateTime(d.state.last_success_at)) : esc(neverChecked(d))],
    [t('refreshes'), esc(offReason(d) ? t('off') : cadence(d.check_seconds || d.refresh_seconds))],
    [t('license'), esc((uk && d.license_uk) || d.license || '—')],
    [t('topic'), topic ? `<a class="link" href="#/t/${encodeURIComponent(topic.id)}">${esc(pick(topic.title))}</a>` : esc(categoryName(d.category))],
  ];
  if (d.website) rows.push([t('website'), `<a class="link" href="${esc(d.website)}" target="_blank" rel="noopener">${esc(new URL(d.website).hostname.replace(/^www\./, ''))} ↗</a>`]);
  return `<dl class="facts">${rows.map(([k, v]) => `<div><dt>${esc(k)}</dt><dd>${v}</dd></div>`).join('')}</dl>`;
}

function previewHtml(p) {
  if (!p.items || !p.items.length) return null;
  if (p.kind === 'table') {
    const first = p.items[0];
    const cols = [{ slot: 'title', label: null }, ...['subtitle', 'value', 'date', 'badge'].filter((k) => first[k]).map((k) => ({ slot: k, label: first[k].label })),
      ...(first.meta || []).map((m, i) => ({ slot: `meta${i}`, label: m.label }))];
    const titleField = p.title_field || {};
    const cell = (item, c) => {
      if (c.slot === 'title') return dataHtml(item, 'title', titleField);
      const part = c.slot.startsWith('meta') ? (item.meta || [])[Number(c.slot.slice(4))] : item[c.slot];
      return part ? dataHtml(part, 'value', part.map ? part : { ...part, format: c.slot === 'badge' ? 'code' : part.format }) : '—';
    };
    const headers = cols.map((c) => esc(c.slot === 'title' ? (pick(titleField.label) || t('item')) : (c.label ? pick(c.label) : '')));
    return stackTable(headers, p.items.map((it) => cols.map((c) => cell(it, c))), { numeric: cols.map((c) => c.slot === 'value') });
  }
  const titleMap = (p.title_field && p.title_field.map) || null;
  const cards = p.items.map((it, i) => cardFromParts({ ...it, title: titleMap ? formatText(it.title, { map: titleMap }) : it.title }, { extra: i >= PREVIEW_CARDS }));
  const more = p.items.length > PREVIEW_CARDS ? `<p class="block__more"><button class="btn btn--quiet btn--small" type="button" data-more>${esc(t('show_all'))} (${p.items.length})</button></p>` : '';
  return `<div class="block"><div class="cards">${cards.join('')}</div>${more}</div>`;
}

/** A search would not answer this question: where the copilot is closed, it waits in the own-key form instead. */
const askSource = (question) => (copilotClosed()
  ? `<button class="chip chip--ask" type="button" data-own-key="${esc(question)}">${icon('key', 'askrow__icon')}${esc(t('own_key'))}</button>`
  : `<button class="chip chip--ask" type="button" data-ask="${esc(question)}">${icon('chat', 'askrow__icon')}${esc(t('ask_about'))}</button>`);

export async function source(view, id, ctx) {
  view.innerHTML = skeleton(6);
  const [d, hubs] = await Promise.all([loadSource(id), loadHubs()]);
  const topic = hubForCategory(hubs, d.category);
  const name = sourceName(d);
  const summary = whatItIs(ctx.lang() === 'uk' ? d.business_value_uk : d.business_value); // never mix languages
  const publisher = { name: d.publisher, name_uk: d.publisher_uk };
  setPage({ id: d.id, title: name, headline: { source: publisher, checked: d.state && d.state.last_success_at }, blocks: [] });
  view.innerHTML = `
    <div class="page-top">${crumbs([{ href: '#/', label: t('back_topics') }, ...(topic ? [{ href: `#/t/${encodeURIComponent(topic.id)}`, label: pick(topic.title) }] : []), { label: name }])}${pageTools()}</div>
    <header class="page-head page-head--source">
      <div><h1 class="page-head__title">${esc(name)}</h1>${summary ? `<p class="page-head__sub">${esc(summary)}</p>` : ''}</div>
    </header>
    ${facts(d, hubs, ctx.lang() === 'uk')}
    <section class="section" aria-labelledby="latest">
      <h2 class="section__title" id="latest">${esc(t('latest'))}</h2>
      <div data-preview>${skeleton(4)}</div>
    </section>
    <div class="askrow">${askSource(ctx.lang() === 'uk' ? `Що нового в даних «${name}»? Коротко.` : `What is new in “${name}”? Briefly.`)}</div>
    <p><a class="link" href="#/developers?source=${encodeURIComponent(d.id)}">${esc(t('dev_title'))}</a></p>`;
  const lede = $('.page-head--source .page-head__sub', view);
  if (lede) lede.addEventListener('click', () => lede.classList.toggle('is-open')); // phones clamp it to 3 lines
  const box = $('[data-preview]', view);
  const hasData = d.state && d.state.total_records && !offReason(d);
  if (!hasData) { box.innerHTML = emptyState(stateNote(d), 'warn'); return; }
  try {
    const p = await get(`/api/sources/${encodeURIComponent(id)}/preview`);
    const html = p.unavailable ? null : previewHtml(p);
    box.innerHTML = p.unavailable ? emptyState(missingText(), 'warn') : (html ? `${html}${mtNote(p)}` : emptyState(t('nothing')));
  } catch (_) {
    box.innerHTML = emptyState(t('unavailable'), 'warn');
  }
}

// ------------------------------------------------------------------ all data
export async function allData(view, params) {
  view.innerHTML = skeleton(6);
  const [sources, hubs] = await Promise.all([loadSources(), loadHubs()]);
  const topic = params.get('topic') || '';
  view.innerHTML = `
    <header class="page-head"><h1 class="page-head__title">${esc(t('all_title'))}</h1></header>
    <form class="filters" data-filters role="search">
      <label class="field field--grow"><span class="sr-only">${esc(t('filter_placeholder'))}</span>${icon('search', 'field__icon')}<input type="search" name="q" value="${esc(params.get('q') || '')}" placeholder="${esc(t('filter_placeholder'))}" autocomplete="off"></label>
      <label class="field"><span class="sr-only">${esc(t('topics'))}</span><select name="topic"><option value="">${esc(t('any_topic'))}</option>${hubs.map((h) => `<option value="${esc(h.id)}" ${h.id === topic ? 'selected' : ''}>${esc(pick(h.title))}</option>`).join('')}</select></label>
      <label class="toggle"><input type="checkbox" name="avail" checked><span>${esc(t('only_available'))}</span></label>
    </form>
    <p class="filters__count" data-count aria-live="polite"></p>
    <div data-list></div>`;
  const form = $('[data-filters]', view);
  const draw = (limit = ALL_PAGE) => {
    const q = form.q.value.trim();
    const hubSel = hubs.find((h) => h.id === form.topic.value);
    const cats = hubSel ? new Set(hubSel.categories || []) : null;
    const rows = sources.filter((s) => {
      const available = Boolean(s.state && s.state.total_records) && !s.off;
      if (form.avail.checked && !available) return false;
      if (cats && !cats.has(s.category)) return false;
      return !q || searchMatch(q, sourceHaystack(s));
    });
    $('[data-count]', view).textContent = sourcesCount(rows.length);
    const list = rows.slice(0, limit).map((s) => ({ id: s.id, name: s.name, name_uk: s.name_uk, available: Boolean(s.state && s.state.total_records) && !s.off, off: s.off, updated: s.state && s.state.last_success_at }));
    $('[data-list]', view).innerHTML = rows.length
      ? `${sourceList(list)}${rows.length > limit ? `<p class="section__more"><button class="btn btn--quiet" type="button" data-more>${esc(t('show_all'))} (${rows.length - limit})</button></p>` : ''}`
      : emptyState(t('no_results'));
    const more = $('[data-more]', view);
    if (more) more.addEventListener('click', () => draw(limit + ALL_PAGE * 3));
  };
  form.addEventListener('input', () => draw());
  form.addEventListener('submit', (e) => e.preventDefault());
  draw();
}
