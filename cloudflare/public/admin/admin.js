// OpenUA · owner-only beta analytics dashboard. Plain browser JS, no libraries, no innerHTML:
// everything that came from the API (typed by testers or scraped from web pages) goes in as text nodes.

const MOCK = new URLSearchParams(location.search).get('mock') === '1';
const SAFE_ROUTE = /^\/(?:(?:t|v|s)\/[a-z0-9][a-z0-9-]{0,120}|data|developers|ask)?$/; // same as the Worker's ROUTE
const mock = MOCK ? await import('./mock.js') : null;

const app = document.getElementById('app');
const state = { days: 30, owner: false, invite: null };
try {
  const d = Number(localStorage.getItem('oua-days'));
  if ([7, 30, 90].includes(d)) state.days = d;
  state.owner = localStorage.getItem('oua-owner') === '1';
} catch { /* storage can be blocked; defaults are fine */ }

// ------------------------------------------------------------------ dom helpers
const SVGNS = 'http://www.w3.org/2000/svg';

/** Element builder. Strings and numbers become text nodes, never markup. */
function h(tag, attrs, ...kids) {
  const el = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs || {})) {
    if (v == null || v === false) continue;
    if (k === 'class') el.className = v;
    else if (k.startsWith('on')) el.addEventListener(k.slice(2), v);
    else el.setAttribute(k, v === true ? '' : String(v));
  }
  add(el, kids);
  return el;
}
function add(el, kids) {
  for (const k of kids.flat(Infinity)) {
    if (k == null || k === false) continue;
    el.append(k instanceof Node ? k : document.createTextNode(String(k)));
  }
  return el;
}
function sv(tag, attrs, ...kids) {
  const el = document.createElementNS(SVGNS, tag);
  for (const [k, v] of Object.entries(attrs || {})) if (v != null) el.setAttribute(k, String(v));
  for (const k of kids.flat()) if (k) el.append(k);
  return el;
}

const ICONS = {
  play: ['M8 5.5v13l10-6.5z'],
  page: ['M7 3.5h7l4 4v13H7z', 'M14 3.5v4h4'],
  click: ['M9 9l9 3.5-4 1.5-1.5 4z'],
  rage: ['M13 3 5 13h6l-1 8 8-10h-6z'],
  dead: ['M12 3.5a8.5 8.5 0 1 0 0 17 8.5 8.5 0 0 0 0-17z', 'M6 6l12 12'],
  search: ['M11 4.5a6.5 6.5 0 1 0 0 13 6.5 6.5 0 0 0 0-13z', 'm16 16 4 4'],
  chat: ['M4.5 5.5h15v10h-9l-4.5 4v-4h-1.5z', 'M8.5 10.5h7'],
  alert: ['M12 4 3 19.5h18z', 'M12 10v4.5', 'M12 17v.5'],
  leave: ['M10 4.5H5v15h5', 'M14 8l4 4-4 4', 'M18 12H9'],
  copy: ['M8 8h11v12H8z', 'M5 16V4h11'],
  tab: ['M4 6h16v12H4z', 'M4 10h16'],
  gauge: ['M4 16a8 8 0 1 1 16 0', 'M12 16l4-5'],
  check: ['m5 12.5 4.5 4.5L19 7.5'],
  x: ['m6 6 12 12M18 6 6 18'],
  info: ['M12 3.5a8.5 8.5 0 1 0 0 17 8.5 8.5 0 0 0 0-17z', 'M12 11v5', 'M12 8v.5'],
  key: ['M14.5 9.5a4 4 0 1 0-3 3.9L13 15.5h2v2h2v2h2.5v-2.2z'],
  dot: ['M12 9.5a2.5 2.5 0 1 0 0 5 2.5 2.5 0 0 0 0-5z'],
};
function icon(name, cls = 'icon') {
  return sv('svg', { viewBox: '0 0 24 24', fill: 'none', stroke: 'currentColor', 'stroke-width': 1.8, 'stroke-linecap': 'round', 'stroke-linejoin': 'round', 'aria-hidden': 'true', class: cls },
    (ICONS[name] || ICONS.dot).map((d) => sv('path', { d })));
}
const tag = (kind, iconName, text) => h('span', { class: `tag tag--${kind}` }, iconName && icon(iconName, ''), text);

// ------------------------------------------------------------------ formatting (everything in Kyiv time)
const TZ = 'Europe/Kyiv';
const NF = new Intl.NumberFormat('en-GB');
const dtf = (opts) => new Intl.DateTimeFormat('en-GB', { timeZone: TZ, hourCycle: 'h23', ...opts });
const F_DATE_TIME = dtf({ day: 'numeric', month: 'short', hour: '2-digit', minute: '2-digit' });
const F_DATE_TIME_Y = dtf({ day: 'numeric', month: 'short', year: 'numeric', hour: '2-digit', minute: '2-digit' });
const F_FULL = dtf({ day: 'numeric', month: 'short', year: 'numeric', hour: '2-digit', minute: '2-digit', second: '2-digit' });
const F_YEAR = dtf({ year: 'numeric' });
const F_DAY = new Intl.DateTimeFormat('en-GB', { timeZone: 'UTC', day: 'numeric', month: 'short' });
const F_DAY_LONG = new Intl.DateTimeFormat('en-GB', { timeZone: 'UTC', weekday: 'short', day: 'numeric', month: 'short', year: 'numeric' });

const int = (n) => (n == null || n === '' || Number.isNaN(Number(n)) ? '—' : NF.format(Math.round(Number(n))));

function toDate(v) {
  if (v == null || v === '') return null;
  if (typeof v === 'number') return new Date(v > 1e12 ? v : v * 1000);
  const t = String(v).trim();
  const iso = /^\d{4}-\d{2}-\d{2}[ T]\d{2}:\d{2}(:\d{2}(\.\d+)?)?$/.test(t) ? `${t.replace(' ', 'T')}Z` : t; // server times are UTC
  const d = new Date(iso);
  return Number.isNaN(d.getTime()) ? null : d;
}
function dt(v) {
  const d = toDate(v);
  if (!d) return '—';
  return (F_YEAR.format(d) === F_YEAR.format(new Date()) ? F_DATE_TIME : F_DATE_TIME_Y).format(d);
}
function ago(v) {
  const d = toDate(v);
  if (!d) return 'never';
  const s = Math.round((Date.now() - d.getTime()) / 1000);
  if (s < 60) return 'just now';
  if (s < 3600) return `${Math.round(s / 60)} min ago`;
  if (s < 86400) return `${Math.round(s / 3600)} h ago`;
  if (s < 86400 * 45) return `${Math.round(s / 86400)} d ago`;
  return dt(d);
}
/** A time cell: relative text, exact time on hover. */
const when = (v) => h('span', { title: toDate(v) ? F_FULL.format(toDate(v)) : '' }, ago(v));
function dur(s) {
  if (s == null || Number.isNaN(Number(s))) return '—';
  const n = Math.round(Number(s));
  if (n < 1) return '0s';
  if (n < 60) return `${n}s`;
  const m = Math.floor(n / 60);
  if (n < 3600) return n % 60 ? `${m}m ${n % 60}s` : `${m}m`;
  const hr = Math.floor(n / 3600);
  const mm = Math.floor((n % 3600) / 60);
  return mm ? `${hr}h ${mm}m` : `${hr}h`;
}
const msDur = (ms) => (ms == null ? '—' : ms < 1000 ? `${(ms / 1000).toFixed(1)}s` : dur(ms / 1000));
function rel(ms) {
  const s = Math.max(0, Math.round(ms / 1000));
  const sec = String(s % 60).padStart(2, '0');
  if (s < 3600) return `+${Math.floor(s / 60)}:${sec}`;
  return `+${Math.floor(s / 3600)}:${String(Math.floor((s % 3600) / 60)).padStart(2, '0')}:${sec}`;
}
const money = (n) => (n == null ? '—' : `$${Number(n).toFixed(3)}`);
const cap = (s) => (s ? s.charAt(0).toUpperCase() + s.slice(1) : '—');
const routePath = (r) => {
  if (!r) return '(unknown)';
  let p = r;
  try { p = decodeURIComponent(r); } catch { /* keep raw */ }
  return p;
};
const routeText = (r) => (r === '/' ? '/ (Home)' : routePath(r));
const asObj = (v) => {
  if (v && typeof v === 'object') return v;
  if (typeof v === 'string' && v) { try { const o = JSON.parse(v); return o && typeof o === 'object' ? o : {}; } catch { return {}; } }
  return {};
};
const asList = (v) => {
  if (Array.isArray(v)) return v;
  if (typeof v === 'string' && v) { try { const o = JSON.parse(v); return Array.isArray(o) ? o : []; } catch { return []; } }
  return [];
};
let regionNames = null;
try { regionNames = new Intl.DisplayNames(['en'], { type: 'region' }); } catch { /* old browser */ }
function country(code) {
  if (!code) return '—';
  if (/^[A-Za-z]{2}$/.test(code)) { try { return `${regionNames?.of(code.toUpperCase()) || code} (${code.toUpperCase()})`; } catch { return code; } }
  return code;
}
const place = (s) => [s.city, s.country && country(s.country)].filter(Boolean).join(', ') || '—';
const deviceName = (d) => cap(d || '');
const sessionHref = (id) => `#/session/${encodeURIComponent(id)}`;
const testerHref = (id) => `#/tester/${encodeURIComponent(id)}`;
const clamp = (n, lo, hi) => Math.min(hi, Math.max(lo, n));
const sleep = (ms) => new Promise((r) => { setTimeout(r, ms); });

