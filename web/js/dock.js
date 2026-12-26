// The side panel on every page: the open chat, or all chats. From it the same chat goes on in the full window,
// also while an answer is being written.
import { mountChatList } from './chatlist.js';
import { w } from './chatwords.js';
import { currentChat, mountChat, newChat, openChat, unmountChat } from './copilot.js';
import { choosing } from './dialog.js';
import { esc } from './format.js';
import { t } from './i18n.js';
import { icon } from './icons.js';
import { $ } from './ui.js';

const REDUCED = window.matchMedia('(prefers-reduced-motion: reduce)').matches;
const dock = $('#dock');
const head = $('.dock__head', dock);
const body = $('#dock-body');
const askLink = $('#ask-link');
let showing = 'chat'; // 'chat' | 'chats'
let list = null;

export const isDockOpen = () => dock.classList.contains('is-open');

const button = (act, name, label) => `<button class="iconbtn" type="button" data-dock="${act}" aria-label="${esc(label)}" title="${esc(label)}">${icon(name)}</button>`;

function drawHead() {
  const end = `${button('new', 'plus', t('new_chat'))}${button('full', 'full', w('full'))}${button('close', 'close', t('close'))}`;
  head.classList.toggle('dock__head--list', showing === 'chats');
  head.innerHTML = showing === 'chats'
    ? `${button('back', 'back', w('back'))}<h2 class="dock__title" id="dock-title">${esc(w('chats'))}</h2>${end}`
    : `<h2 class="dock__title" id="dock-title">${esc(t('copilot'))}</h2><button class="btn btn--quiet btn--small dock__chats" type="button" data-dock="chats">${icon('chats')}${esc(w('chats'))}</button>${end}`;
}

function showChat({ focus = true } = {}) {
  list?.unmount();
  list = null;
  showing = 'chat';
  drawHead();
  const input = mountChat(body, { compact: true });
  if (focus) input?.focus({ preventScroll: true });
}

function showChats() {
  unmountChat(body, { moving: true }); // an answer being written goes on: the reader is still in the copilot
  showing = 'chats';
  drawHead();
  list = mountChatList(body, { full: false, onOpen: async (id) => { await openChat(id); showChat(); } });
  list.focus();
}

head.addEventListener('click', (e) => {
  const act = e.target.closest('[data-dock]')?.dataset.dock;
  if (act === 'chats') showChats();
  else if (act === 'back') showChat();
  else if (act === 'new') { newChat(); showChat(); } else if (act === 'close') closeDock();
  else if (act === 'full') { // the same chat goes on there; the router closes the panel without stopping it
    const chat = currentChat();
    location.hash = showing === 'chats' ? '#/ask/chats' : chat && !chat.temporary ? `#/ask/${chat.id}` : '#/ask';
  }
});

export function openDock() {
  if (location.hash.startsWith('#/ask')) return;
  dock.hidden = false;
  requestAnimationFrame(() => dock.classList.add('is-open'));
  document.documentElement.classList.add('dock-open');
  askLink.setAttribute('aria-expanded', 'true');
  showChat();
}

/** `moving`: the chat goes on, in the full window. */
export function closeDock({ moving = false } = {}) {
  dock.classList.remove('is-open');
  document.documentElement.classList.remove('dock-open');
  askLink.setAttribute('aria-expanded', 'false');
  list?.unmount();
  list = null;
  unmountChat(body, { moving: moving || showing === 'chats' });
  showing = 'chat';
  setTimeout(() => { if (!dock.classList.contains('is-open')) dock.hidden = true; }, REDUCED ? 0 : 220);
}

/** Draw the panel again (another language). */
export function redrawDock() {
  if (!isDockOpen()) return;
  if (showing === 'chats') showChats(); else showChat({ focus: false });
}

document.addEventListener('keydown', (e) => {
  if (e.key !== 'Escape' || !isDockOpen() || choosing() || $('#cmdk').classList.contains('is-open')) return;
  closeDock();
  askLink.focus({ preventScroll: true });
});

drawHead();
