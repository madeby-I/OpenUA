// The copilot: one chat at a time, in the side panel (every page) or the full window (#/ask). Every chat is saved
// in this browser (chats.js) and nowhere else. Users see the answer, a one-line status while it works, and which
// data it used. Never tool calls. The answer comes from the site's own copilot (/api/copilot/chat), or, with a key
// the visitor saved (ownkey.js), from their own service, straight from this browser (ownkey/agent.js).
import { newId, openChats } from './chats.js';
import { boxHtml, latestHtml, messageHtml, noticeHtml, unfinished, workingHtml } from './chatview.js';
import { w } from './chatwords.js';
import { choose } from './dialog.js';
import { esc } from './format.js';
import { lang, t } from './i18n.js';
import { icon } from './icons.js';
import { isRemembered, modelName, onKeyChange, readKey, removeKey, withoutKeys } from './ownkey.js';
import { $ } from './ui.js';

const HISTORY_SENT = 12;
const HISTORY_CHAR_BUDGET = 50_000;
const GUEST_MAX_MESSAGE = 1000; // the online copy's public guests (the server checks it too)
const MAX_MESSAGE = 8000; // everybody else (the server checks it too)
const PAGE_ROOM = 0.6; // where the page scrolls, the header and the question box take the rest of the screen
const FOLLOW_PX = 120; // this close to the end, a growing answer keeps the reader at the end
const SAVE_MS = 1000; // an answer being written is saved about once a second, not on every word
const SAID_MS = 1500; // how long "Copied" stays on its button
const WRITING = 'openua.chat-writing.'; // + a chat's id: a Web Lock the tab writing its answer holds until it is done
const OPEN_KEY = 'openua.chat-open'; // this tab's open saved chat (its random id): a reload opens it again
const CARRIED_KEY = 'openua.chat-carried'; // the old single conversation's new chat, until the full window shows it

// chat: the open chat once it is saved {id, own, keyAt, temporary, title}; null = a new chat, nothing asked yet.
// history: its messages, each with an id. temporary: the next new chat is not saved.
// elsewhere: another tab is writing the open chat's unfinished answer now (it holds the chat's lock).
// follow: keep the newest text in view. Off as soon as the reader scrolls up, on again at the end.
// run: the answer being written (its AbortController is the Stop button), or null; working: its text and status so far.
// draft: a question typed in, not sent. form: the open key form (its AbortController), or null; changing: it is wanted.
// editing: the id of the question being changed. notice: one line over the box.
const state = {
  chat: null, history: [], temporary: false, elsewhere: false, run: null, working: null, form: null, enabled: true, reason: 'off',
  mounted: null, guestDaily: 0, follow: true, draft: '', changing: false, editing: '', notice: '',
};
const isGuest = () => document.documentElement.dataset.ouRole === 'guest';
const watchers = new Set();

// ------------------------------------------------------------------ where chats are kept
let store = null;
let unhear = null;

/** This browser's saved chats (chats.js), opened on first use. */
export function chatStore() {
  if (!store) useChatStore(openChats());
  return store;
}

/** Use another store of chats (the tests give one that is not the browser's). */
export function useChatStore(next) {
  unhear?.();
  store = next;
  unhear = store.onChange(heard);
}

/** Where a new chat is kept: an own-key chat goes where its key is, so it ends with the tab or stays with the key. */
const keepFor = (own) => (own && !isRemembered() ? 'tab' : 'device');

/** Which key a chat belongs to: the moment it was saved (says nothing of the key). 0 = none. */
const keyAtOf = (own) => (own ? own.saved || 0 : 0);

// ------------------------------------------------------------------ the open chat across a reload
// Only random ids, in this tab's sessionStorage: the open saved chat, and the chat the old single conversation of the
// site before saved chats became, until the full window has shown it.
const tabStore = () => { try { return globalThis.sessionStorage ?? null; } catch (_) { return null; } };
const readTab = (key) => { try { return tabStore()?.getItem(key) || ''; } catch (_) { return ''; } };
function writeTab(key, id) {
  try {
    if (id) tabStore()?.setItem(key, id);
    else tabStore()?.removeItem(key);
  } catch (_) { /* storage blocked: a reload starts a new chat */ }
}

let carried = '';
const setCarried = (id) => { carried = id; writeTab(CARRIED_KEY, id); };
const nothingOpen = () => !state.chat && !state.history.length && !state.run;

function openFirst(chat, why) {
  load(chat);
  if (why === 'carried') setCarried(chat.id);
  tellChat(why);
  redraw();
}

