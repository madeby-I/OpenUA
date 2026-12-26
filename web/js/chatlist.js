// All saved chats: search by title and text, open, rename, delete, delete all. In the full window (#/ask/chats)
// and in the side panel. Everything in it may name what somebody asked: the testers' script skips it ([data-private]).
import { groupOf, isId } from './chats.js';
import { w } from './chatwords.js';
import { chatStore } from './copilot.js';
import { choose } from './dialog.js';
import { esc } from './format.js';
import { locale, t } from './i18n.js';
import { icon } from './icons.js';
import { $, $$ } from './ui.js';

const SEARCH_MS = 250; // searching hundreds of long chats takes a moment: wait until the typing pauses
const REDRAW_MS = 120;
export const GROUPS = ['today', 'yesterday', 'week', 'older'];

/** When a chat was last used, as a list shows it: a time today, "Yesterday", then a date. */
export function whenOf(at, now = Date.now()) {
  const group = groupOf(at, now);
  if (group === 'today') return new Intl.DateTimeFormat(locale(), { hour: '2-digit', minute: '2-digit', hourCycle: 'h23' }).format(at);
  if (group === 'yesterday') return w('yesterday');
  const sameYear = new Date(at).getFullYear() === new Date(now).getFullYear();
  return new Intl.DateTimeFormat(locale(), { day: 'numeric', month: 'short', ...(sameYear ? {} : { year: 'numeric' }) }).format(at);
}

/** A found word in its place: {before, match, after} as HTML. */
const marked = (part) => `${esc(part.before)}<mark>${esc(part.match)}</mark>${esc(part.after)}`;

function rowHtml(chat, { full }) {
  const title = chat.inTitle ? marked(chat.inTitle) : esc(chat.title);
  const text = chat.hit ? marked(chat.hit) : esc(chat.answer || '');
  const more = full ? `<button class="iconbtn iconbtn--sm chatrow__more" type="button" data-more aria-haspopup="menu" aria-expanded="false" aria-label="${esc(`${w('more')}: ${chat.title}`)}">${icon('more')}</button>` : '';
  return `<li class="chatrow" data-row="${esc(chat.id)}">
    <a class="chatrow__main" href="#/ask/${esc(chat.id)}"><span class="chatrow__title">${title}</span>${full && text ? `<span class="chatrow__text">${text}</span>` : ''}</a>
    <span class="chatrow__when">${esc(whenOf(chat.at))}</span>${more}
  </li>`;
}

/** The chats by date (Today, Yesterday, Last 7 days, Older), or as found, newest first. */
export function listHtml(list, { full = true, found = false } = {}) {
  if (found) return `<ul class="chats__rows">${list.map((c) => rowHtml(c, { full })).join('')}</ul>`;
  return GROUPS.map((group) => {
    const some = list.filter((c) => groupOf(c.at) === group);
    return some.length ? `<h3 class="chats__group">${esc(w(group))}</h3><ul class="chats__rows">${some.map((c) => rowHtml(c, { full })).join('')}</ul>` : '';
  }).join('');
}

/**
 * Draw the list into `root`. `full`: the full window (a heading, each chat's first answer, a menu per chat);
 * otherwise the side panel. `onOpen(id)` opens a chat (a plain click on a row); `onNew()` starts one.
 */
