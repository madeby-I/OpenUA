// The copilot's full window (#/ask): the whole browser window, without the topic menu. A bar on the left (folds
// away; slides in on a phone) with New chat, Chats and the recent chats by date; one calm column in the middle.
// Addresses: #/ask a new chat, #/ask/<id> a saved one, #/ask/chats all of them. An address holds a random id only.
import { groupOf, isId } from './chats.js';
import { GROUPS, mountChatList } from './chatlist.js';
import { w } from './chatwords.js';
import { chatStore, currentChat, deleteChat, isTemporary, mountChat, newChat, onChatChange, openChat, send, setDraft, takeCarried, unmountChat } from './copilot.js';
import { choose } from './dialog.js';
import { esc } from './format.js';
import { t } from './i18n.js';
import { icon } from './icons.js';
import { hasOwnKey } from './ownkey.js';
import { $, $$, copilotClosed } from './ui.js';

const FOLD_KEY = 'openua.askbar'; // 'folded' when the reader folded the bar away (a layout choice, nothing else)
const PHONE = '(max-width: 768px)';
const REDRAW_MS = 120;
const MARK = '<svg class="cwbar__mark" viewBox="0 0 24 24" aria-hidden="true"><rect x="3" y="14" width="5" height="7"/><rect x="9.5" y="8.5" width="5" height="12.5"/><rect x="16" y="3" width="5" height="18"/></svg>';

const folded = () => { try { return localStorage.getItem(FOLD_KEY) === 'folded'; } catch (_) { return false; } };
const keepFold = (on) => { try { if (on) localStorage.setItem(FOLD_KEY, 'folded'); else localStorage.removeItem(FOLD_KEY); } catch (_) { /* storage blocked: for this page only */ } };
const isPhone = () => window.matchMedia(PHONE).matches;

/**
 * A question brought by a link (#/ask?q=…) is asked by the site's own copilot, as before. It never spends the
 * reader's own key, and is only typed in where the copilot is closed: they send it themselves.
 */
export function fromLink(question, { ask = send, type = setDraft } = {}) {
  if (!question) return;
  if (copilotClosed() || hasOwnKey()) type(question); else ask(question);
}

function barHtml() {
  const link = (href, name, label, data = '') => `<a class="cwbar__link" href="${href}" ${data}>${icon(name)}<span class="cwbar__label">${esc(label)}</span></a>`;
  return `<nav class="cwbar" id="cwbar" aria-label="${esc(t('copilot'))}">
    <div class="cwbar__head"><a class="brand cwbar__brand" href="#/" aria-label="OpenUA">${MARK}<span class="cwbar__word">Open<span>UA</span></span></a>
      <button class="iconbtn cwbar__fold" type="button" data-fold aria-controls="cwbar" aria-expanded="true">${icon('bar')}</button></div>
    <div class="cwbar__nav">${link('#/ask', 'plus', t('new_chat'), 'data-new')}${link('#/ask/chats', 'chats', w('chats'), 'data-chats')}</div>
    <div class="cwbar__list" data-recent data-private></div>
    <div class="cwbar__foot"><button class="lang cwbar__lang" type="button" data-lang>${esc(t('switch_lang'))}</button></div>
  </nav>`;
}

function recentHtml(list, active) {
  if (!list.length) return `<p class="cwbar__none">${esc(w('none'))}</p>`;
  return GROUPS.map((group) => {
    const some = list.filter((c) => groupOf(c.at) === group);
    if (!some.length) return '';
    return `<h2 class="cwbar__group">${esc(w(group))}</h2><ul>${some.map((c) => `<li><a class="cwbar__chat${c.id === active ? ' is-active' : ''}" href="#/ask/${esc(c.id)}"${c.id === active ? ' aria-current="page"' : ''}>${esc(c.title)}</a></li>`).join('')}</ul>`;
  }).join('');
}