/**
 * Once, when the page starts. `where`: 'page' (beside a page), 'ask' (#/ask) or 'chat' (an address naming a chat or
 * the list, which decides). The one conversation a tab had before chats were saved becomes a saved chat and opens;
 * until the full window has shown it, it opens on #/ask too, also after a reload. Beside a page, the chat this tab
 * had open before a reload opens again. A temporary chat never does.
 */
export async function startChats({ where = 'page' } = {}) {
  const own = readKey();
  const before = where === 'page' ? readTab(OPEN_KEY) : '';
  const waiting = where === 'chat' ? '' : readTab(CARRIED_KEY);
  const saved = await chatStore().adopt({ own: own ? keepFor(own) : null, keyAt: keyAtOf(own) });
  const last = saved.at(-1);
  if (last) {
    if (nothingOpen()) openFirst(last, 'carried');
    return;
  }
  const id = waiting || before;
  const chat = id ? await chatStore().get(id) : null;
  if (chat && nothingOpen()) openFirst(chat, chat.id === waiting ? 'carried' : 'reopened');
}

/** Is `id` the chat the old single conversation became, not yet shown in the full window? Says so once. */
export function takeCarried(id) {
  const yes = Boolean(id) && carried === id;
  setCarried('');
  return yes;
}

/** The open chat, as the window and the side panel show it: {id, title, own, temporary}, or null for a new one. */
export const currentChat = () => (state.chat ? { ...state.chat } : null);

/** Is the next new chat a temporary one? */
export const isTemporary = () => Boolean(state.chat ? state.chat.temporary : state.temporary);

/**
 * Call `listener(currentChat(), why)` when the open chat changes. `why`: 'new' (a new chat), 'opened', 'saved' (its
 * first question was saved: it has an id now), 'renamed', 'changed' (in another tab), 'deleted' (here or elsewhere),
 * 'carried' (the old single conversation, opened as a saved chat), 'reopened' (after a reload).
 */
export function onChatChange(listener) { watchers.add(listener); return () => watchers.delete(listener); }
function tellChat(why) {
  if (carried && state.chat?.id !== carried) setCarried(''); // the visitor moved on to another chat
  writeTab(OPEN_KEY, state.chat && !state.chat.temporary ? state.chat.id : '');
  watchers.forEach((listener) => listener(currentChat(), why));
}

function load(chat) {
  state.chat = { id: chat.id, own: Boolean(chat.own), keyAt: chat.own ? chat.keyAt || 0 : 0, temporary: Boolean(chat.temporary), title: chat.title };
  state.history = chat.messages.map((m) => (chat.own ? { ...m, own: true } : { ...m }));
  state.elsewhere = false;
  lookForWriter(chat);
}

// ------------------------------------------------------------------ an answer another tab is writing
const locks = () => { try { return globalThis.navigator?.locks || null; } catch (_) { return null; } };
const waitingFor = new Set(); // chats whose writer this tab waits to finish

/**
 * An unfinished answer in a chat just opened: being written in another tab (it holds the chat's lock), or cut off
 * (a reload, a closed tab). Without Web Locks nobody can tell: it is shown as stopped, never "being written" for good.
 */
async function lookForWriter(chat) {
  const lock = locks();
  if (!lock || !chat.messages.some((m) => m.pending)) return;
  let held = false;
  try { held = (await lock.query()).held.some((l) => l.name === WRITING + chat.id); } catch (_) { held = false; }
  if (state.chat?.id !== chat.id || state.run || held === state.elsewhere) return;
  state.elsewhere = held;
  drawThread();
  if (!held || waitingFor.has(chat.id)) return;
  waitingFor.add(chat.id);
  // Granted once the writer lets go: it finished (its last words come as a change), stopped, or its tab closed.
  lock.request(WRITING + chat.id, () => undefined).then(() => chatStore().get(chat.id)).then((saved) => {
    waitingFor.delete(chat.id);
    if (!saved || state.chat?.id !== saved.id || state.run) return;
    load(saved);
    drawThread();
  }).catch(() => { waitingFor.delete(chat.id); });
}

/**
 * While this tab writes an answer into chat `id`, it holds the chat's lock until `done`. It never waits for it: when
 * another tab holds it (it writes there too), this one writes without. Resolves once that is settled.
 */
function holdWhileWriting(id, done) {
  const lock = locks();
  if (!lock || !id) return Promise.resolve();
  return new Promise((held) => {
    lock.request(WRITING + id, { ifAvailable: true }, (got) => { held(); return got ? done : undefined; }).catch(() => held());
  });
}

/** Stop the answer being written: it belongs to the chat that is being left, and keeps what was written. */
function stopRun() {
  state.run?.abort();
  state.run = null;
  state.working = null;
}