export function mountChatList(root, { full = true, onOpen = null, onNew = null } = {}) {
  root.innerHTML = `<section class="chats ${full ? 'chats--full' : 'chats--panel'}" data-private ${full ? 'aria-labelledby="chats-title"' : `aria-label="${esc(w('chats'))}"`}>
    ${full ? `<div class="chats__head"><h2 class="chats__title" id="chats-title">${esc(w('chats'))}</h2><button class="btn btn--small" type="button" data-new>${icon('plus')}${esc(t('new_chat'))}</button></div>` : ''}
    <div class="chats__find">${icon('search')}<label class="sr-only" for="chats-find-${full ? 'full' : 'panel'}">${esc(w('find'))}</label>
      <input id="chats-find-${full ? 'full' : 'panel'}" type="search" autocomplete="off" spellcheck="false" placeholder="${esc(w('find'))}">
      <button class="iconbtn iconbtn--sm" type="button" data-clear aria-label="${esc(w('clear'))}" hidden>${icon('close')}</button></div>
    <div class="chats__bar"><span data-count role="status">${esc(w('kept'))}</span><button class="btn btn--quiet btn--small" type="button" data-remove-all hidden>${esc(w('remove_all'))}</button></div>
    <p class="chat__notice" data-trouble role="alert" hidden></p>
    <div class="chats__list" data-list></div>
  </section>`;
  const section = root.firstElementChild;
  const find = $('input', section);
  const count = $('[data-count]', section);
  const removeAll = $('[data-remove-all]', section);
  const trouble = $('[data-trouble]', section);
  const listBox = $('[data-list]', section);
  let shown = [];
  let searching = 0;
  let redrawing = 0;
  let turn = 0;
  let alive = true;

  const say = (text) => { trouble.textContent = text; trouble.hidden = !text; };

  /** `renamed`: draw even though a name field is there (it is the one just saved). */
  async function draw({ renamed = false } = {}) {
    const mine = ++turn;
    const query = find.value.trim();
    let list = [];
    try { list = query ? await chatStore().search(query) : await chatStore().list(); } catch (_) { list = []; }
    if (!alive || mine !== turn || (!renamed && $('.chatrow__name', listBox))) return; // a newer search, or a name being typed
    shown = list;
    count.textContent = query ? w('found').replace('{n}', String(list.length)) : w('kept');
    removeAll.hidden = Boolean(query) || !list.length;
    $('[data-clear]', section).hidden = !query;
    const empty = query ? w('no_found') : w('no_saved');
    listBox.innerHTML = list.length ? listHtml(list, { full, found: Boolean(query) }) : `<p class="chats__none">${esc(empty)}</p>`;
    if (chatStore().trouble() === 'blocked') say(w('blocked'));
  }
  const later = () => { clearTimeout(redrawing); redrawing = setTimeout(draw, REDRAW_MS); };

  find.addEventListener('input', () => { clearTimeout(searching); searching = setTimeout(draw, SEARCH_MS); });
  find.addEventListener('keydown', (e) => { if (e.key === 'Escape' && find.value) { e.stopPropagation(); find.value = ''; draw(); } });
  $('[data-clear]', section).addEventListener('click', () => { find.value = ''; draw(); find.focus(); });
  $('[data-new]', section)?.addEventListener('click', () => onNew?.());
  // "Delete all" means every chat, so it is there only without a search; the question counts them afresh, and
  // exactly those are deleted: a chat saved meanwhile (in another tab) is not taken along unseen.
  removeAll.addEventListener('click', async () => {
    if (find.value.trim()) return;
    let ids = [];
    try { ids = (await chatStore().list()).map((c) => c.id); } catch (_) { ids = []; }
    if (!ids.length) return;
    const n = String(ids.length);
    if (await choose({ title: w('delete_all').replace('{n}', n), text: w('delete_all_text'), yes: w('remove_all'), no: w('cancel'), danger: true }) !== 'yes') return;
    if (!await chatStore().remove(...ids)) say(w('not_removed'));
    find.focus();
  });
  section.addEventListener('click', (e) => {
    const more = e.target.closest('[data-more]');
    if (more) { e.preventDefault(); openMenu(more); return; }
    const link = e.target.closest('.chatrow__main');
    if (!link || !onOpen || e.metaKey || e.ctrlKey || e.shiftKey || e.button > 0) return;
    e.preventDefault();
    onOpen(link.closest('[data-row]').dataset.row);
  });

  // ---- the menu of one chat: Rename, Delete
  function closeMenu(focusBack = true) {
    const menu = $('.menu', section);
    if (!menu) return;
    const button = $('[aria-expanded="true"]', section);
    menu.remove();
    button?.setAttribute('aria-expanded', 'false');
    if (focusBack) button?.focus();
  }
  function openMenu(button) {
    const wasOpen = button.getAttribute('aria-expanded') === 'true';
    closeMenu(false);
    if (wasOpen) return;
    const row = button.closest('[data-row]');
    row.insertAdjacentHTML('beforeend', `<div class="menu" role="menu" aria-label="${esc(w('chat_menu'))}">
      <button class="menu__item" type="button" role="menuitem" data-rename>${icon('edit')}${esc(w('rename'))}</button>
      <button class="menu__item menu__item--danger" type="button" role="menuitem" data-delete>${icon('trash')}${esc(w('remove'))}</button></div>`);
    button.setAttribute('aria-expanded', 'true');
    const menu = $('.menu', row);
    const items = $$('[role="menuitem"]', menu);
    items[0].focus();
    menu.addEventListener('keydown', (e) => {
      const at = items.indexOf(document.activeElement);
      if (e.key === 'Escape') { e.stopPropagation(); closeMenu(); } else if (e.key === 'ArrowDown' || e.key === 'ArrowUp') {
        e.preventDefault();
        items[(at + (e.key === 'ArrowDown' ? 1 : items.length - 1)) % items.length].focus();
      } else if (e.key === 'Tab') closeMenu(false);
    });
    $('[data-rename]', menu).addEventListener('click', () => { closeMenu(false); rename(row); });
    $('[data-delete]', menu).addEventListener('click', () => { closeMenu(false); remove(row); });
  }
  const outside = (e) => { if (!e.target.closest?.('.menu, [data-more]')) closeMenu(false); };
  document.addEventListener('click', outside);

  async function remove(row) {
    const { row: id } = row.dataset;
    const back = () => $(`[data-row="${id}"] .chatrow__main`, section); // the chat's name, also when the list was drawn again
    if (await choose({ title: w('delete_one'), text: w('delete_one_text'), yes: w('remove'), no: w('cancel'), danger: true, back }) !== 'yes') return;
    const next = row.nextElementSibling || row.previousElementSibling;
    if (!await chatStore().remove(id)) say(w('not_removed'));
    ($('.chatrow__more, .chatrow__main', next || section) || find).focus();
  }

  function rename(row) {
    const id = row.dataset.row;
    const chat = shown.find((c) => c.id === id);
    const link = $('.chatrow__main', row);
    if (!chat || !link || !isId(id)) return;
    link.outerHTML = `<div class="chatrow__main"><input class="chatrow__name" type="text" maxlength="120" aria-label="${esc(w('name'))}" value="${esc(chat.title)}"></div>`;
    const input = $('.chatrow__name', row);
    let done = false;
    const finish = async (save) => {
      if (done) return;
      done = true;
      if (save && input.value.trim() !== chat.title) await chatStore().rename(id, input.value);
      await draw({ renamed: true });
      $(`[data-row="${id}"] .chatrow__more`, section)?.focus();
    };
    input.addEventListener('keydown', (e) => {
      if (e.key === 'Enter') { e.preventDefault(); finish(true); }
      if (e.key === 'Escape') { e.preventDefault(); e.stopPropagation(); finish(false); }
    });
    input.addEventListener('blur', () => finish(true));
    input.focus();
    input.select();
  }

  const unhear = chatStore().onChange(later);
  draw();
  return {
    focus: () => find.focus({ preventScroll: true }),
    unmount() { alive = false; unhear(); clearTimeout(searching); clearTimeout(redrawing); document.removeEventListener('click', outside); },
  };
}