// ------------------------------------------------------------------ API
class ApiError extends Error {
  constructor(message, status) { super(message); this.status = status; }
}

async function api(path, { method = 'GET', body = null, days = false, params = {}, signal } = {}) {
  const q = { ...params };
  if (days) q.days = state.days;
  if (state.owner && method === 'GET') q.owner = '1';
  if (MOCK) {
    const out = await mock.handle(method, path, Object.fromEntries(Object.entries(q).map(([k, v]) => [k, String(v)])), body);
    if (signal?.aborted) throw new DOMException('Aborted', 'AbortError');
    return out;
  }
  const url = new URL(`/admin/api/${path}`, location.origin);
  for (const [k, v] of Object.entries(q)) if (v != null && v !== '') url.searchParams.set(k, v);
  let res;
  try {
    res = await fetch(url, {
      method,
      credentials: 'same-origin',
      signal,
      headers: body ? { 'Content-Type': 'application/json', Accept: 'application/json' } : { Accept: 'application/json' },
      body: body ? JSON.stringify(body) : undefined,
    });
  } catch (err) {
    if (err.name === 'AbortError') throw err;
    throw new ApiError('Could not reach the server.', 0);
  }
  if (!res.ok) {
    let message = `Request failed (${res.status}).`;
    try { const j = await res.json(); if (j?.error) message = String(j.error); } catch { /* not JSON */ }
    throw new ApiError(message, res.status);
  }
  try { return await res.json(); } catch { throw new ApiError('The server sent something that is not JSON.', res.status); }
}

// ------------------------------------------------------------------ shared UI pieces
const emptyState = (text, kind = '') => h('p', { class: `state ${kind ? `state--${kind}` : ''}` }, icon('info', 'state__icon'), h('span', null, text));
const EMPTY_DATA = 'No data yet — share an invite link.';

function skeleton() {
  return h('div', { class: 'skel', 'aria-busy': 'true', 'aria-label': 'Loading' },
    h('div', { class: 'skel__tiles' }, [1, 2, 3, 4, 5, 6].map(() => h('div', { class: 'skel__box' }))),
    h('div', { class: 'skel__box skel__box--tall' }),
    h('div', { class: 'skeleton' }, ['92%', '74%', '58%', '81%'].map((w) => { const s = h('span'); s.style.setProperty('--w', w); return s; })));
}

function errorScreen(err) {
  if (err.status === 401 || err.status === 403 || err.status === 404) {
    return h('div', { class: 'page' }, h('p', { class: 'state state--warn', role: 'alert' }, icon('key', 'state__icon'),
      h('span', null, h('b', null, 'Open your owner link first.'), ' This dashboard only works in the browser that opened your personal owner link.')));
  }
  return h('div', { class: 'page' }, h('p', { class: 'state state--error', role: 'alert' }, icon('alert', 'state__icon'), h('span', null, err.message || 'Something went wrong.')));
}

/** Columns: {label, num?, render(row) | key}. First column is the row header. */
function table(cols, rows, { rowHref, empty = EMPTY_DATA } = {}) {
  if (!rows.length) return emptyState(empty);
  const head = h('tr', null, cols.map((c) => h('th', { scope: 'col', class: c.num ? 'num' : null }, c.label)));
  const body = rows.map((row) => {
    const tr = h('tr', { class: rowHref ? 'is-link' : null });
    cols.forEach((c, i) => {
      const v = c.render ? c.render(row) : row[c.key];
      const content = v == null ? '—' : v;
      tr.append(i === 0 ? h('th', { scope: 'row' }, content) : h('td', { class: c.num ? 'num' : null, 'data-label': c.label }, content));
    });
    if (rowHref) {
      tr.addEventListener('click', (e) => {
        if (e.target.closest('a, button')) return;
        location.hash = rowHref(row);
      });
    }
    return tr;
  });
  return h('div', { class: 'table-wrap' }, h('table', { class: 'table table--compact table--stack' }, h('thead', null, head), h('tbody', null, body)));
}

const crumbs = (items) => h('nav', { class: 'crumbs', 'aria-label': 'Breadcrumb' }, items.map((it, i) => [
  i ? h('span', { class: 'crumbs__sep', 'aria-hidden': 'true' }, '/') : null,
  it.href ? h('a', { href: it.href }, it.label) : h('span', { 'aria-current': 'page' }, it.label),
]));

const pageHead = (title, sub, actions) => h('header', { class: 'page-head page-head--view' },
  h('div', null, h('h1', { class: 'page-head__title' }, title), sub && h('p', { class: 'lead-note' }, sub)),
  actions && h('div', { class: 'page-head__actions' }, actions));

function segmented(label, options, current, onChange) {
  const wrap = h('div', { class: 'seg', role: 'group', 'aria-label': label });
  const buttons = options.map(([value, text]) => h('button', { type: 'button', 'aria-pressed': String(value === current), onclick: () => {
    buttons.forEach((b, i) => b.setAttribute('aria-pressed', String(options[i][0] === value)));
    onChange(value);
  } }, text));
  wrap.append(...buttons);
  return wrap;
}

const confirmDlg = document.getElementById('confirm');
function confirmAction({ title, text, action }) {
  return new Promise((resolve) => {
    document.getElementById('confirm-title').textContent = title;
    document.getElementById('confirm-text').textContent = text;
    document.getElementById('confirm-ok').textContent = action;
    confirmDlg.returnValue = '';
    confirmDlg.addEventListener('close', () => resolve(confirmDlg.returnValue === 'ok'), { once: true });
    confirmDlg.showModal();
  });
}

async function copyText(text, input) {
  try { await navigator.clipboard.writeText(text); return true; } catch { /* fall back below */ }
  try { input.select(); return document.execCommand('copy'); } catch { return false; }
}

// ------------------------------------------------------------------ bar chart (one series, one axis)
const DAY_MS = 86400000;
const dayMs = (s) => Date.parse(`${String(s).slice(0, 10)}T00:00:00Z`);

/** Fills days with no activity so the x axis is continuous. */
function fillDays(daily, from, to, days) {
  const map = new Map(daily.map((r) => [String(r.day).slice(0, 10), r]));
  const known = [...map.keys()].map(dayMs).filter(Number.isFinite);
  let end = Number.isFinite(dayMs(to)) ? dayMs(to) : Math.max(...known, dayMs(new Date().toISOString()));
  let start = Number.isFinite(dayMs(from)) ? dayMs(from) : end - (days - 1) * DAY_MS;
  if (end < start) [start, end] = [end, start];
  start = Math.max(start, end - 119 * DAY_MS);
  const rows = [];
  for (let t = start; t <= end; t += DAY_MS) {
    const key = new Date(t).toISOString().slice(0, 10);
    const r = map.get(key) || {};
    rows.push({ day: key, users: r.users || 0, sessions: r.sessions || 0, pageviews: r.pageviews || 0, questions: r.questions || 0 });
  }
  return rows;
}