// A reload or a closed page ends the answer it was writing: it is kept as stopped, with "Ask again", as after Stop.
globalThis.window?.addEventListener('pagehide', () => state.run?.abort());

/** Start a new chat. `temporary`: it is not saved and is in no list. */
export function newChat({ temporary = false } = {}) {
  stopRun();
  Object.assign(state, { chat: null, history: [], temporary, elsewhere: false, editing: '', notice: '' });
  tellChat('new');
  redraw();
}

export const resetChat = () => newChat();

/** Open a saved chat. False: it is not in this browser (deleted, or kept in another tab or browser). */
export async function openChat(id) {
  if (state.chat?.id === id) return true;
  const chat = await chatStore().get(id);
  if (!chat) return false;
  if (state.chat?.id === id) return true; // opened meanwhile
  stopRun();
  Object.assign(state, { temporary: false, editing: '', notice: '' });
  load(chat);
  tellChat('opened');
  redraw();
  return true;
}

// Old chats deleted to make room are said once in a page; a chat kept only in the page is said once for that chat.
let madeRoomSaid = false;
const troubleSaid = new Set();

/** Something changed in the saved chats, here or in another tab. */
function heard(event) {
  if (event.toMakeRoom && !madeRoomSaid) { madeRoomSaid = true; setNotice(w('made_room')); }
  const chat = state.chat;
  if (!chat || chat.temporary) return;
  const gone = event.type === 'removed' && (event.ids.includes(chat.id) || (event.own && chat.own && chat.keyAt === event.keyAt));
  if (gone) {
    stopRun();
    Object.assign(state, { chat: null, history: [], editing: '', notice: event.remote ? w('deleted_elsewhere') : state.notice });
    tellChat('deleted');
    redraw();
    return;
  }
  if (event.type !== 'changed' || !event.ids.includes(chat.id) || state.run) return;
  chatStore().get(chat.id).then((saved) => {
    if (!saved || state.chat?.id !== saved.id || state.run) return;
    if (!event.remote) { state.chat.title = saved.title; tellChat('renamed'); return; } // renamed here, or an answer finished
    load(saved); // written in another tab: its messages, as they are now
    tellChat('changed');
    drawThread();
  }).catch(() => {});
}

// ------------------------------------------------------------------ settings from the page
export function setEnabled(enabled, reason = 'off') { state.enabled = Boolean(enabled); state.reason = reason; }

/** Questions a public guest may ask per day (0 = not a guest, or unknown): shown under the suggestions. */
export function setGuestDaily(n) { state.guestDaily = Number.isInteger(n) && n > 0 ? n : 0; }

export function suggestions() {
  return lang() === 'uk'
    ? ['Скільки коштує долар у банках зараз?', 'Які найбільші тендери відкриті цього тижня?', 'Скільки коштує борщовий набір у Сільпо?', 'Де зараз повітряна тривога?']
    : ['How much is the dollar at banks right now?', 'What are the biggest open tenders this week?', 'How much does a borscht vegetable set cost at Silpo?', 'Where are air-raid alerts right now?'];
}

/** Type a question into the chat without sending it. */
export function setDraft(question) {
  state.draft = question;
  if (state.mounted) redraw();
}

// ------------------------------------------------------------------ drawing
const suggestHtml = () => `<div class="chat__suggest">${suggestions().map((q) => `<button class="chip chip--ask" type="button" data-ask="${esc(q)}">${esc(q)}</button>`).join('')}</div>`;
const guestNote = () => (isGuest() && state.guestDaily && !readKey() ? `<p class="chat__note">${esc(t('copilot_guest').replace('{n}', String(state.guestDaily)))}</p>` : '');
const introHtml = () => `<div class="chat__intro">${suggestHtml()}${guestNote()}</div>`;

function threadHtml() {
  if (!state.history.length && !state.run) return introHtml();
  const busy = Boolean(state.run);
  const options = { busy, editing: state.editing, elsewhere: state.elsewhere };
  return state.history.map((m) => messageHtml(m, options)).join('') + (state.run ? workingHtml(state.working) : '');
}

/** A chat held one way (the site's copilot, or the visitor's key) and continued the other way starts a new one. */
const otherWay = (own) => Boolean(state.chat && state.history.length && Boolean(state.chat.own) !== Boolean(own) && (own || state.enabled));

/** A chat held with one key goes on with that key only: another key (also of another service) starts a new chat. */
const otherKey = (own) => Boolean(own && state.chat?.own && state.history.length && state.chat.keyAt !== keyAtOf(own));