/** The window, drawn into `target`. `ctx.switchLang()` changes the language. Returns {go, redraw, unmount}. */
export function askWindow(target, ctx) {
  let view = ''; // 'chat' | 'chats' | 'missing'
  let list = null;
  let redrawing = 0;
  const root = document.documentElement;

  target.innerHTML = `<div class="cw" data-askwin>
    <h1 class="sr-only">${esc(t('copilot'))}</h1>
    ${barHtml()}
    <div class="cwmain">
      <header class="cwtop">
        <button class="iconbtn cwtop__menu" type="button" data-menu aria-controls="cwbar" aria-expanded="false" aria-label="${esc(w('unfold'))}">${icon('menu')}</button>
        <div class="cwtop__title" data-title data-private></div>
        <div class="cwtop__end" data-end></div>
      </header>
      <div class="cwbody" data-body></div>
    </div>
    <div class="cwscrim" data-scrim hidden></div>
  </div>`;
  const win = $('[data-askwin]', target);
  const body = $('[data-body]', win);
  const main = $('.cwmain', win);

  // ---- the bar: folded away on a computer, sliding in on a phone
  function drawFold() {
    const fold = $('[data-fold]', win);
    const on = folded() && !isPhone();
    win.classList.toggle('is-folded', on);
    fold.setAttribute('aria-expanded', String(!on));
    fold.setAttribute('aria-label', w(on ? 'unfold' : 'fold'));
    fold.title = w(on ? 'unfold' : 'fold');
    $$('.cwbar__link', win).forEach((a) => { if (on) a.title = a.textContent; else a.removeAttribute('title'); });
  }
  function slide(open) {
    win.classList.toggle('is-open', open);
    $('[data-scrim]', win).hidden = !open;
    $('[data-menu]', win).setAttribute('aria-expanded', String(open));
    main.inert = open;
    if (open) $('.cwbar__link', win).focus();
    else if (isPhone()) $('[data-menu]', win).focus({ preventScroll: true });
  }
  $('[data-fold]', win).addEventListener('click', () => {
    if (isPhone()) { slide(false); return; }
    keepFold(!folded());
    drawFold();
  });
  $('[data-menu]', win).addEventListener('click', () => slide(true));
  $('[data-scrim]', win).addEventListener('click', () => slide(false));
  win.addEventListener('keydown', (e) => { if (e.key === 'Escape' && win.classList.contains('is-open')) { e.stopPropagation(); slide(false); } });
  $('[data-lang]', win).addEventListener('click', () => ctx.switchLang());
  win.addEventListener('click', (e) => {
    const link = e.target.closest('.cwbar a, .cwtop__new');
    if (link && win.classList.contains('is-open')) slide(false);
    const fresh = e.target.closest('[data-new]');
    if (!fresh || e.metaKey || e.ctrlKey || e.shiftKey) return;
    e.preventDefault(); // "New chat" is always a new, saved chat: also from a temporary one, also when the address is #/ask already
    showChat();
    newChat(); // its address follows (followAddress): a new entry, so Back returns to the chat before
    mainInput()?.focus({ preventScroll: true }); // the new chat was drawn in place of the box that had the focus
  });
  const phone = window.matchMedia(PHONE);
  const onPhone = () => { slide(false); drawFold(); };
  phone.addEventListener?.('change', onPhone);

  async function drawRecent() {
    let chats = [];
    try { chats = await chatStore().list(); } catch (_) { chats = []; }
    const box = $('[data-recent]', win);
    if (box) box.innerHTML = recentHtml(chats, view === 'chat' ? currentChat()?.id : '');
    $('[data-chats]', win).classList.toggle('is-active', view === 'chats');
    if (view === 'chats') $('[data-chats]', win).setAttribute('aria-current', 'page'); else $('[data-chats]', win).removeAttribute('aria-current');
  }
  const laterRecent = () => { clearTimeout(redrawing); redrawing = setTimeout(drawRecent, REDRAW_MS); };

  // ---- the top: the chat's name (rename, delete), or "Temporary chat"; the switch for a temporary chat
  function drawTop() {
    const title = $('[data-title]', win);
    const end = $('[data-end]', win);
    const chat = view === 'chat' ? currentChat() : null;
    const fresh = view === 'chat' && !chat;
    // Drawn again, a button that had the focus keeps it (a rename saved here is heard of a moment later, too).
    const had = ['name', 'temp', 'new'].find((name) => document.activeElement?.matches?.(`.cwtop [data-${name}]`));
    if (chat && $('.cwtop__input', title)) { /* a name being typed stays as it is */ } else if (chat?.temporary) title.innerHTML = `<span class="cwtop__temp-name">${icon('temp')}<span>${esc(w('temp'))}</span></span>`;
    else if (chat) title.innerHTML = `<button class="cwtop__name" type="button" data-name aria-haspopup="menu" aria-expanded="false"><span>${esc(chat.title)}</span>${icon('open')}</button>`;
    else title.innerHTML = '';
    const temp = fresh ? `<button class="btn btn--quiet btn--small cwtop__temp" type="button" data-temp aria-pressed="${isTemporary()}" title="${esc(w('temp'))}">${icon('temp')}<span class="cwtop__temp-label">${esc(w('temp'))}</span></button>` : '';
    end.innerHTML = `${temp}<a class="iconbtn cwtop__new" href="#/ask" data-new aria-label="${esc(t('new_chat'))}" title="${esc(t('new_chat'))}">${icon('plus')}</a>`;
    $('[data-temp]', end)?.addEventListener('click', () => { newChat({ temporary: !isTemporary() }); $('[data-temp]', win)?.focus(); });
    $('[data-name]', title)?.addEventListener('click', (e) => nameMenu(e.currentTarget));
    if (had) $(`.cwtop [data-${had}]`, win)?.focus({ preventScroll: true });
  }

  function closeNameMenu(focusBack = true) {
    const menu = $('.cwtop .menu', win);
    if (!menu) return;
    menu.remove();
    const button = $('[data-name]', win);
    button?.setAttribute('aria-expanded', 'false');
    if (focusBack) button?.focus();
  }
  function nameMenu(button) {
    if ($('.cwtop .menu', win)) { closeNameMenu(); return; }
    button.insertAdjacentHTML('afterend', `<div class="menu menu--top" role="menu" aria-label="${esc(w('chat_menu'))}">
      <button class="menu__item" type="button" role="menuitem" data-rename>${icon('edit')}${esc(w('rename'))}</button>
      <button class="menu__item menu__item--danger" type="button" role="menuitem" data-delete>${icon('trash')}${esc(w('remove'))}</button></div>`);
    button.setAttribute('aria-expanded', 'true');
    const menu = $('.cwtop .menu', win);
    const items = $$('[role="menuitem"]', menu);
    items[0].focus();
    menu.addEventListener('keydown', (e) => {
      const at = items.indexOf(document.activeElement);
      if (e.key === 'Escape') { e.stopPropagation(); closeNameMenu(); } else if (e.key === 'ArrowDown' || e.key === 'ArrowUp') {
        e.preventDefault();
        items[(at + (e.key === 'ArrowDown' ? 1 : items.length - 1)) % items.length].focus();
      } else if (e.key === 'Tab') closeNameMenu(false);
    });
    $('[data-rename]', menu).addEventListener('click', () => { closeNameMenu(false); renameOpen(); });
    $('[data-delete]', menu).addEventListener('click', async () => {
      closeNameMenu(false);
      const chat = currentChat();
      if (!chat || await choose({ title: w('delete_one'), text: w('delete_one_text'), yes: w('remove'), no: w('cancel'), danger: true, back: () => $('[data-name]', win) }) !== 'yes') return;
      if (await deleteChat(chat.id)) mainInput()?.focus(); // the chat hears of it and starts afresh; the address follows
    });
  }
  const outside = (e) => { if (!e.target.closest?.('.cwtop .menu, [data-name]')) closeNameMenu(false); };
  document.addEventListener('click', outside);

  function renameOpen() {
    const chat = currentChat();
    const title = $('[data-title]', win);
    if (!chat) return;
    title.innerHTML = `<input class="cwtop__input" type="text" maxlength="120" aria-label="${esc(w('name'))}" value="${esc(chat.title)}">`;
    const input = $('input', title);
    let done = false;
    const finish = async (save) => {
      if (done) return;
      done = true;
      if (save && input.value.trim() !== chat.title) await chatStore().rename(chat.id, input.value);
      title.innerHTML = ''; // the field goes; the name comes back as a button (and again once the rename is heard)
      drawTop();
      $('[data-name]', win)?.focus();
    };
    input.addEventListener('keydown', (e) => {
      if (e.key === 'Enter') { e.preventDefault(); finish(true); }
      if (e.key === 'Escape') { e.preventDefault(); e.stopPropagation(); finish(false); }
    });
    input.addEventListener('blur', () => finish(true));
    input.focus();
    input.select();
  }

  const mainInput = () => $('[data-form] textarea', body);

  // ---- the middle
  /** `moving`: the chat goes on elsewhere in the window (or in another language). Leaving the window closes it. */
  function leaveBody(moving = true) {
    list?.unmount();
    list = null;
    unmountChat(body, { moving });
  }
  function showChat() {
    if (view !== 'chat') leaveBody();
    view = 'chat';
    mountChat(body, { layout: 'window' })?.focus({ preventScroll: true });
    drawTop();
    drawRecent();
  }
  function showChats() {
    leaveBody();
    view = 'chats';
    list = mountChatList(body, { full: true, onNew: () => { newChat(); location.hash = '#/ask'; } });
    list.focus();
    drawTop();
    drawRecent();
  }
  function showMissing() {
    leaveBody();
    view = 'missing';
    body.innerHTML = `<div class="cwempty"><div class="cwcol cwmissing"><p>${esc(w('missing'))}</p><a class="btn btn--primary" href="#/ask" data-new>${icon('plus')}${esc(t('new_chat'))}</a></div></div>`;
    drawTop();
    drawRecent();
  }

  /**
   * The address the open chat has: its id once it is saved, #/ask while it is new or temporary. A new chat is a new
   * entry in the history (Back returns to the one before); a chat just saved or deleted takes the place of its entry.
   */
  function followAddress(chat, why) {
    if (view !== 'chat') return;
    const wanted = chat && !chat.temporary ? `#/ask/${chat.id}` : '#/ask';
    if (location.hash === wanted) return;
    if (why === 'new' || why === 'opened') history.pushState(null, '', wanted);
    else history.replaceState(history.state, '', wanted);
  }
  const unwatch = onChatChange((chat, why) => {
    if (why === 'carried' && view === 'chat') takeCarried(chat.id); // shown here already: the next #/ask is a new chat
    followAddress(chat, why);
    if (view === 'chat') { drawTop(); drawRecent(); }
  });
  const unhear = chatStore().onChange(laterRecent);

  root.classList.add('is-askwin');
  drawFold();

  let going = 0;
  return {
    /** Show what the address asks for. */
    async go(parts, params = new URLSearchParams()) {
      const mine = ++going;
      const sub = parts[1] || '';
      if (sub === 'chats') { showChats(); return; }
      if (!sub) {
        const question = params.get('q') || '';
        const open = currentChat();
        if (question) { history.replaceState(history.state, '', '#/ask'); newChat(); showChat(); fromLink(question); return; }
        // The one conversation a tab had before saved chats opens here, once; otherwise #/ask is a new chat.
        if (open && !open.temporary && takeCarried(open.id)) history.replaceState(history.state, '', `#/ask/${open.id}`);
        else if (open && !open.temporary) newChat();
        showChat();
        return;
      }
      if (!isId(sub)) { showMissing(); return; }
      const found = currentChat()?.id === sub || await openChat(sub);
      if (mine !== going) return;
      if (found) showChat(); else showMissing();
    },
    /** Draw everything again (another language). */
    redraw() {
      const parts = ['ask', ...location.hash.replace(/^#\/ask\/?/, '').split('?')[0].split('/').filter(Boolean)];
      this.unmount({ moving: true });
      target.innerHTML = '';
      Object.assign(this, askWindow(target, ctx));
      this.go(parts);
    },
    /** The window closes. An answer paid with the visitor's own key stops there, unless the chat goes on elsewhere. */
    unmount({ moving = false } = {}) {
      leaveBody(moving);
      clearTimeout(redrawing);
      unwatch();
      unhear();
      document.removeEventListener('click', outside);
      phone.removeEventListener?.('change', onPhone);
      root.classList.remove('is-askwin');
    },
  };
}