function niceScale(max) {
  const raw = Math.max(max, 1) / 4;
  const p = 10 ** Math.floor(Math.log10(raw));
  const f = raw / p;
  const step = Math.max(1, (f <= 1 ? 1 : f <= 2 ? 2 : f <= 5 ? 5 : 10) * p);
  return { step, top: Math.max(step, Math.ceil(max / step) * step) };
}

function barChart(cleanups) {
  const el = h('div', { class: 'chart', tabindex: '0', role: 'group' });
  const tip = h('div', { class: 'ch-tip', 'aria-live': 'polite' });
  let rows = [];
  let unit = '';
  let geo = null;
  let active = -1;
  let lastW = 0;

  function hide() {
    active = -1;
    tip.classList.remove('is-on');
    el.querySelectorAll('.is-active').forEach((n) => n.classList.remove('is-active'));
  }
  function show(i) {
    if (!geo || i < 0 || i >= rows.length) { hide(); return; }
    el.querySelectorAll('.is-active').forEach((n) => n.classList.remove('is-active'));
    el.querySelectorAll(`[data-i="${i}"]`).forEach((n) => n.classList.add('is-active'));
    active = i;
    const r = rows[i];
    tip.replaceChildren(h('b', null, F_DAY_LONG.format(dayMs(r.day))), h('span', null, `${int(r.value)} ${unit}`));
    tip.classList.add('is-on');
    const half = tip.offsetWidth / 2;
    tip.style.left = `${clamp(geo.cx(i), half + 2, geo.W - half - 2)}px`;
    tip.style.top = `${Math.max(tip.offsetHeight + 4, geo.barTop(i) - 8)}px`;
  }

  function draw() {
    const W = Math.max(280, el.clientWidth);
    lastW = W;
    const H = 240;
    const m = { l: 44, r: 8, t: 14, b: 28 };
    const iw = W - m.l - m.r;
    const ih = H - m.t - m.b;
    const max = Math.max(0, ...rows.map((r) => r.value));
    const { step, top } = niceScale(max);
    const band = iw / Math.max(rows.length, 1);
    const gap = band >= 8 ? 2 : 1;
    const bw = clamp(band - gap, 2, 30);
    const y = (v) => m.t + ih - (v / top) * ih;
    const cx = (i) => m.l + (i + 0.5) * band;
    geo = { W, cx, barTop: (i) => y(rows[i].value) };

    const g = [];
    for (let v = 0; v <= top; v += step) {
      g.push(sv('line', { class: v === 0 ? 'ch-base' : 'ch-grid', x1: m.l, x2: W - m.r, y1: y(v), y2: y(v) }));
      g.push(sv('text', { class: 'ch-tick', x: m.l - 8, y: y(v), 'text-anchor': 'end', dy: '0.32em' }, int(v)));
    }
    const labelEvery = Math.max(1, Math.ceil(64 / band));
    rows.forEach((r, i) => {
      const x = cx(i) - bw / 2;
      const bh = ih - (y(r.value) - m.t);
      g.push(sv('rect', { class: 'ch-band', 'data-i': i, x: m.l + i * band, y: m.t, width: band, height: ih }));
      if (bh > 0) {
        const rad = Math.min(4, bw / 2, bh);
        const yt = y(r.value);
        g.push(sv('path', { class: 'ch-bar', 'data-i': i, d: `M${x},${yt + bh}V${yt + rad}Q${x},${yt} ${x + rad},${yt}H${x + bw - rad}Q${x + bw},${yt} ${x + bw},${yt + rad}V${yt + bh}Z` }));
      }
      if ((rows.length - 1 - i) % labelEvery === 0) {
        g.push(sv('text', { class: 'ch-tick', x: cx(i), y: H - 8, 'text-anchor': 'middle' }, F_DAY.format(dayMs(r.day))));
      }
    });
    rows.forEach((r, i) => g.push(sv('rect', { class: 'ch-hit', 'data-hit': i, x: m.l + i * band, y: 0, width: band, height: H - m.b + 8 })));

    const svg = sv('svg', { width: W, height: H, viewBox: `0 0 ${W} ${H}`, role: 'img', 'aria-label': `Bar chart, ${unit} per day, ${rows.length} days` }, g);
    el.replaceChildren(svg, tip);
    if (active >= 0) show(active);
  }

  el.addEventListener('pointermove', (e) => {
    const hit = e.target.closest?.('[data-hit]');
    if (hit) show(Number(hit.getAttribute('data-hit')));
  });
  el.addEventListener('pointerleave', () => { if (document.activeElement !== el) hide(); });
  el.addEventListener('focus', () => show(active >= 0 ? active : rows.length - 1));
  el.addEventListener('blur', hide);
  el.addEventListener('keydown', (e) => {
    const keys = { ArrowLeft: -1, ArrowRight: 1 };
    if (e.key in keys) show(clamp((active < 0 ? rows.length - 1 : active) + keys[e.key], 0, rows.length - 1));
    else if (e.key === 'Home') show(0);
    else if (e.key === 'End') show(rows.length - 1);
    else if (e.key === 'Escape') hide();
    else return;
    e.preventDefault();
  });
  const ro = new ResizeObserver(() => { if (Math.max(280, el.clientWidth) !== lastW && rows.length) draw(); });
  ro.observe(el);
  cleanups.push(() => ro.disconnect());

  return {
    el,
    set(next, nextUnit, label) {
      rows = next;
      unit = nextUnit;
      active = -1;
      el.setAttribute('aria-label', `${label} per day. Use the left and right arrow keys to read each day.`);
      draw();
    },
  };
}

// ------------------------------------------------------------------ screens
const SERIES = [['sessions', 'Sessions', 'sessions'], ['users', 'Testers', 'testers'], ['pageviews', 'Page views', 'page views'], ['questions', 'Questions', 'questions']];