/** The empty full window: a greeting, the box in the middle, the example questions. */
function emptyHtml(box) {
  const temporary = isTemporary();
  return `<div class="cwempty" data-empty><div class="cwcol">
    <h2 class="cwempty__title">${esc(w(temporary ? 'temp' : 'hello'))}</h2>
    ${temporary ? `<p class="cwempty__note">${esc(w('temp_note'))}</p>` : ''}
    ${noticeHtml(state.notice)}${box}${temporary ? '' : suggestHtml()}${guestNote()}
  </div></div>`;
}

function threadLayoutHtml(box, layout, notice) {
  const col = layout === 'window' ? 'cwcol ' : '';
  return `<div class="chat__thread" data-thread><div class="${col}chat__msgs" data-msgs aria-live="polite">${threadHtml()}</div></div>
    <div class="cwdock"><div class="${col}cwdock__in">${latestHtml()}${noticeHtml(notice)}${box}</div></div>`;
}

/**
 * Render the open chat into `root` and return its text box. `compact` (or layout 'dock'): the side panel; otherwise
 * the middle of the full window. `draft`: a question to type in. With the key form wanted: the form, and null.
 */
export function mountChat(root, { compact = false, layout = compact ? 'dock' : 'window', draft = state.draft } = {}) {
  state.mounted = { root, layout };
  state.draft = draft;
  state.form?.abort();
  state.form = null;
  const own = readKey();
  if (state.changing) { mountKeyForm(root, own); return null; }
  const id = `chat-input-${layout === 'dock' ? 'dock' : 'page'}`;
  const box = boxHtml({ id, placeholder: t('ask_placeholder').split(':')[0], max: isGuest() && !own ? GUEST_MAX_MESSAGE : MAX_MESSAGE, keyButton: !own && !state.enabled, temporary: isTemporary() });
  const notice = state.notice || (otherWay(own) ? w('other_way') : otherKey(own) ? w('other_key') : '');
  const empty = layout === 'window' && !state.history.length && !state.run;
  const kept = own || state.chat?.own; // the testers' script leaves out everything said with an own key
  root.innerHTML = `<div class="chat chat--${layout}" ${kept ? 'data-private' : ''}><span class="sr-only" role="status" data-said></span>${empty ? emptyHtml(box) : threadLayoutHtml(box, layout, notice)}</div>`;
  const chat = root.firstElementChild;
  const form = $('[data-form]', root);
  const input = $('textarea', form);
  input.value = draft;
  form.addEventListener('submit', (e) => { e.preventDefault(); if (state.run) state.run.abort(); else send(input.value); });
  input.addEventListener('keydown', (e) => { if (e.key === 'Enter' && !e.shiftKey && !e.isComposing) { e.preventDefault(); if (!state.run) send(input.value); } });
  input.addEventListener('input', () => { state.draft = input.value; fitText(input); });
  chat.addEventListener('click', onAct);
  chat.addEventListener('submit', onEdit);
  chat.addEventListener('keydown', onEditKey);
  $('[data-thread]', root)?.addEventListener('scroll', noteReaderPosition, { passive: true });
  drawSend();
  if (own) mountOwnBar($('[data-own]', root));
  state.follow = true;
  scrollThread();
  return input;
}

/** The text box grows with its text, up to a few lines. */
function fitText(input) {
  input.style.height = 'auto';
  input.style.height = `${Math.min(input.scrollHeight, 180)}px`;
}

const redraw = () => (state.mounted ? mountChat(state.mounted.root, { layout: state.mounted.layout }) : null);

/** Only the messages: the box keeps what is typed in it, and its focus. */
function drawThread() {
  const list = state.mounted && $('[data-msgs]', state.mounted.root);
  if (!list || (state.mounted.layout === 'window' && !state.history.length && !state.run)) { redraw(); return; }
  list.innerHTML = threadHtml();
}

function setNotice(text) {
  state.notice = text;
  const line = state.mounted && $('.chat__notice', state.mounted.root);
  if (!line) return;
  line.textContent = text;
  line.hidden = !text;
}

/** The button by the text box: Ask, or Stop while an answer is being written. */
function drawSend() {
  const button = state.mounted && $('.chat__send', state.mounted.root);
  if (!button) return;
  const label = t(state.run ? 'stop' : 'ask');
  button.classList.toggle('btn--primary', !state.run);
  button.setAttribute('aria-label', state.run ? label : t('ask_send'));
  button.innerHTML = `${icon(state.run ? 'stop' : 'send')}<span>${esc(label)}</span>`;
}

