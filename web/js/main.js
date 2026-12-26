// Router and page chrome: header with topic tabs, the copilot dock, language switch, footer.
// Open pages refresh themselves in place when their data changes (live.js + morph.js).
import { about } from './about.js';
import { get } from './api.js';
import { askWindow } from './askwin.js';
import { send, setDraft, setEnabled, setGuestDaily, showKeyForm, startChats, suggestions } from './copilot.js';
import { developers } from './developers.js';
import { closeDock, isDockOpen, openDock, redrawDock } from './dock.js';
import { initExport } from './export.js';
import { esc, formatDateTime } from './format.js';
import { freshness, reportedAt, setDemo } from './fresh.js';
import { lang, pick, setLang, t } from './i18n.js';
import { icon } from './icons.js';
import { round, startLive, tickClocks, unwatch, watch } from './live.js';
import { morph } from './morph.js';
import { notFound } from './notfound.js';
import { allData, home, hub, loadHubs, source, viewPage } from './pages.js';
import { hasOwnKey, onKeyChange } from './ownkey.js';
import { hasPulse, setPulse, startPulse } from './pulse.js';
import { initSearch } from './search.js';
import { loadChecks } from './sources.js';
import { initTables } from './tables.js';
import { homeTitle, pageTitle } from './title.js';
import { $, $$, copilotClosed, emptyState, skeleton } from './ui.js';

const view = $('#view');
const dock = $('#dock');
const askLink = $('#ask-link');
let win = null; // the copilot's full window, while an #/ask address is open

// ------------------------------------------------------------------ copilot entry points
let fromDock = false; // the next page was opened by a link inside a chat (a source, a page), not by the panel's buttons
dock.addEventListener('click', (e) => { fromDock = Boolean(e.target.closest('.dock__body a[href^="#/"]:not([href^="#/ask"])')); });

/** Ask from anywhere: the Ask page if it is open, otherwise the dock. Search, where the copilot is closed. */
function ask(question) {
  if (copilotClosed()) { search.open(question); return; }
  if (location.hash.startsWith('#/ask')) { send(question); return; }
  openDock();
  send(question);
}

/** The chat where it is, or the dock, with a question typed in but not sent: a key and a model come first. */
function askWithOwnKey(question = '') {
  setDraft(question);
  if (!hasOwnKey()) showKeyForm();
  if (!location.hash.startsWith('#/ask')) openDock();
}

const ctx = { ask, sendNow: (q) => send(q), suggestions, lang, switchLang: () => switchLang() };

document.addEventListener('click', (e) => {
  if (e.target.closest('#view [data-open-search]')) { search.open(); return; } // a page's own search button
  const chip = e.target.closest('[data-ask]');
  if (chip) { e.preventDefault(); ask(chip.dataset.ask); return; }
  const own = e.target.closest('[data-own-key]'); // the question it carries, or the one typed in the home box
  if (own) { askWithOwnKey(own.dataset.ownKey || $('#home-ask')?.value.trim()); return; }
  const more = e.target.closest('[data-more]');
  if (more) {
    const box = more.closest('.block');
    if (!box) return;
    more.dataset.label = more.dataset.label || more.textContent;
    const open = box.classList.toggle('is-expanded');
    more.textContent = open ? t('show_less') : more.dataset.label;
  }
});
const PHONE = window.matchMedia('(max-width: 768px)');
// "Ask" in the header opens the chat beside the page; as a link (new tab, the Ask page) it goes to #/ask.
askLink.addEventListener('click', (e) => {
  if (e.metaKey || e.ctrlKey || e.shiftKey || location.hash.startsWith('#/ask')) return;
  e.preventDefault();
  if (isDockOpen()) closeDock(); else openDock();
});

// ------------------------------------------------------------------ chrome
function applyStaticText() {
  $$('[data-t]').forEach((el) => { el.textContent = t(el.dataset.t); });
  $$('[data-t-aria]').forEach((el) => el.setAttribute('aria-label', t(el.dataset.tAria)));
  $$('.lang').forEach((b) => { // names the other language, in that language
    const other = lang() === 'uk' ? 'en' : 'uk';
    b.lang = other;
    b.innerHTML = `<span class="lang__long">${t('switch_lang')}</span><span class="lang__short" aria-hidden="true">${other === 'en' ? 'EN' : 'УКР'}</span>`;
    b.setAttribute('aria-label', t('switch_lang_aria'));
  });
  $('#cmdk-input').placeholder = t('search');
  document.title = pageTitle(parse().parts[0] === 'ask' ? 'ask' : '') || homeTitle(hasPulse()); // other pages: route()
}