async function overviewScreen(ctx) {
  const d = await api('overview', { days: true, signal: ctx.signal });
  const daily = fillDays(d.daily || [], d.from, d.to, state.days);
  const hasActivity = daily.some((r) => r.sessions || r.pageviews || r.questions);

  const kpi = (label, value, note) => h('div', { class: 'stat' }, h('dt', null, label), h('dd', null, value), note);
  const stats = h('dl', { class: 'stats' },
    kpi('Active testers', int(d.users)),
    kpi('Sessions', int(d.sessions)),
    kpi('Page views', int(d.pageviews)),
    kpi('Copilot questions', int(d.questions)),
    kpi('Errors', int(d.errors), d.errors > 0 ? h('span', { class: 'stat__note' }, h('a', { href: '#/errors' }, 'See errors')) : null),
    kpi('Avg session', dur(d.avg_session_s)));

  const chart = barChart(ctx.cleanups);
  const chartCard = h('section', { class: 'chart-card', 'aria-labelledby': 'chart-title' });
  const title = h('h2', { id: 'chart-title' }, 'Sessions per day');
  const draw = (key) => {
    const [, label, unit] = SERIES.find((s) => s[0] === key);
    title.textContent = `${label} per day`;
    chart.set(daily.map((r) => ({ day: r.day, value: r[key] })), unit, label);
  };
  chartCard.append(h('div', { class: 'chart-card__head' }, title, segmented('Chart series', SERIES.map(([k, l]) => [k, l]), 'sessions', draw)));
  if (hasActivity) {
    chartCard.append(chart.el);
    ctx.after.push(() => draw('sessions'));
    const dayTable = table([
      { label: 'Day', render: (r) => F_DAY_LONG.format(dayMs(r.day)) },
      ...SERIES.map(([k, l]) => ({ label: l, num: true, render: (r) => int(r[k]) })),
    ], [...daily].reverse());
    chartCard.append(h('details', { class: 'disclose' }, h('summary', null, 'View as table'), dayTable));
  } else {
    chartCard.append(emptyState(EMPTY_DATA), h('p', { class: 'hint' }, h('a', { class: 'link', href: '#/testers' }, 'Create an invite')));
  }

  const elementCell = (r) => [r.label || '(no label)', r.target && h('span', { class: 'sub mono' }, r.target)];
  const pageCell = (r) => h('span', { class: 'mono' }, routeText(r.route));
  const share = (rows, key) => { const t = rows.reduce((a, r) => a + (r[key] || 0), 0) || 1; return (r) => `${Math.round(((r[key] || 0) / t) * 100)}%`; };
  const block = (title2, note, body, wide) => h('section', { class: `adm-block${wide ? ' adm-block--wide' : ''}` }, h('h2', null, title2), note && h('p', { class: 'block__note' }, note), body);

  const grid = h('div', { class: 'adm-grid' },
    block('Top pages', null, table([
      { label: 'Page', render: (r) => h('span', { class: 'mono' }, routeText(r.route)) },
      { label: 'Views', num: true, render: (r) => int(r.views) },
      { label: 'Testers', num: true, render: (r) => int(r.users) },
      { label: 'Avg time', num: true, render: (r) => msDur(r.avg_ms) },
    ], d.top_pages || []), true),
    block('Most-clicked elements', null, table([
      { label: 'Element', render: elementCell },
      { label: 'Page', render: pageCell },
      { label: 'Clicks', num: true, render: (r) => int(r.clicks) },
      { label: 'Testers', num: true, render: (r) => int(r.users) },
    ], d.top_clicks || [])),
    block('Clicks on non-clickable things', 'Testers tried to click something that does nothing. Often a missing link.', table([
      { label: 'Element', render: elementCell },
      { label: 'Page', render: pageCell },
      { label: 'Clicks', num: true, render: (r) => int(r.clicks) },
    ], d.dead_clicks || [], { empty: 'None so far.' })),
    block('Rage clicks', 'Three or more quick clicks in the same spot: something looks broken or slow.', table([
      { label: 'Element', render: (r) => r.label || '(no label)' },
      { label: 'Page', render: pageCell },
      { label: 'Times', num: true, render: (r) => int(r.count) },
    ], d.rage || [], { empty: 'None so far.' })),
    block('Public visitors', `Anonymous page loads by visitors without a link (public demo mode); ${int(d.public?.questions || 0)} copilot questions from them. Totals only: guests are not tracked.`, table([
      { label: 'Page', render: (r) => h('span', { class: 'mono' }, routeText(r.route)) },
      { label: 'Loads', num: true, render: (r) => int(r.loads) },
    ], d.public?.top_pages || [], { empty: 'None yet: the portal is private, or nobody came.' })),
    block('Searches', null, table([
      { label: 'Query', render: (r) => r.query },
      { label: 'Searches', num: true, render: (r) => int(r.count) },
      { label: 'Results', num: true, render: (r) => (r.results === 0 ? h('span', null, '0 ', tag('warn', 'alert', 'no results')) : int(r.results)) },
    ], d.searches || [])),
    block('Devices', null, table([
      { label: 'Device', render: (r) => deviceName(r.device) },
      { label: 'Sessions', num: true, render: (r) => int(r.sessions) },
      { label: 'Share', num: true, render: share(d.devices || [], 'sessions') },
    ], d.devices || [])),
    block('Countries', null, table([
      { label: 'Country', render: (r) => country(r.country) },
      { label: 'Sessions', num: true, render: (r) => int(r.sessions) },
      { label: 'Share', num: true, render: share(d.countries || [], 'sessions') },
    ], d.countries || [])));

  const range = d.from && d.to ? `${F_DAY.format(dayMs(d.from))} – ${F_DAY.format(dayMs(d.to))}` : `Last ${state.days} days`;
  return h('div', { class: 'page' },
    pageHead('Overview', `${range}. Times are shown in Kyiv time.${state.owner ? ' Your own visits are included.' : ''}`),
    stats, chartCard, grid);
}

// ---- Testers
const statusTag = (u) => (u.revoked_at ? tag('error', 'x', 'Revoked') : !u.first_seen_at ? tag('warn', 'info', 'Not opened yet') : tag('ok', 'check', 'Active'));

async function testersScreen(ctx) {
  const users = await api('users', { signal: ctx.signal });
  const tableHost = h('div');
  const revealHost = h('div');
  const formError = h('p', { class: 'form-error', role: 'alert', hidden: true });

  async function loadTable() {
    const rows = await api('users', { signal: ctx.signal });
    if (!ctx.alive()) return;
    renderTable(rows);
  }
  function renderTable(rows) {
    tableHost.replaceChildren(table([
      { label: 'Tester', render: (u) => [h('a', { href: testerHref(u.id) }, u.name), u.note && h('span', { class: 'sub' }, u.note)] },
      { label: 'First seen', render: (u) => (u.first_seen_at ? when(u.first_seen_at) : '—') },
      { label: 'Last seen', render: (u) => (u.last_seen_at ? when(u.last_seen_at) : '—') },
      { label: 'Sessions', num: true, render: (u) => int(u.sessions) },
      { label: 'Pages', num: true, render: (u) => int(u.pageviews) },
      { label: 'Clicks', num: true, render: (u) => int(u.clicks) },
      { label: 'Questions', num: true, render: (u) => int(u.questions) },
      { label: 'Device', render: (u) => (u.last_device ? deviceName(u.last_device) : '—') },
      { label: 'Status', render: statusTag },
      { label: '', render: (u) => (u.revoked_at || u.id === 'owner' ? '' : h('button', { type: 'button', class: 'btn btn--small', onclick: () => revoke(u) }, 'Revoke', h('span', { class: 'sr-only' }, ` ${u.name}`))) },
    ], rows, { rowHref: (u) => testerHref(u.id), empty: 'No testers yet — create an invite above and send the link.' }));
  }
  async function revoke(u) {
    const ok = await confirmAction({ title: `Revoke ${u.name}?`, text: 'Their link and cookie stop working within a minute. Everything they already did stays in the data.', action: 'Revoke' });
    if (!ok) return;
    try {
      await api(`invites/${encodeURIComponent(u.id)}/revoke`, { method: 'POST', body: {} });
      if (state.invite?.id === u.id) { state.invite = null; renderReveal(); }
      await loadTable();
    } catch (err) {
      if (ctx.alive()) tableHost.prepend(emptyState(err.message, 'error'));
    }
  }

  function renderReveal() {
    const inv = state.invite;
    if (!inv) { revealHost.replaceChildren(); return; }
    const input = h('input', { type: 'text', readonly: true, value: inv.link, 'aria-label': `Invite link for ${inv.name}` });
    const copyBtn = h('button', { type: 'button', class: 'btn btn--primary btn--small' }, icon('copy'), 'Copy link');
    copyBtn.addEventListener('click', async () => {
      const ok = await copyText(inv.link, input);
      copyBtn.replaceChildren(icon(ok ? 'check' : 'alert'), ok ? 'Copied' : 'Press ⌘C to copy');
      input.select();
    });
    revealHost.replaceChildren(h('section', { class: 'reveal', 'aria-labelledby': 'reveal-title' },
      h('h2', { class: 'reveal__title', id: 'reveal-title' }, icon('key'), `Invite link for ${inv.name}`),
      h('div', { class: 'reveal__row' }, input, copyBtn),
      h('p', { class: 'reveal__warn' }, icon('alert'), `Only shown now. Anyone with this link can open OpenUA as ${inv.name}.`),
      h('div', null, h('button', { type: 'button', class: 'btn btn--quiet btn--small', onclick: () => { state.invite = null; renderReveal(); } }, 'I copied it, hide'))));
    input.focus();
    input.select();
  }

  const nameIn = h('input', { id: 'inv-name', name: 'name', type: 'text', required: true, maxlength: 80, autocomplete: 'off', placeholder: 'Олена (бухгалтерка)' });
  const noteIn = h('input', { id: 'inv-note', name: 'note', type: 'text', maxlength: 200, autocomplete: 'off', placeholder: 'Optional: who they are, what they will test' });
  const submit = h('button', { type: 'submit', class: 'btn btn--primary' }, 'Create invite');
  const form = h('form', { class: 'card-form', novalidate: true },
    h('h2', null, 'New invite'),
    h('div', { class: 'card-form__row' },
      h('div', { class: 'fld' }, h('label', { for: 'inv-name' }, 'Name (required)'), nameIn),
      h('div', { class: 'fld' }, h('label', { for: 'inv-note' }, 'Note'), noteIn),
      submit),
    formError);
  form.addEventListener('submit', async (e) => {
    e.preventDefault();
    const name = nameIn.value.trim();
    formError.hidden = true;
    nameIn.removeAttribute('aria-invalid');
    if (!name) {
      nameIn.setAttribute('aria-invalid', 'true');
      formError.textContent = 'Give the tester a name so you can tell their sessions apart.';
      formError.hidden = false;
      nameIn.focus();
      return;
    }
    submit.disabled = true;
    submit.setAttribute('aria-busy', 'true');
    try {
      const res = await api('invites', { method: 'POST', body: { name, note: noteIn.value.trim() } });
      if (!ctx.alive()) return;
      state.invite = { id: res.id, name: res.name || name, link: res.link };
      form.reset();
      renderReveal();
      await loadTable();
    } catch (err) {
      if (ctx.alive()) { formError.textContent = err.message || 'Could not create the invite.'; formError.hidden = false; }
    } finally {
      submit.disabled = false;
      submit.removeAttribute('aria-busy');
    }
  });

  renderTable(users);
  renderReveal();
  return h('div', { class: 'page' },
    pageHead('Testers', 'Every tester gets their own link, so each click and question is tied to a named person.'),
    form, revealHost, tableHost);
}