// ------------------------------------------------------------------ the buttons on a chat
function onAct(e) {
  const button = e.target.closest('[data-act]');
  if (!button) return;
  const { act, id } = button.dataset;
  if (act === 'copy') copyMessage(id, button);
  else if (act === 'again') askAgain(id);
  else if (act === 'edit' && !state.run) { state.editing = id; drawThread(); $(`#edit-${id}`, state.mounted.root)?.focus(); }
  else if (act === 'cancel-edit') stopEditing();
  else if (act === 'key') openKeyForm();
  else if (act === 'latest') scrollThread(true);
}

function stopEditing() {
  const id = state.editing;
  state.editing = '';
  drawThread();
  $(`[data-msg="${id}"] [data-act="edit"]`, state.mounted.root)?.focus();
}

function onEdit(e) {
  const edit = e.target.closest('[data-edit]');
  if (!edit) return;
  e.preventDefault();
  send($('textarea', edit).value, { from: edit.dataset.edit });
}

function onEditKey(e) {
  if (!e.target.closest('[data-edit]')) return;
  if (e.key === 'Escape') { e.stopPropagation(); stopEditing(); }
  if (e.key === 'Enter' && !e.shiftKey && !e.isComposing) { e.preventDefault(); send(e.target.value, { from: state.editing }); }
}

/** An answer asked again: its question goes again, in place of everything from there on. */
function askAgain(answerId) {
  const at = state.history.findIndex((m) => m.id === answerId);
  const question = state.history.slice(0, at).findLast((m) => m.role === 'user');
  if (question && !state.run) send(question.content, { from: question.id });
}

async function copyMessage(id, button) {
  const message = state.history.find((m) => m.id === id);
  if (!message) return;
  let said = w('copied');
  try { await navigator.clipboard.writeText(message.content); } catch (_) { said = w('copy_failed'); }
  const status = state.mounted && $('[data-said]', state.mounted.root);
  if (status) status.textContent = said;
  if (!button.isConnected) return;
  const before = button.innerHTML;
  button.setAttribute('aria-label', said);
  button.title = said;
  if (said === w('copied')) button.innerHTML = icon('check');
  setTimeout(() => {
    button.innerHTML = before;
    button.setAttribute('aria-label', w('copy'));
    button.title = w('copy');
    if (status) status.textContent = '';
  }, SAID_MS);
}

// ------------------------------------------------------------------ the visitor's own key (loaded when needed)
const loadForm = () => import('./ownkey/form.js');

function openKeyForm() {
  state.changing = true;
  redraw();
}

/** The key form, wherever the chat is drawn next (search's "Ask with your own key"). */
export const showKeyForm = openKeyForm;

/** The form for a key, in the chat's place. It can be cancelled: the chat and what was typed are still there. */
function mountKeyForm(root) {
  root.innerHTML = '<div class="chat chat--key" data-private></div>';
  const box = root.firstElementChild;
  const open = new AbortController();
  state.form = open;
  const note = state.reason === 'owner' && !document.documentElement.dataset.ouRole ? t('copilot_owner') : '';
  const onCancel = () => { state.changing = false; redraw()?.focus(); };
  loadForm().then((form) => {
    if (!open.signal.aborted) form.keyForm(box, { note, signal: open.signal, onCancel });
  }).catch(() => { box.innerHTML = `<p class="msg__error" role="alert">${esc(t('unavailable'))}</p>`; });
}

/** In the box: which model answers, and the key's settings. */
function mountOwnBar(box) {
  loadForm().then((form) => form.ownBar(box, {
    onChange: () => openKeyForm(),
    onRemove: removeKeyAsking,
    onRemember: keyRemembered,
  })).catch(() => {});
}

/** "Remember on this device" was switched: the key's chats follow it. One the browser does not let move is said. */
export async function keyRemembered(remember) {
  if (!await chatStore().moveOwn(remember ? 'device' : 'tab', keyAtOf(readKey()))) setNotice(w('not_moved'));
}

/** Delete one chat, in every tab. One the browser does not let go stays open, and that is said. */
export async function deleteChat(id) {
  const gone = await chatStore().remove(id);
  if (!gone) setNotice(w('not_removed'));
  return gone;
}

/**
 * "Remove key": with chats held with this key, the visitor chooses whether they go too. Keeping them is the second
 * button. Chats kept from an earlier key are not this key's: they are not counted, and stay.
 */
export async function removeKeyAsking() {
  const keyAt = keyAtOf(readKey());
  const count = keyAt ? (await chatStore().list().catch(() => [])).filter((c) => c.own && c.keyAt === keyAt).length : 0;
  if (count) {
    const n = String(count);
    const choice = await choose({ title: w('remove_key'), text: w('remove_key_text').replace('{n}', n), yes: w('remove_key_chats').replace('{n}', n), no: w('keep_chats'), danger: true });
    if (!choice) return;
    if (choice === 'yes' && !await chatStore().removeOwn(keyAt)) setNotice(w('not_removed'));
  }
  removeKey();
}