async function drawTabs(activeHub) {
  const strip = $('#tabs');
  try {
    const hubs = await loadHubs();
    strip.innerHTML = hubs.map((h) => `<a class="tabs__tab${h.id === activeHub ? ' is-active' : ''}" href="#/t/${encodeURIComponent(h.id)}" ${h.id === activeHub ? 'aria-current="page"' : ''}>${icon(h.icon, 'tabs__icon')}<span>${esc(pick(h.title))}</span></a>`).join('');
    strip.querySelector('.is-active')?.scrollIntoView({ block: 'nearest', inline: 'center' });
  } catch (_) {
    strip.innerHTML = '';
  }
}

async function drawFooter() {
  try {
    const stats = await get('/api/stats');
    const c = stats.copilot || {};
    setDemo(stats.demo);
    setPulse(stats);
    const served = Boolean(c.enabled && c.key_present && c.allowed !== false);
    setEnabled(served, c.allowed === false ? 'owner' : 'off');
    if (served) delete document.documentElement.dataset.ouCopilot; else document.documentElement.dataset.ouCopilot = 'closed';
    setGuestDaily(c.guest_daily);
    // Nothing to say while the engine reports; a silent engine or an old copy gets its real date.
    const line = freshness({ dataAt: stats.updated, reportedAt: reportedAt(stats) });
    $('#foot-date').textContent = line.kind === 'asof' ? `${t('data_as_of')} ${formatDateTime(line.at)}` : '';
  } catch (_) {
    $('#foot-date').textContent = '';
  }
}