// ---- One tester's sessions
async function testerScreen(ctx) {
  const id = ctx.parts[1];
  const [users, sessions] = await Promise.all([
    api('users', { signal: ctx.signal }),
    api('sessions', { params: { user: id, limit: 50 }, signal: ctx.signal }),
  ]);
  const user = users.find((u) => u.id === id);
  const name = user?.name || sessions[0]?.name || id;
  const facts = user && h('dl', { class: 'facts' },
    ...[['Status', statusTag(user)], ['Invited', dt(user.created_at)], ['First seen', user.first_seen_at ? dt(user.first_seen_at) : '—'], ['Last seen', user.last_seen_at ? dt(user.last_seen_at) : '—'],
      ['Sessions', int(user.sessions)], ['Questions', int(user.questions)]].map(([k, v]) => h('div', null, h('dt', null, k), h('dd', null, v))));
  return h('div', { class: 'page' },
    crumbs([{ label: 'Testers', href: '#/testers' }, { label: name }]),
    pageHead(name, user?.note || null),
    facts,
    h('section', { class: 'adm-block' }, h('h2', null, 'Sessions'),
      table([
        { label: 'Started', render: (s) => h('a', { href: sessionHref(s.id) }, dt(s.started_at)) },
        { label: 'Length', num: true, render: (s) => dur(s.duration_s) },
        { label: 'Device', render: (s) => deviceName(s.device) },
        { label: 'Screen', render: (s) => (s.viewport_w ? `${s.viewport_w}×${s.viewport_h}` : '—') },
        { label: 'Where', render: place },
        { label: 'Pages', num: true, render: (s) => int(s.pageviews) },
        { label: 'Events', num: true, render: (s) => int(s.events) },
        { label: 'Questions', num: true, render: (s) => int(s.questions) },
      ], sessions, { rowHref: (s) => sessionHref(s.id), empty: 'No sessions yet — this tester has not opened their link.' })));
}

// ---- One session, as a story
function describe(e, session) {
  const d = asObj(e.data);
  const q = (t) => h('span', { class: 'tl__q' }, `“${t}”`);
  const code = (t) => h('code', { class: 'tl__code' }, t);
  const path = e.route ? code(routeText(e.route)) : 'a page';
  const quiet = { quiet: true };
  switch (e.type) {
    case 'session_start': return { icon: 'play', parts: [`Session started${d.touch ? ' on a touch screen' : ''}`], ...quiet };
    case 'pageview': return { icon: 'page', parts: ['Opened page ', path], sub: e.label };
    case 'leave': return { icon: 'leave', parts: ['Left page ', path, e.value != null ? ` after ${msDur(e.value)}` : '', d.scroll != null ? `, scrolled ${Math.round(d.scroll)}%` : ''] };
    case 'click': {
      const where = e.target ? [' (', code(e.target), ')'] : [];
      if (d.interactive === false) return { icon: 'dead', kind: 'dead', flag: 'Dead click', parts: ['Clicked ', e.label ? q(e.label) : 'something', ...where, ' — nothing happened'] };
      return { icon: 'click', parts: ['Clicked ', e.label ? q(e.label) : 'an element', ...where, d.external ? ' (opens another site)' : ''] };
    }
    case 'rage': return { icon: 'rage', kind: 'rage', flag: 'Rage click', parts: [`Clicked ${e.value ? `${e.value} times` : 'repeatedly'} in a row on `, e.label ? q(e.label) : 'an element'] };
    case 'search': return { icon: 'search', parts: ['Searched ', q(e.label || ''), e.value != null ? ` — ${e.value} ${e.value === 1 ? 'result' : 'results'}` : ''] };
    case 'copy': return { icon: 'copy', parts: ['Copied ', q(e.label || ''), e.value ? ` (${e.value} characters)` : ''] };
    case 'error': return { icon: 'alert', kind: 'error', flag: 'Error', parts: [e.label || 'A script error'], sub: [d.source, d.line != null ? `line ${d.line}` : null].filter(Boolean).join(' · ') };
    case 'perf': return { icon: 'gauge', parts: [`Page loaded in ${msDur(e.value)}`, d.ttfb != null ? ` (server ${Math.round(d.ttfb)} ms)` : ''], ...quiet };
    case 'hidden': return { icon: 'tab', parts: ['Switched to another tab'], ...quiet };
    case 'visible': return { icon: 'tab', parts: ['Came back to the tab'], ...quiet };
    case 'notice': return { icon: 'info', parts: [e.label === 'accepted' ? 'Accepted the recording notice' : 'Saw the recording notice'], ...quiet };
    default: return { icon: 'dot', parts: [`${e.type}${e.label ? `: ${e.label}` : ''}`], ...quiet };
  }
}

function timelineItem(entry, startMs) {
  const rel0 = rel(entry.ms - startMs);
  if (entry.kind === 'copilot') {
    const c = entry.row;
    const tools = [...new Set(asList(c.tools).map((t) => t?.name).filter(Boolean))];
    const sources = asList(c.sources).map((s) => s?.name || s?.id).filter(Boolean);
    const tokens = (c.input_tokens || c.output_tokens) ? `${int(c.input_tokens)} in / ${int(c.output_tokens)} out tokens` : null;
    return h('li', { class: 'tl__item tl__item--copilot' },
      h('span', { class: 'tl__time', title: F_FULL.format(new Date(entry.ms)) }, rel0),
      h('span', { class: 'tl__icon' }, icon('chat')),
      h('div', { class: 'tl__body' },
        h('span', null, 'Asked the copilot: ', h('span', { class: 'tl__q' }, `“${c.question}”`)),
        c.error && h('span', { class: 'tl__sub' }, tag('error', 'alert', 'Error'), ` ${c.error}`),
        h('details', { class: 'ans' }, h('summary', null, c.answer ? 'Show answer' : 'No answer was given'), c.answer && h('div', { class: 'ans__text plain' }, c.answer)),
        h('div', { class: 'meta-line' },
          tools.length ? h('span', { class: 'wrap' }, `Tools: ${tools.join(', ')}`) : null,
          sources.length ? h('span', { class: 'wrap' }, `Sources: ${sources.join(', ')}`) : null,
          tokens && h('span', null, tokens),
          c.ms != null && h('span', null, msDur(c.ms)),
          c.model && h('span', null, c.model))));
  }
  const info = describe(entry.row);
  return h('li', { class: `tl__item${info.kind ? ` tl__item--${info.kind}` : ''}${info.quiet ? ' tl__item--quiet' : ''}` },
    h('span', { class: 'tl__time', title: F_FULL.format(new Date(entry.ms)) }, rel0),
    h('span', { class: 'tl__icon' }, icon(info.icon)),
    h('div', { class: 'tl__body' },
      info.flag && h('span', { class: 'tl__tag' }, tag(info.kind === 'error' ? 'error' : 'warn', info.icon, info.flag)),
      info.parts,
      info.sub ? h('span', { class: 'tl__sub' }, info.sub) : null));
}