onKeyChange(() => {
  state.changing = false;
  if (!readKey()) stopRun(); // removed: stop using it at once. Its chats go only when the visitor said so
  redraw()?.focus({ preventScroll: true });
});

/**
 * The chat in `root` is closed. An answer paid with the visitor's own key stops there and keeps what was written:
 * nobody reads on, and every further word would cost them. The site's own copilot finishes its answer.
 * `moving`: the same chat is about to be drawn in the other place (side panel, full window), so nothing is closed.
 */
export function unmountChat(root, { moving = false } = {}) {
  if (!state.mounted || state.mounted.root !== root) return;
  if (!moving && state.working?.reply.own) state.run?.abort();
  state.mounted = null;
  state.changing = false;
  state.form?.abort(); // a key typed or being checked in a closed chat is not kept
  state.form = null;
}

// ------------------------------------------------------------------ following the newest text
/** Space left below the reader: inside the chat's own scrolling, or on the page. */
function spaceBelow(thread) {
  if (thread.scrollHeight > thread.clientHeight + 1) return thread.scrollHeight - thread.scrollTop - thread.clientHeight;
  const page = document.scrollingElement || document.documentElement;
  return page.scrollHeight - page.scrollTop - window.innerHeight;
}

function noteReaderPosition() {
  const thread = state.mounted && $('[data-thread]', state.mounted.root);
  if (!thread) return;
  state.follow = spaceBelow(thread) < FOLLOW_PX;
  const latest = $('.cwlatest', state.mounted.root);
  if (latest) latest.hidden = state.follow;
}
window.addEventListener('scroll', noteReaderPosition, { passive: true });

/** Bring the newest text into view, unless the reader scrolled up to read (force: they just asked).
    An answer taller than the screen stays at its first line: people read from the top. */
function scrollThread(force = false) {
  const thread = state.mounted && $('[data-thread]', state.mounted.root);
  if (!thread || !(force || state.follow)) return;
  state.follow = true;
  const latest = $('.cwlatest', state.mounted.root);
  if (latest) latest.hidden = true;
  const last = ($('[data-msgs]', state.mounted.root) || thread).lastElementChild;
  if (!last) { thread.scrollTop = thread.scrollHeight; return; }
  const room = thread.scrollHeight > thread.clientHeight + 1 ? thread.clientHeight : window.innerHeight * PAGE_ROOM;
  const long = !force && last.classList.contains('msg--bot') && last.offsetHeight > room;
  last.scrollIntoView({ block: long ? 'start' : 'end' });
  if (long) state.follow = false;
}

// A page's own suggested question (a chip outside the chat) starts a new chat, so its answer
// is not read against an old one. Runs before main.js sends it (capture phase). With the key form open it is only typed in.
document.addEventListener('click', (e) => {
  const chip = e.target.closest('[data-ask]');
  if (!chip || chip.closest('.chat') || state.run || state.form || state.changing || !state.history.length) return;
  newChat();
}, true);

// ------------------------------------------------------------------ asking
function parseEvents(buffer, onEvent) {
  let rest = buffer;
  let index = rest.indexOf('\n\n');
  while (index >= 0) {
    const chunk = rest.slice(0, index);
    rest = rest.slice(index + 2);
    const line = chunk.split('\n').find((l) => l.startsWith('data: '));
    if (line) {
      try { onEvent(JSON.parse(line.slice(6))); } catch (_) { /* partial or malformed line: skip */ }
    }
    index = rest.indexOf('\n\n');
  }
  return rest;
}

/** The site's own copilot. Throws `friendly` errors in our words; Stop closes the request, and the server stops too. */
export async function askServer({ message, history, signal, emit }) {
  const response = await fetch('/api/copilot/chat', {
    method: 'POST', headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ message, history, lang: lang() }), signal,
  });
  if (!response.ok) {
    // The online copy explains its refusals ({message: {uk, en}}): show that instead of a generic line.
    let data = null;
    try { data = await response.json(); } catch (_) { /* not JSON */ }
    const error = new Error(response.status === 429 ? 'rate' : 'down');
    error.friendly = data && data.message && typeof data.message[lang()] === 'string' ? data.message[lang()] : '';
    throw error;
  }
  const reader = response.body.getReader();
  const decoder = new TextDecoder();
  let buffer = '';
  for (;;) {
    const { value, done } = await reader.read();
    if (done) break;
    buffer = parseEvents(buffer + decoder.decode(value, { stream: true }), emit);
  }
}