// ------------------------------------------------------------------ router
function parse() {
  const raw = location.hash.replace(/^#/, '') || '/';
  const [path, query = ''] = raw.split('?');
  const parts = path.split('/').filter(Boolean).map((part) => {
    try { return decodeURIComponent(part); } catch (_) { return part; } // a cut link ("%D0%"): "nothing found", not a blank page
  });
  return { parts, params: new URLSearchParams(query) };
}

async function hubOf(parts) {
  if (parts[0] === 't') return parts[1];
  if (parts[0] === 'v') {
    try {
      const { hub } = await get(`/api/views/${encodeURIComponent(parts[1])}`);
      return hub && typeof hub === 'object' ? hub.id : hub;
    } catch (_) { return null; }
  }
  return null;
}

let routeSeq = 0;

/** The JSON each page is drawn from: when one changes, the open page redraws in place. */
function pageData(page, parts) {
  const id = encodeURIComponent(parts[1] || '');
  if (!page) return ['/api/hubs', '/api/stats'];
  if (page === 't' && parts[1]) return [`/api/hubs/${id}`, '/api/hubs'];
  if (page === 'v' && parts[1]) return [`/api/views/${id}`];
  if (page === 's' && parts[1]) return [`/api/sources/${id}`, `/api/sources/${id}/preview`];
  return []; // All data keeps its filters, Ask and Developers have nothing live
}

/** Draw the current page again off-screen from the fresh data, then patch only what changed. */
async function refreshPage(seq) {
  const { parts, params } = parse();
  const page = parts[0] || '';
  const fresh = document.createElement('div');
  fresh.className = 'page';
  await render(page, parts, params, fresh); // throws: live.js keeps the page and retries next round
  const current = view.firstElementChild;
  if (seq !== routeSeq || !current) return;
  morph(current, fresh);
  // An opened "show all" list stays open; its button keeps saying "show less".
  $$('.block.is-expanded [data-more]', current).forEach((button) => {
    button.dataset.label = button.textContent;
    button.textContent = t('show_less');
  });
  tickClocks(current);
}

async function render(page, parts, params, target) {
  if (!page) return home(target, ctx);
  if (page === 't' && parts[1]) return hub(target, parts[1]);
  if (page === 'v' && parts[1]) return viewPage(target, parts[1]);
  if (page === 's' && parts[1]) return source(target, parts[1], ctx);
  if (page === 'data') return allData(target, params);
  if (page === 'developers') return developers(target, params);
  if (page === 'about') return about(target, params, parts);
  return notFound(target);
}

async function route() {
  const seq = ++routeSeq; // a newer click always wins over a slower earlier page
  const { parts, params } = parse();
  const page = parts[0] || '';
  if (page === 'ask') document.title = pageTitle('ask'); // at once: the copilot's window may never draw a page heading
  $$('[data-nav]').forEach((a) => a.classList.toggle('is-active', a.dataset.nav === page));
  // The chat stays beside a page it opened itself; a click anywhere else means the reader wants the whole page.
  const moving = page === 'ask';
  if (isDockOpen() && (moving || PHONE.matches || !fromDock)) closeDock({ moving });
  fromDock = false;
  if (page === 'ask') { showWindow(parts, params); return; }
  if (win) { win.unmount(); win = null; } // leaving the full window closes its chat
  hubOf(parts).then((hubId) => { if (seq === routeSeq) drawTabs(hubId); });
  window.scrollTo({ top: 0, behavior: 'auto' });
  view.classList.remove('is-in');
  view.innerHTML = `<div class="page">${skeleton(5)}</div>`; // instant feedback on every click
  const target = document.createElement('div');
  target.className = 'page';
  try {
    await render(page, parts, params, target);
  } catch (error) {
    if (error.status === 404) await notFound(target);
    else target.innerHTML = emptyState(t('unavailable'), 'warn');
  }
  if (seq !== routeSeq) return;
  view.replaceChildren(target);
  document.title = pageTitle(page, $('h1', target)?.textContent) || homeTitle(hasPulse());
  requestAnimationFrame(() => view.classList.add('is-in'));
  view.focus({ preventScroll: true });
  const paths = pageData(page, parts);
  if (paths.length) watch('page', paths, () => refreshPage(seq));
  else unwatch('page');
}

/** The copilot's full window: drawn once, then each #/ask address only changes what is in it. */
function showWindow(parts, params) {
  unwatch('page');
  if (!win) {
    const target = document.createElement('div');
    target.className = 'page page--ask';
    view.replaceChildren(target);
    view.classList.add('is-in');
    win = askWindow(target, ctx);
  }
  win.go(parts, params);
}

function switchLang() {
  setLang(lang() === 'uk' ? 'en' : 'uk');
  applyStaticText();
  drawFooter();
  redrawDock();
  if (win) win.redraw(); else route();
}

$$('.lang').forEach((b) => b.addEventListener('click', switchLang));
initExport();
initTables();
// A card title cut to three lines opens in full on press (hover shows it as a tooltip).
document.addEventListener('click', (e) => {
  const title = e.target.closest('.card__title');
  if (title && !e.target.closest('a')) title.classList.toggle('is-open');
});
const search = initSearch({ onAsk: ask, onOwnKey: askWithOwnKey });
$$('[data-open-search]').forEach((b) => b.addEventListener('click', () => search.open()));
window.addEventListener('hashchange', route);
// With a key saved or removed, the page's boxes change between "Ask" and "Find". The Ask page is the chat itself.
onKeyChange(() => { if (!location.hash.startsWith('#/ask')) refreshPage(routeSeq).catch(() => {}); });

setLang(lang());
applyStaticText();
watch('footer', ['/api/stats'], drawFooter);
watch('checks', ['/api/checks'], loadChecks);
startLive();
// The one conversation a tab had before chats were saved becomes a saved chat; or the chat open before a reload
// opens again beside the page. An address naming a chat, or the list, decides by itself.
const chatsWhere = () => (!location.hash.startsWith('#/ask') ? 'page' : /^#\/ask\/?$/.test(location.hash) ? 'ask' : 'chat');
startChats({ where: chatsWhere() }).catch(() => {});
// The checks list first too: whether the numbers are late is judged by the typical source (fresh.typicalCheck).
Promise.all([drawFooter(), loadChecks()]).then(() => { applyStaticText(); startPulse(round); return route(); });