async function sessionScreen(ctx) {
  const id = ctx.parts[1];
  const data = await api(`sessions/${encodeURIComponent(id)}`, { signal: ctx.signal });
  const s = data.session || {};
  const entries = [
    ...(data.events || []).map((row, i) => ({ kind: 'event', row, ms: toDate(row.ts)?.getTime() ?? 0, order: i })),
    ...(data.copilot || []).map((row, i) => ({ kind: 'copilot', row, ms: toDate(row.ts)?.getTime() ?? 0, order: 1e6 + i })),
  ].sort((a, b) => a.ms - b.ms || a.order - b.order);
  const startMs = toDate(s.started_at)?.getTime() ?? entries[0]?.ms ?? 0;
  const flags = entries.filter((e) => e.kind === 'event' && ['rage', 'error'].includes(e.row.type) || (e.kind === 'event' && e.row.type === 'click' && asObj(e.row.data).interactive === false)).length;

  const fact = (k, v, cls) => h('div', { class: cls }, h('dt', null, k), h('dd', null, v ?? '—'));
  const facts = h('dl', { class: 'facts' },
    fact('Tester', s.user_id ? h('a', { class: 'link', href: testerHref(s.user_id) }, s.name || s.user_id) : '—'),
    fact('Started', dt(s.started_at)),
    fact('Length', dur(s.duration_s)),
    fact('Device', deviceName(s.device)),
    fact('Screen', s.viewport_w ? `${s.viewport_w}×${s.viewport_h} px` : '—'),
    fact('Where', place(s)),
    fact('Language', [s.lang && `portal ${s.lang}`, s.browser_lang && `browser ${s.browser_lang}`].filter(Boolean).join(' · ') || '—'),
    fact('Time zone', s.tz),
    fact('Came from', s.referrer || 'direct'),
    fact('Browser', s.ua && h('span', { class: 'mono' }, s.ua), 'fact--wide'));

  return h('div', { class: 'page' },
    crumbs([{ label: 'Testers', href: '#/testers' }, s.user_id ? { label: s.name || s.user_id, href: testerHref(s.user_id) } : { label: 'Session' }, { label: dt(s.started_at) }]),
    pageHead(`${s.name || 'Session'} · ${dt(s.started_at)}`, `${int(entries.length)} things happened${flags ? `, ${flags} worth a look` : ''}. Times are relative to the start of the session.`),
    facts,
    entries.length ? h('ol', { class: 'tl' }, entries.map((e) => timelineItem(e, startMs))) : emptyState('This session recorded no events.'));
}

// ---- Heatmaps
const DEVICES = [['desktop', 1280], ['tablet', 820], ['mobile', 390]];
const DEVICE_W = Object.fromEntries(DEVICES);
const KINDS = [['move', 'Cursor movement'], ['click', 'Clicks']];
let heatLut = null;

function cssColor(name) {
  return getComputedStyle(document.documentElement).getPropertyValue(name).trim();
}
function cssRgb(name) {
  const c = document.createElement('canvas');
  c.width = 1; c.height = 1;
  const x = c.getContext('2d', { willReadFrequently: true });
  x.fillStyle = cssColor(name);
  x.fillRect(0, 0, 1, 1);
  const px = x.getImageData(0, 0, 1, 1).data;
  return [px[0], px[1], px[2]];
}
/** One sequential scale: transparent -> cobalt -> amber -> red, read from the page's own tokens. */
function buildLut() {
  const stops = ['--heat-low', '--heat-mid', '--heat-high'].map(cssRgb);
  const lut = new Uint8ClampedArray(256 * 4);
  for (let i = 0; i < 256; i += 1) {
    const t = i / 255;
    const p = t * 2;
    const seg = Math.min(1, Math.floor(p));
    const f = p - seg;
    for (let c = 0; c < 3; c += 1) lut[i * 4 + c] = stops[seg][c] + (stops[seg + 1][c] - stops[seg][c]) * f;
    lut[i * 4 + 3] = Math.round(255 * Math.min(1, t * 2.4) * 0.84);
  }
  return lut;
}

function drawHeat(canvas, data, box, kind) {
  const W = canvas.width;
  const Hh = canvas.height;
  const ctx = canvas.getContext('2d');
  ctx.clearRect(0, 0, W, Hh);
  const cells = data.cells || [];
  if (!cells.length) return;
  heatLut ||= buildLut();
  const k = Math.min(0.5, Math.sqrt(6e6 / (W * Hh)));
  const aw = Math.max(1, Math.round(W * k));
  const ah = Math.max(1, Math.round(Hh * k));
  // Density map: every cell splats a gaussian bump, weighted by its count; the sum is normalised to the busiest spot.
  const radius = (kind === 'click' ? 0.018 : 0.026) * box.width;
  const rr = Math.max(kind === 'click' ? 14 : 18, radius) * k; // radius in map pixels
  const half = Math.ceil(rr * 1.6);
  const side = half * 2 + 1;
  const kernel = new Float32Array(side * side);
  for (let ky = 0; ky < side; ky += 1) {
    for (let kx = 0; kx < side; kx += 1) {
      const dx = (kx - half) / rr;
      const dy = (ky - half) / rr;
      kernel[ky * side + kx] = Math.exp(-(dx * dx + dy * dy) * 1.6);
    }
  }
  const dens = new Float32Array(aw * ah);
  const pos = (c) => [(box.left + ((c[0] + 0.5) / 100) * box.width) * k, (c[1] * 10 + 5) * k];
  for (const c of cells) {
    const [px0, py0] = pos(c).map(Math.round);
    for (let ky = 0; ky < side; ky += 1) {
      const y = py0 - half + ky;
      if (y < 0 || y >= ah) continue;
      for (let kx = 0; kx < side; kx += 1) {
        const x = px0 - half + kx;
        if (x >= 0 && x < aw) dens[y * aw + x] += kernel[ky * side + kx] * c[2];
      }
    }
  }
  let top = 0;
  for (let i = 0; i < dens.length; i += 1) if (dens[i] > top) top = dens[i];
  const img = new ImageData(aw, ah);
  const px = img.data;
  for (let i = 0; i < dens.length; i += 1) {
    const idx = Math.round(Math.pow(dens[i] / (top || 1), 0.7) * 255) * 4;
    px[i * 4] = heatLut[idx]; px[i * 4 + 1] = heatLut[idx + 1]; px[i * 4 + 2] = heatLut[idx + 2]; px[i * 4 + 3] = heatLut[idx + 3];
  }
  const alpha = document.createElement('canvas');
  alpha.width = aw; alpha.height = ah;
  alpha.getContext('2d').putImageData(img, 0, 0);
  ctx.imageSmoothingEnabled = true;
  ctx.imageSmoothingQuality = 'high';
  ctx.drawImage(alpha, 0, 0, W, Hh);
  if (kind === 'click') {
    ctx.fillStyle = cssColor('--color-ink');
    ctx.strokeStyle = cssColor('--color-paper');
    ctx.lineWidth = 2;
    const dots = cells.length > 400 ? [...cells].sort((a, b) => b[2] - a[2]).slice(0, 400) : cells; // keep the dots readable
    for (const c of dots) {
      const [x, y] = pos(c).map((v) => v / k);
      ctx.beginPath();
      ctx.arc(x, y, 3 + Math.min(4, Math.log2(c[2] + 1)), 0, Math.PI * 2);
      ctx.stroke();
      ctx.fill();
    }
  }
}