/** The visitor's own service, straight from this browser: nothing of it passes through our server. */
async function askOwnService(own, question) {
  const { answer } = await import('./ownkey/agent.js');
  await answer({ record: own, ...question });
}

/**
 * Earlier turns to send along: the newest that fit, without questions that got no answer. A chat held
 * with the visitor's own key never goes to our server, nor the other way round.
 */
export function earlierTurns(history, own, room) {
  const said = history.filter((m, i) => Boolean(m.own) === own && m.content && (m.role !== 'user' || history[i + 1]?.content))
    .slice(-HISTORY_SENT).map(({ role, content }) => ({ role, content }));
  while (said.length && (said[0].role !== 'user' || said.reduce((n, m) => n + m.content.length, 0) > room)) said.shift();
  return said;
}

/** The box's text field, where the chat is on screen. (A question being changed has one too, but never while
    an answer is written or right after it, when this is asked.) */
const mainInput = () => state.mounted && $('textarea', state.mounted.root);

/** A question asked while an answer is still being written waits in the text box, after what is typed there. */
function keepForLater(question) {
  const input = mainInput();
  const typed = (input ? input.value : state.draft).trimEnd();
  if (typed === question || typed.endsWith(`\n${question}`)) return; // asked twice
  state.draft = typed ? `${typed}\n${question}` : question;
  if (!input) return;
  input.value = state.draft;
  fitText(input);
}

/** Say when the browser kept the chat only in this page: once for a chat. */
function noteTrouble(chat) {
  if (chat?.place !== 'memory' || chat.temporary || troubleSaid.has(chat.id)) return;
  troubleSaid.add(chat.id);
  setNotice(w(chatStore().trouble() === 'full' ? 'full_store' : 'blocked'));
}

/** The question and an empty answer, saved before the answer comes. Resolves with the chat's id, or null: it was deleted. */
async function keepQuestion(own, user, reply, from) {
  const pending = { ...reply, pending: true };
  try {
    if (!state.chat) {
      const { temporary } = state;
      const keyAt = keyAtOf(own);
      const chat = await chatStore().start([user, pending], { own: Boolean(own), keyAt, keep: temporary ? 'none' : keepFor(own) });
      if (!state.chat && state.history.includes(user)) { // still on screen (the answer may have come first)
        state.chat = { id: chat.id, own: Boolean(own), keyAt, temporary, title: chat.title };
        tellChat('saved');
      }
      noteTrouble(chat);
      return chat.id;
    }
    const { id } = state.chat;
    const chat = await chatStore().add(id, [user, pending], { from });
    if (!chat) return null;
    if (state.chat?.id === id && state.chat.title !== chat.title) { state.chat.title = chat.title; tellChat('renamed'); }
    noteTrouble(chat);
    return id;
  } catch (_) {
    return null;
  }
}

/**
 * Saves an answer as it is written: about once a second, then once more when it is done. When it can no longer go
 * in (deleted in another tab, or changed there: the question it answers is not there any more), the answer stops,
 * and `run.lost` says which.
 */
function answerWriter(saved, reply, user, run) {
  let timer = 0;
  let writes = Promise.resolve();
  const lost = async (id) => {
    if (!run.signal.aborted) run.abort();
    if (run.lost) return;
    run.lost = id && await chatStore().get(id).catch(() => null) ? 'changed' : 'deleted';
    if (state.run === run || !state.run) setNotice(w(run.lost === 'changed' ? 'changed_elsewhere' : 'deleted_elsewhere'));
  };
  const write = (step) => {
    writes = writes.then(() => saved).then(async (id) => {
      if (!id) { await lost(''); return; }
      if (await step(id) === null) await lost(id);
    }).catch(() => {});
    return writes;
  };
  return {
    soon() {
      if (!timer) timer = setTimeout(() => { timer = 0; write((id) => chatStore().fill(id, reply.id, { content: reply.content })); }, SAVE_MS);
    },
    /** `fields`: the answer as it ended; null: nothing came, and the question is taken back. */
    done(fields) {
      clearTimeout(timer);
      timer = 0;
      return write((id) => (fields ? chatStore().fill(id, reply.id, fields) : chatStore().add(id, [], { from: user.id })));
    },
  };
}

