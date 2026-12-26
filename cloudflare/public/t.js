// OpenUA beta analytics: records clicks, cursor/tap heat, page views, searches, copies and errors,
// and sends them to /t/e in small batches. Contract: cloudflare/ANALYTICS.md.
// Never records what is typed into fields, except the ⌘K search query (and the copilot question,
// which the Worker logs itself). Off inside iframes, with ?notrack (the dashboard's heatmap view) and
// for testers who chose "Don't record me" (localStorage + cookie ou_optout, also honoured server-side).
// A copilot used with the visitor's own key (<html data-ou-key>, [data-private]) is not recorded at all:
// no clicks in it, no question in the address, no ⌘K text (it may be that question), no error texts.
// Saved chats are never recorded either: a chat's address (#/ask/<id>) is sent as /ask, and their titles, list
// and search are inside [data-private].
(() => {
  'use strict';
  if (window.top !== window || new URLSearchParams(location.search).has('notrack')) return;
  const OPT_OUT_KEY = 'ou_optout';
  try { if (localStorage.getItem(OPT_OUT_KEY)) return; } catch (_) { /* storage blocked: track, cookie still applies */ }
  if (document.cookie.split(';').some((c) => c.trim() === `${OPT_OUT_KEY}=1`)) return;

  const ENDPOINT = '/t/e';
  const FLUSH_MS = 15000; // one D1 row per batch: fewer, fuller batches
  const MAX_QUEUE = 100;
  const MAX_CELLS = 2000;
  const MAX_CELL_WEIGHT = 100;
  const MOVE_SAMPLE_MS = 120;
  const ROW_PX = 10;
  const IDLE_SESSION_MS = 30 * 60 * 1000;
  const NOTICE_KEY = 'ou_notice_v1';
  const FIXED_LAYERS = '.top, .tabs, .dock, .cmdk, .ou-notice';
  const INTERACTIVE = 'a, button, input, select, textarea, label, summary, [role="button"], [role="tab"], [role="option"], [tabindex]:not([tabindex="-1"])';
  const role = document.documentElement.dataset.ouRole || 'beta';
  // Only whether a key is saved, never its value. Storage is asked too: a slow page has not set data-ou-key yet.
  const ownKey = () => {
    if (document.documentElement.dataset.ouKey) return true;
    try { return 'openua.ownkey' in sessionStorage || 'openua.ownkey' in localStorage; } catch (_) { return false; }
  };
  // An API key somebody pasted in the wrong place is in nothing we record (the same rule as in web/js/ownkey.js).
  const KEY_IN_TEXT = /(?:(?<![A-Za-z])|(?<=%[\dA-Fa-f]{2}))(?:sk-[\w-]{16,}|AIza[\w-]{16,}|AQ\.[\w.-]{16,})/g;
  const masked = (text) => String(text || '').replace(KEY_IN_TEXT, '…');
  const isPrivate = (el) => Boolean(el.closest('[data-private]') || (ownKey() && el.closest('[data-ask]')));

  const store = {
    get(k) { try { return sessionStorage.getItem(k); } catch (_) { return null; } },
    set(k, v) { try { sessionStorage.setItem(k, v); } catch (_) { /* blocked */ } },
    lget(k) { try { return localStorage.getItem(k); } catch (_) { return null; } },
    lset(k, v) { try { localStorage.setItem(k, v); } catch (_) { /* blocked */ } },
  };

  // ------------------------------------------------------------- session
  function newId() {
    const bytes = new Uint8Array(12);
    crypto.getRandomValues(bytes);
    return 's_' + [...bytes].map((b) => b.toString(36).padStart(2, '0')).join('').slice(0, 20);
  }
  let sid = store.get('ou_sid');
  const lastActive = Number(store.get('ou_last') || 0);
  const fresh = !sid || Date.now() - lastActive > IDLE_SESSION_MS;
  if (fresh) sid = newId();
  function touch() {
    store.set('ou_sid', sid);
    store.set('ou_last', String(Date.now()));
    document.cookie = `ou_sid=${sid}; path=/; SameSite=Lax; Secure; max-age=${IDLE_SESSION_MS / 1000}`;
  }
  touch();

  function referrerOrigin() {
    try { return document.referrer ? new URL(document.referrer).origin : ''; } catch (_) { return ''; }
  }
  const device = () => (innerWidth < 768 ? 'mobile' : innerWidth < 1024 ? 'tablet' : 'desktop');
  const lang = () => store.lget('openua.lang') || document.documentElement.lang || '';
  const meta = () => ({
    device: device(), vw: innerWidth, vh: innerHeight, lang: lang(),
    blang: navigator.language || '', tz: Intl.DateTimeFormat().resolvedOptions().timeZone || '',
    ref: referrerOrigin(),
  });

  // ------------------------------------------------------------- routes
  // Every saved chat's address is the copilot's: which chat it was is nobody's business.
  const oneChat = (path) => path.replace(/^(#?\/ask)\/[^?#]*/, '$1');
  function route() {
    const raw = masked(location.hash.replace(/^#/, '')) || '/';
    const [path] = raw.split('?');
    return oneChat(path.startsWith('/') ? path : '/' + path).slice(0, 200);
  }
  const routeQuery = () => (ownKey() && route() === '/ask' ? '' : masked(location.hash.split('?')[1]).slice(0, 300));
  const title = () => masked(document.querySelector('#view h1')?.textContent || document.title).trim().slice(0, 160);

  // ------------------------------------------------------------- queue
  let queue = [];
  let heat = new Map(); // key route|device|kind -> Map(cellKey -> count)
  let cellCount = 0;
  let stopped = false;
  function push(type, fields = {}) {
    if (stopped) return;
    queue.push({ t: Date.now(), type, route: route(), ...fields });
    touch();
    if (queue.length >= MAX_QUEUE) flush();
  }
  function addHeat(kind, xPct, y) {
    if (stopped) return;
    const key = `${route()}|${device()}|${kind}`;
    let cells = heat.get(key);
    if (!cells) heat.set(key, (cells = new Map()));
    const cell = `${Math.max(0, Math.min(99, Math.floor(xPct)))},${Math.max(0, Math.floor(y / ROW_PX))}`;
    const count = cells.get(cell) || 0;
    if (!count && cellCount >= MAX_CELLS) return; // the server keeps at most this many per batch
    if (!count) cellCount += 1;
    cells.set(cell, Math.min(MAX_CELL_WEIGHT, count + 1));
  }
  function takeHeat() {
    const pageH = document.documentElement.scrollHeight;
    const rows = [];
    for (const [key, cells] of heat) {
      const [r, d, kind] = key.split('|');
      rows.push({ route: r, device: d, kind, page_h: pageH, cells: [...cells].map(([c, n]) => [...c.split(',').map(Number), n]) });
    }
    heat = new Map();
    cellCount = 0;
    return rows;
  }
  function flush(final = false) {
    if (stopped || (!queue.length && !heat.size)) return;
    const body = JSON.stringify({ v: 1, sid, meta: meta(), events: queue.splice(0, MAX_QUEUE), heat: takeHeat().slice(0, 20) });
    queue = queue.length > 1000 ? [] : queue; // never grow without bound if the server is unreachable
    const blob = new Blob([body], { type: 'text/plain' });
    if (final && navigator.sendBeacon && navigator.sendBeacon(ENDPOINT, blob)) return;
    fetch(ENDPOINT, { method: 'POST', body: blob, keepalive: body.length < 60000, credentials: 'same-origin' }).catch(() => {});
  }
  setInterval(() => flush(), FLUSH_MS);

  // ------------------------------------------------------------- geometry
  function column() {
    const view = document.getElementById('view');
    return view ? view.getBoundingClientRect() : { left: 0, width: innerWidth };
  }
  const xPctOf = (clientX) => { const c = column(); return c.width ? ((clientX - c.left) / c.width) * 100 : 0; };

  // ------------------------------------------------------------- describe elements
  function clean(text, max = 160) { return masked(text).replace(/\s+/g, ' ').trim().slice(0, max); }
  function describe(el) {
    if (!el || el.nodeType !== 1) return '';
    const tag = el.tagName.toLowerCase();
    const cls = [...el.classList].filter((c) => !c.startsWith('is-')).slice(0, 2).join('.');
    return (cls ? `${tag}.${cls}` : tag) + (el.id ? `#${el.id}` : '');
  }
  function labelOf(el) {
    if (!el) return '';
    if (el.matches('input, textarea, select')) return clean(el.getAttribute('aria-label') || el.placeholder || el.name || el.type);
    // A tile or card link holds a whole block of text: name it by its title instead.
    const heading = el.matches('a, button, [role="button"]') && el.querySelector('h1, h2, h3, h4, [class*="title"]');
    return clean(el.getAttribute('aria-label') || (heading && heading.textContent) || el.innerText || el.title || el.getAttribute('alt') || '');
  }

  // ------------------------------------------------------------- page views
  let current = null; // {route, title, start, visibleMs, visibleSince, scroll}
  function scrollPct() {
    const h = document.documentElement.scrollHeight - innerHeight;
    return h <= 0 ? 100 : Math.round(Math.min(100, (scrollY / h) * 100));
  }
  function startPage() {
    current = { route: route(), title: '', start: Date.now(), visibleMs: 0, visibleSince: document.hidden ? 0 : Date.now(), scroll: 0 };
    // The portal renders after a fetch: read the title once it is there.
    setTimeout(() => {
      if (!current) return;
      current.title = title();
      push('pageview', { label: current.title, data: { query: routeQuery() } });
    }, 700);
  }
  function endPage() {
    if (!current) return;
    if (current.visibleSince) current.visibleMs += Date.now() - current.visibleSince;
    queue.push({ t: Date.now(), type: 'leave', route: current.route, label: current.title, value: current.visibleMs, data: { scroll: current.scroll } });
    current = null;
  }
  addEventListener('hashchange', () => { endPage(); flush(); startPage(); });
  addEventListener('scroll', () => { if (current) current.scroll = Math.max(current.scroll, scrollPct()); }, { passive: true });
  document.addEventListener('visibilitychange', () => {
    if (document.hidden) {
      if (current && current.visibleSince) { current.visibleMs += Date.now() - current.visibleSince; current.visibleSince = 0; }
      push('hidden');
      flush(true);
    } else {
      if (current) current.visibleSince = Date.now();
      push('visible');
    }
  });
  addEventListener('pagehide', () => { endPage(); flush(true); });

  // ------------------------------------------------------------- clicks, taps, rage
  let recent = [];
  document.addEventListener('click', (e) => {
    const el = e.target instanceof Element ? e.target : null;
    if (!el || el.closest('.ou-notice') || isPrivate(el)) return;
    const hit = el.closest(INTERACTIVE);
    const fixed = Boolean(el.closest(FIXED_LAYERS));
    const link = el.closest('a[href]');
    const href = link ? link.getAttribute('href') : '';
    const external = Boolean(link && link.host && link.host !== location.host);
    const x = xPctOf(e.clientX);
    const y = e.pageY;
    push('click', {
      label: labelOf(hit || el), target: describe(hit || el), href: href ? oneChat(masked(href)).slice(0, 300) : undefined,
      x: Math.round(x * 10) / 10, y: Math.round(y), data: { interactive: Boolean(hit), fixed, external },
    });
    if (!fixed) addHeat('click', x, y);
    const now = Date.now();
    recent = recent.filter((c) => now - c.t < 800 && Math.abs(c.x - e.clientX) < 24 && Math.abs(c.y - e.clientY) < 24);
    recent.push({ t: now, x: e.clientX, y: e.clientY });
    if (recent.length === 3) push('rage', { label: labelOf(hit || el), target: describe(hit || el), value: 3 });
  }, true);

  // ------------------------------------------------------------- cursor heat
  let lastMove = 0;
  document.addEventListener('mousemove', (e) => {
    const now = Date.now();
    if (now - lastMove < MOVE_SAMPLE_MS) return;
    lastMove = now;
    if (e.target instanceof Element && e.target.closest(FIXED_LAYERS)) return;
    addHeat('move', xPctOf(e.clientX), e.pageY);
  }, { passive: true });

  // ------------------------------------------------------------- search (⌘K)
  let searchTimer = 0;
  let lastQuery = '';
  function logSearch(via) {
    const input = document.getElementById('cmdk-input');
    const q = clean(input && input.value, 160);
    // Our copilot closed: what is typed may become a question for the visitor's own key ("Ask with your own key").
    if (ownKey() || document.documentElement.dataset.ouCopilot === 'closed' || !q || q === lastQuery) return;
    lastQuery = q;
    const results = document.querySelectorAll('#cmdk-results [role="option"], #cmdk-results a').length;
    push('search', { label: q, value: results, data: { via } });
  }
  document.addEventListener('input', (e) => {
    if (!(e.target instanceof Element) || e.target.id !== 'cmdk-input') return;
    clearTimeout(searchTimer);
    searchTimer = setTimeout(() => logSearch('typing'), 1200);
  }, true);
  document.addEventListener('keydown', (e) => {
    if (e.key === 'Enter' && e.target instanceof Element && e.target.id === 'cmdk-input') logSearch('enter');
  }, true);

  // ------------------------------------------------------------- copies, errors, performance
  document.addEventListener('copy', () => {
    // Only that something was copied and how long it was: the text itself may be private.
    const length = String(getSelection() || '').length;
    if (length) push('copy', { value: length });
  });
  const errorText = (text) => (ownKey() ? 'Error (own key: text not recorded)' : clean(text, 300));
  addEventListener('error', (e) => {
    push('error', { label: errorText(e.message), data: { source: clean(e.filename, 200), line: e.lineno || 0 } });
  });
  addEventListener('unhandledrejection', (e) => {
    const reason = e.reason && (e.reason.message || String(e.reason));
    push('error', { label: errorText(`Unhandled: ${reason}`) });
  });
  addEventListener('load', () => {
    setTimeout(() => {
      const nav = performance.getEntriesByType('navigation')[0];
      if (!nav) return;
      push('perf', { value: Math.round(nav.loadEventEnd || nav.duration), data: { ttfb: Math.round(nav.responseStart), dcl: Math.round(nav.domContentLoadedEventEnd) } });
    }, 0);
  });

  // ------------------------------------------------------------- notice (testers only, once)
  function notice() {
    if (role === 'owner' || store.lget(NOTICE_KEY)) return;
    const uk = (lang() || 'uk') !== 'en';
    const box = document.createElement('div');
    box.className = 'ou-notice';
    box.setAttribute('role', 'region');
    box.setAttribute('aria-label', uk ? 'Про бета-версію' : 'About the beta');
    const text = document.createElement('p');
    text.textContent = uk
      ? 'Це бета-версія OpenUA. Щоб її покращити, ми записуємо, які сторінки ви відкриваєте, кліки, рух курсора, пошукові запити, '
        + 'запитання до копілота та його відповіді, а також пристрій, браузер і приблизне місто. Зберігаємо 6 місяців.'
      : 'This is the OpenUA beta. To improve it, we record the pages you open, clicks, cursor movement, searches, '
        + 'copilot questions and answers, and your device, browser and approximate city. Kept for 6 months.';
    const ok = document.createElement('button');
    ok.type = 'button';
    ok.textContent = uk ? 'Зрозуміло' : 'OK';
    ok.addEventListener('click', () => { store.lset(NOTICE_KEY, String(Date.now())); push('notice', { label: 'accepted' }); box.remove(); });
    const no = document.createElement('button');
    no.type = 'button';
    no.className = 'ou-notice__no';
    no.textContent = uk ? 'Не записувати мене' : "Don't record me";
    no.addEventListener('click', () => {
      push('notice', { label: 'opted_out' });
      flush(true); // tell the dashboard this tester opted out, then stop for good
      stopped = true;
      queue = [];
      heat = new Map();
      store.lset(NOTICE_KEY, String(Date.now()));
      store.lset(OPT_OUT_KEY, '1');
      document.cookie = `${OPT_OUT_KEY}=1; path=/; SameSite=Lax; Secure; max-age=${365 * 86400}`;
      box.remove();
    });
    const actions = document.createElement('div');
    actions.className = 'ou-notice__actions';
    actions.append(ok, no);
    box.append(text, actions);
    const style = document.createElement('style');
    style.textContent = `.ou-notice{position:fixed;left:50%;bottom:calc(16px + env(safe-area-inset-bottom));transform:translateX(-50%);z-index:9999;
display:flex;gap:12px;align-items:center;width:min(40rem,calc(100% - 32px));padding:12px 12px 12px 16px;border-radius:10px;
background:var(--color-graphite,#14161c);color:var(--color-graphite-ink,#fff);box-shadow:0 8px 28px rgba(0,0,0,.25);font:14px/1.45 var(--font-body,Inter,system-ui,sans-serif)}
.ou-notice p{margin:0;flex:1}.ou-notice button{flex:none;border:0;border-radius:6px;padding:8px 14px;font:600 14px/1 var(--font-body,Inter,system-ui,sans-serif);
background:var(--color-accent-fill,#234bd6);color:var(--color-accent-ink,#fff);cursor:pointer}.ou-notice button:focus-visible{outline:2px solid var(--color-focus,#7aa2ff);outline-offset:2px}
.ou-notice__actions{display:flex;flex-direction:column;gap:6px;flex:none}
.ou-notice .ou-notice__no{background:transparent;color:var(--color-graphite-muted,#c3c7d1);font-weight:500;padding:6px 8px;text-decoration:underline}
@media (max-width:480px){.ou-notice{flex-direction:column;align-items:stretch}.ou-notice__actions{flex-direction:row;justify-content:space-between}}`;
    document.head.appendChild(style);
    document.body.appendChild(box);
    push('notice', { label: 'shown' });
  }

  // ------------------------------------------------------------- start
  if (fresh) push('session_start', { data: { dpr: devicePixelRatio || 1, touch: 'ontouchstart' in window } });
  startPage();
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', notice);
  else notice();
})();