async function heatScreen(ctx) {
  const list = await api('heat-routes', { days: true, signal: ctx.signal });
  if (!list.length) {
    return h('div', { class: 'page' }, pageHead('Heatmaps', 'Where testers move the cursor and click, drawn on top of the real page.'),
      emptyState('No heat data yet — share an invite link. Movement and clicks appear here after a tester browses a few pages.'));
  }
  const routes = [...new Set(list.map((r) => r.route))];
  const find = (route, device, kind) => list.find((r) => r.route === route && r.device === device && r.kind === kind);
  const samplesFor = (route, device) => list.filter((r) => r.route === route && r.device === device).reduce((a, r) => a + r.samples, 0);
  const bestDevice = (route) => DEVICES.map(([d]) => d).sort((a, b) => samplesFor(route, b) - samplesFor(route, a))[0];
  const bestKind = (route, device) => (find(route, device, 'move') ? 'move' : 'click');

  const sel = {};
  const wanted = ctx.query;
  sel.route = routes.includes(wanted.get('route')) ? wanted.get('route') : routes[0];
  sel.device = DEVICE_W[wanted.get('device')] ? wanted.get('device') : bestDevice(sel.route);
  sel.kind = DEVICE_W[wanted.get('device')] && ['move', 'click'].includes(wanted.get('kind')) ? wanted.get('kind') : bestKind(sel.route, sel.device);

  const routeSel = h('select', { id: 'hm-route' });
  const deviceSel = h('select', { id: 'hm-device' });
  const kindSel = h('select', { id: 'hm-kind' });
  const fillSelects = () => {
    routeSel.replaceChildren(...routes.map((r) => h('option', { value: r, selected: r === sel.route }, `${routeText(r)} · ${int(Math.max(...list.filter((x) => x.route === r).map((x) => x.sessions)))} sessions`)));
    deviceSel.replaceChildren(...DEVICES.map(([d, w]) => h('option', { value: d, selected: d === sel.device }, `${cap(d)} (${w} px)${samplesFor(sel.route, d) ? '' : ' · no data'}`)));
    kindSel.replaceChildren(...KINDS.map(([k, l]) => h('option', { value: k, selected: k === sel.kind }, `${l}${find(sel.route, sel.device, k) ? '' : ' · no data'}`)));
  };
  fillSelects();

  const status = h('p', { class: 'heat-status', role: 'status' }, 'Loading…');
  const redraw = h('button', { type: 'button', class: 'btn btn--small' }, 'Redraw');
  const legend = h('span', { class: 'heat-legend' }, 'fewer', h('span', { class: 'heat-legend__ramp', role: 'img', 'aria-label': 'Colour scale from fewer to more' }), 'more');
  const stageHost = h('div', { class: 'heat-stage' });

  let seq = 0;
  let current = null; // { data, frame, iframe, canvas, W, H }
  let resizeObs = null;
  const applyScale = () => {
    if (!current) return;
    const sc = Math.min(1, (stageHost.clientWidth || current.W) / current.W);
    current.frame.style.transform = `scale(${sc})`;
    current.scaleBox.style.width = `${current.W * sc}px`;
    current.scaleBox.style.height = `${current.H * sc}px`;
  };

  function measure() {
    const { iframe, W } = current;
    try {
      const view = iframe.contentDocument?.querySelector('#view');
      if (view) {
        const r = view.getBoundingClientRect();
        if (r.width > 0) return { left: r.left, width: r.width, real: true };
      }
    } catch { /* not same-origin, or still loading */ }
    const width = Math.min(W, 1280);
    return { left: (W - width) / 2, width, real: false };
  }
  function paint() {
    if (!current) return;
    const box = measure();
    current.frame.classList.toggle('heat-frame--blank', !box.real);
    drawHeat(current.canvas, current.data, box, sel.kind);
    const samples = (current.data.cells || []).reduce((a, c) => a + c[2], 0);
    status.textContent = `${int(current.data.sessions)} sessions · ${int(samples)} samples${box.real ? '' : ' · page preview unavailable, drawn on a blank page'}`;
  }

  async function load() {
    const my = ++seq;
    current = null;
    stageHost.replaceChildren(skeleton());
    status.textContent = 'Loading…';
    let data;
    try {
      data = await api('heatmap', { params: { route: sel.route, device: sel.device, kind: sel.kind }, days: true, signal: ctx.signal });
    } catch (err) {
      if (err.name === 'AbortError' || my !== seq || !ctx.alive()) return;
      stageHost.replaceChildren(emptyState(err.message, 'error'));
      status.textContent = '';
      return;
    }
    if (my !== seq || !ctx.alive()) return;
    if (!data.cells?.length) {
      stageHost.replaceChildren(emptyState('No heat data for this page, device and kind yet. Try another combination.'));
      status.textContent = '0 sessions · 0 samples';
      return;
    }
    const W = DEVICE_W[sel.device];
    const Hh = clamp(Math.max(900, Number(data.page_h) || 0), 900, 16000);
    const iframe = h('iframe', { title: `Preview of ${routeText(sel.route)}`, scrolling: 'no', tabindex: '-1', 'aria-hidden': 'true' });
    const canvas = h('canvas', { role: 'img', 'aria-label': `${sel.kind === 'click' ? 'Click' : 'Cursor movement'} heat layer for ${routeText(sel.route)} on ${sel.device}` });
    canvas.width = W; canvas.height = Hh;
    const frame = h('div', { class: 'heat-frame' }, iframe, canvas);
    frame.style.width = `${W}px`; frame.style.height = `${Hh}px`;
    const scaleBox = h('div', { class: 'heat-scale' }, frame);
    current = { data, frame, scaleBox, iframe, canvas, W, H: Hh };
    stageHost.replaceChildren(scaleBox);
    applyScale();
    status.textContent = 'Measuring the page…';
    iframe.addEventListener('load', async () => {
      await sleep(1200); // the portal renders its views asynchronously
      if (my === seq && ctx.alive()) paint();
    }, { once: true });
    // Only ever frame a real portal route (the Worker already drops anything else): never a tester-made URL.
    if (SAFE_ROUTE.test(sel.route)) iframe.src = `/?notrack=1#${sel.route}`;
    else status.textContent = 'This page address is not one of the portal\u2019s pages, so it is not shown.';
  }

  const sync = () => {
    const q = new URLSearchParams({ route: sel.route, device: sel.device, kind: sel.kind });
    history.replaceState(null, '', `#/heat?${q}`);
    fillSelects();
    load();
  };
  routeSel.addEventListener('change', () => {
    sel.route = routeSel.value;
    if (!samplesFor(sel.route, sel.device)) sel.device = bestDevice(sel.route);
    if (!find(sel.route, sel.device, sel.kind)) sel.kind = bestKind(sel.route, sel.device);
    sync();
  });
  deviceSel.addEventListener('change', () => {
    sel.device = deviceSel.value;
    if (!find(sel.route, sel.device, sel.kind)) sel.kind = bestKind(sel.route, sel.device);
    sync();
  });
  kindSel.addEventListener('change', () => { sel.kind = kindSel.value; sync(); });
  redraw.addEventListener('click', () => { if (current) { status.textContent = 'Measuring the page…'; paint(); } else load(); });

  resizeObs = new ResizeObserver(applyScale);
  resizeObs.observe(stageHost);
  ctx.cleanups.push(() => resizeObs.disconnect());
  ctx.after.push(load);

  return h('div', { class: 'page' },
    pageHead('Heatmaps', 'Where testers move the cursor and click, drawn on top of the real page. Warmer means more.'),
    h('div', { class: 'heat-controls' },
      h('div', { class: 'fld fld--grow' }, h('label', { for: 'hm-route' }, 'Page'), routeSel),
      h('div', { class: 'fld' }, h('label', { for: 'hm-device' }, 'Device'), deviceSel),
      h('div', { class: 'fld' }, h('label', { for: 'hm-kind' }, 'Show'), kindSel)),
    h('div', { class: 'heat-bar' }, status, h('div', { class: 'page-head__actions' }, legend, redraw)),
    stageHost);
}