/** Ask a question. Streams into whichever chat is mounted. `from`: in place of this question and what came after it. */
export async function send(raw, { from = '' } = {}) {
  const own = readKey();
  const message = withoutKeys(String(raw || '').trim()).slice(0, MAX_MESSAGE); // a key pasted here by mistake goes no further
  if (!message) return;
  if (state.run) { keepForLater(message); return; }
  if (!state.mounted) { state.draft = message; return; }
  if (!(own || state.enabled)) { state.draft = message; openKeyForm(); return; } // asked when the key is there
  if (otherWay(own) || otherKey(own)) { const temporary = state.chat.temporary; newChat({ temporary }); } // one chat, one way of answering
  const at = from ? state.history.findIndex((m) => m.id === from) : state.history.length;
  if (at < 0) return;
  const run = new AbortController();
  // WebKit ends a page's requests before "pagehide": the answer would read "broke off". Only while it is written,
  // so a page with no answer going stays fit for the back/forward cache.
  const leaving = () => run.abort();
  globalThis.window?.addEventListener('beforeunload', leaving);
  const mark = own ? { own: true } : {};
  const user = { id: newId(), role: 'user', content: message, ...mark };
  const reply = { id: newId(), role: 'assistant', content: '', sources: [], error: '', ...mark };
  const history = earlierTurns(state.history.slice(0, at), Boolean(own), HISTORY_CHAR_BUDGET - message.length);
  Object.assign(state, { run, draft: '', editing: '', notice: '', history: [...state.history.slice(0, at), user], working: { reply, status: '' } });
  const input = redraw();
  input?.focus({ preventScroll: true });
  scrollThread(true);
  const kept = keepQuestion(own, user, reply, from);
  let finished = () => {};
  const holding = kept.then((id) => holdWhileWriting(id, new Promise((resolve) => { finished = resolve; })));
  const writer = answerWriter(kept.then(async (id) => { await holding; return id; }), reply, user, run);
  // Where the answer is on screen now: the chat can be closed, reopened or redrawn while it is written.
  const box = () => state.mounted && $('.is-working', state.mounted.root);
  const emit = (event) => {
    if (run.signal.aborted && !['sources', 'links', 'usage'].includes(event.type)) return;
    if (event.type === 'text' || event.type === 'reset') {
      reply.content = event.type === 'text' ? reply.content + event.text : ''; // reset: that was a working note, not the answer
      writer.soon();
      const body = box() && $('.msg__body', box());
      if (body) { body.innerHTML = unfinished(reply); scrollThread(); }
    } else if (event.type === 'status') {
      if (state.run === run) state.working.status = event.text;
      const status = box() && $('[data-status]', box());
      if (status) status.textContent = event.text;
    } else if (event.type === 'sources') reply.sources = event.items || [];
    else if (event.type === 'links' && own) reply.links = event.items;
    else if (event.type === 'usage' && own) reply.usage = { input: event.input_tokens, output: event.output_tokens, model: modelName(own) };
    else if (event.type === 'error') reply.error = event.error;
  };
  try {
    const question = { message, history, signal: run.signal, emit };
    await (own ? askOwnService(own, { ...question, links: state.history.flatMap((m) => (m.own && m.links) || []) }) : askServer(question));
  } catch (error) {
    if (!run.signal.aborted) {
      reply.error = error.friendly || (lang() === 'uk'
        ? (error.message === 'rate' ? 'Забагато запитань поспіль. Спробуйте за хвилину.' : 'Копілот зараз не відповідає. Спробуйте ще раз.')
        : (error.message === 'rate' ? 'Too many questions in a row. Try again in a minute.' : 'The copilot is not answering right now. Please try again.'));
    }
  }
  globalThis.window?.removeEventListener?.('beforeunload', leaving);
  reply.stopped = run.signal.aborted;
  // A stopped or broken-off answer never got its final count (Claude says it at the end): none is better than a wrong one.
  if (reply.stopped || reply.error) delete reply.usage;
  const said = Boolean(reply.content || reply.error || reply.stopped);
  const written = writer.done(said ? { ...reply, pending: false } : null).finally(() => finished());
  if (state.run !== run) { await written; return; } // another chat was opened meanwhile: this one is saved as it stopped
  await written; // so `run.lost` is known
  if (state.run !== run) return;
  state.run = null;
  state.working = null;
  state.history = said ? [...state.history, reply] : state.history.slice(0, -1);
  const changed = run.lost === 'changed' && state.chat && await chatStore().get(state.chat.id).catch(() => null);
  if (changed && state.run === null && state.chat?.id === changed.id) { load(changed); tellChat('changed'); } // what the other tab made of it
  if (box() || changed) { // otherwise closed, or the key form is in its place: the answer is there when the chat is drawn again
    drawThread();
    drawSend();
    scrollThread();
    mainInput()?.focus({ preventScroll: true });
  }
}