// ---- Copilot conversations
async function copilotScreen(ctx) {
  const rows = await api('copilot', { params: { limit: 200 }, signal: ctx.signal });
  const testers = [...new Map(rows.map((r) => [r.user_id, r.name || r.user_id])).entries()];
  let who = '';
  let text = '';
  const listHost = h('div', { class: 'convos' });
  const count = h('p', { class: 'hint', role: 'status' });

  const card = (c) => {
    const tools = [...new Set(asList(c.tools).map((t) => t?.name).filter(Boolean))];
    const sources = asList(c.sources);
    const tokensIn = (c.input_tokens || 0) + (c.cache_read || 0) + (c.cache_write || 0);
    return h('article', { class: 'convo' },
      h('div', { class: 'convo__head' },
        h('a', { href: testerHref(c.user_id) }, c.name || c.user_id),
        h('span', { title: toDate(c.ts) ? F_FULL.format(toDate(c.ts)) : '' }, dt(c.ts)),
        c.session_id && h('a', { class: 'link', href: sessionHref(c.session_id) }, 'Open session'),
        c.error && tag('error', 'alert', 'Error')),
      h('p', { class: 'convo__q' }, c.question),
      c.error && h('p', { class: 'form-error' }, c.error),
      h('details', { class: 'ans' }, h('summary', null, c.answer ? 'Show answer' : 'No answer was given'), c.answer && h('div', { class: 'ans__text plain' }, c.answer)),
      sources.length ? h('div', { class: 'chips', 'aria-label': 'Sources' }, sources.map((s) => h('span', { class: 'chip-s' }, s?.name || s?.id || '?'))) : null,
      h('div', { class: 'meta-line' },
        tools.length ? h('span', { class: 'wrap' }, `Tools: ${tools.join(', ')}`) : null,
        h('span', null, `${int(tokensIn)} in / ${int(c.output_tokens)} out tokens`),
        h('span', null, money(c.cost_usd)),
        h('span', null, msDur(c.ms)),
        c.rounds > 1 && h('span', null, `${c.rounds} rounds`),
        c.model && h('span', null, c.model)));
  };
  const apply = () => {
    const needle = text.trim().toLowerCase();
    const shown = rows.filter((c) => (!who || c.user_id === who)
      && (!needle || `${c.question || ''}\n${c.answer || ''}`.toLowerCase().includes(needle)));
    const cost = shown.reduce((a, c) => a + (Number(c.cost_usd) || 0), 0);
    count.textContent = `${shown.length} of ${rows.length} conversations · ${money(cost)} total`;
    listHost.replaceChildren(...(shown.length ? shown.map(card) : [emptyState(rows.length ? 'Nothing matches those filters.' : 'No copilot questions yet — share an invite link.')]));
  };

  const whoSel = h('select', { id: 'cp-who' }, h('option', { value: '' }, 'All testers'), testers.map(([id, name]) => h('option', { value: id }, name)));
  const search = h('input', { id: 'cp-q', type: 'search', placeholder: 'Search questions and answers', autocomplete: 'off' });
  whoSel.addEventListener('change', () => { who = whoSel.value; apply(); });
  let timer = 0;
  search.addEventListener('input', () => { clearTimeout(timer); timer = setTimeout(() => { text = search.value; apply(); }, 150); });
  ctx.cleanups.push(() => clearTimeout(timer));

  apply();
  return h('div', { class: 'page' },
    pageHead('Copilot', 'Every question testers asked the copilot, with the answer they got and what it cost.'),
    h('div', { class: 'heat-controls' },
      h('div', { class: 'fld' }, h('label', { for: 'cp-who' }, 'Tester'), whoSel),
      h('div', { class: 'fld fld--grow' }, h('label', { for: 'cp-q' }, 'Search'), search)),
    count, listHost);
}

// ---- Errors
async function errorsScreen(ctx) {
  const rows = await api('errors', { params: { limit: 200 }, signal: ctx.signal });
  return h('div', { class: 'page' },
    pageHead('Errors', 'Script errors and failed requests the testers ran into.'),
    table([
      { label: 'When', render: (r) => h('span', { title: toDate(r.ts) ? F_FULL.format(toDate(r.ts)) : '' }, dt(r.ts)) },
      { label: 'Tester', render: (r) => (r.user_id ? h('a', { class: 'link', href: testerHref(r.user_id) }, r.name || r.user_id) : '—') },
      { label: 'Page', render: (r) => h('span', { class: 'mono' }, routeText(r.route)) },
      { label: 'Message', render: (r) => [tag('error', 'alert', 'Error'), ' ', r.label || '(no message)'] },
      { label: 'Where', render: (r) => { const d = asObj(r.data); return [d.source, d.line != null ? `line ${d.line}` : null].filter(Boolean).join(' · ') || '—'; } },
      { label: '', render: (r) => (r.session_id ? h('a', { class: 'link', href: sessionHref(r.session_id) }, 'Open session') : '') },
    ], rows, { empty: 'No errors recorded. Nice.' }));
}

// ------------------------------------------------------------------ router
const SCREENS = [
  { match: (p) => p[0] === '' || p[0] === 'overview', nav: 'overview', title: 'Overview', run: overviewScreen },
  { match: (p) => p[0] === 'testers', nav: 'testers', title: 'Testers', run: testersScreen },
  { match: (p) => p[0] === 'tester' && p[1], nav: 'testers', title: 'Tester', run: testerScreen },
  { match: (p) => p[0] === 'session' && p[1], nav: 'testers', title: 'Session', run: sessionScreen },
  { match: (p) => p[0] === 'heat', nav: 'heat', title: 'Heatmaps', run: heatScreen },
  { match: (p) => p[0] === 'copilot', nav: 'copilot', title: 'Copilot', run: copilotScreen },
  { match: (p) => p[0] === 'errors', nav: 'errors', title: 'Errors', run: errorsScreen },
];

let renderId = 0;
let controller = null;
let cleanups = [];
let lastHash = null;

function parseHash() {
  const raw = location.hash.replace(/^#/, '') || '/';
  const [pathPart, queryPart = ''] = raw.split('?');
  const parts = pathPart.split('/').filter((x, i) => i > 0 || x !== '').map((x) => { try { return decodeURIComponent(x); } catch { return x; } });
  return { parts, query: new URLSearchParams(queryPart) };
}

async function render() {
  const id = ++renderId;
  controller?.abort();
  cleanups.forEach((fn) => { try { fn(); } catch { /* already gone */ } });
  cleanups = [];
  controller = new AbortController();
  const { parts, query } = parseHash();
  if (parts[0] !== 'testers') state.invite = null; // the invite link is shown once, then it is gone
  const screen = SCREENS.find((s) => s.match(parts)) || SCREENS[0];
  document.querySelectorAll('#nav [data-nav]').forEach((a) => {
    const on = a.dataset.nav === screen.nav;
    a.classList.toggle('is-active', on);
    if (on) a.setAttribute('aria-current', 'page'); else a.removeAttribute('aria-current');
  });
  document.title = `${screen.title} · OpenUA beta analytics`;
  app.setAttribute('aria-busy', 'true');
  app.replaceChildren(skeleton());

  const ctx = { parts, query, signal: controller.signal, cleanups, after: [], alive: () => id === renderId };
  let node;
  try {
    node = await screen.run(ctx);
  } catch (err) {
    if (id !== renderId || err.name === 'AbortError') return; // a newer screen owns the page
    node = errorScreen(err);
  }
  if (id !== renderId) return; // a slower, older request must never overwrite a newer screen
  app.replaceChildren(node);
  app.removeAttribute('aria-busy');
  ctx.after.forEach((fn) => fn());
  if (location.hash !== lastHash) { window.scrollTo(0, 0); app.focus({ preventScroll: true }); }
  lastHash = location.hash;
}

// ------------------------------------------------------------------ header controls
const periodEl = document.getElementById('period');
const ownerEl = document.getElementById('owner');
const exportEl = document.getElementById('export');
function syncControls() {
  periodEl.querySelectorAll('button').forEach((b) => b.setAttribute('aria-pressed', String(Number(b.dataset.days) === state.days)));
  ownerEl.checked = state.owner;
  exportEl.setAttribute('href', `/admin/api/export?days=${state.days}${state.owner ? '&owner=1' : ''}`);
}
const persist = () => { try { localStorage.setItem('oua-days', String(state.days)); localStorage.setItem('oua-owner', state.owner ? '1' : '0'); } catch { /* per-viewer convenience only */ } };
periodEl.addEventListener('click', (e) => {
  const b = e.target.closest('button[data-days]');
  if (!b || Number(b.dataset.days) === state.days) return;
  state.days = Number(b.dataset.days);
  persist(); syncControls(); render();
});
ownerEl.addEventListener('change', () => { state.owner = ownerEl.checked; persist(); syncControls(); render(); });
exportEl.addEventListener('click', async (e) => {
  if (!MOCK) return;
  e.preventDefault();
  const blob = new Blob([JSON.stringify(mock.snapshot(state.days), null, 2)], { type: 'application/json' });
  const a = h('a', { href: URL.createObjectURL(blob), download: 'openua-analytics-mock.json' });
  document.body.append(a); a.click(); a.remove();
});
if (MOCK) document.getElementById('mock-tag').hidden = false;

syncControls();
window.addEventListener('hashchange', render);
if (!location.hash) history.replaceState(null, '', `${location.pathname}${location.search}#/`);
render();
