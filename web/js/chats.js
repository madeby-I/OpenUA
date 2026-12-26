// Saved chats with the copilot. They live in this browser only: nothing here makes a request, and no address holds
// more than a chat's random id. Three places, each chat in one of them:
//   device  IndexedDB, the usual place. Room for hundreds of long chats, which localStorage (about 5 MB, rewritten
//           whole on every change) does not have; and a change is one step, so two tabs cannot undo each other's.
//   tab     sessionStorage, for chats held with a key the visitor did not ask to remember: both go with the tab.
//   memory  a temporary chat, or one the browser refused to store. It ends with the page.
// Every change reads the saved chat first, so a chat deleted in one tab is never written back by another.
// An own-key chat carries `keyAt`, the moment its key was saved (a time, nothing of the key): it goes, moves and is
// counted with that key only, never with a key saved later.
import { withoutKeys } from './ownkey.js';

const DB = 'openua.chats';
const TAB_KEY = 'openua.chats.'; // + id
const OWN_GONE_KEY = 'openua.chats-own-gone'; // the keys (their keyAt) removed with their chats: a tab asleep drops those when it wakes
const OWN_GONE_MAX = 50;
const OLD_KEY = 'openua.chat'; // the one conversation a tab had before chats were saved
const OPEN_MS = 3000; // a database that does not open by then is treated as blocked
const ROOM_ROUNDS = 3; // a save refused for want of room: the oldest tenth goes, this many times at most
const TITLE_CHARS = 60;
const ANSWER_CHARS = 160;
const MAX_LINKS = 200;
const LINK_CHARS = 2000;
const DAY_MS = 86_400_000;
const ID = /^[a-z0-9]{20}$/;
const APOSTROPHES = /['’ʼ`]/g;

/** A random id: a chat's address is `#/ask/<id>`. It says nothing about the chat. */
export const newId = () => Array.from(crypto.getRandomValues(new Uint8Array(20)), (b) => (b % 36).toString(36)).join('');

/** Can this part of an address be a chat's id? */
export const isId = (text) => ID.test(String(text));

const cut = (text, max) => {
  if (text.length <= max) return text;
  const head = text.slice(0, max);
  const word = head.lastIndexOf(' ');
  return `${head.slice(0, word > max / 2 ? word : max).trimEnd()}…`;
};

const oneLine = (text) => withoutKeys(String(text ?? '')).replace(/\s+/g, ' ').trim();

/** A chat's title: its first question, short, without the question mark. */
export function titleFrom(question) {
  const text = oneLine(question).replace(/[\s?.!…]+$/, '');
  return cut(text.charAt(0).toUpperCase() + text.slice(1), TITLE_CHARS);
}

/** An answer as plain text, for the list and the search: no Markdown marks, no table rules. */
export const plain = (text) => String(text ?? '')
  .replace(/^\s*\|?[\s:|-]*-{3}[\s:|-]*$/gm, ' ')
  .replace(/\[([^\]]+)\]\([^)]*\)/g, '$1')
  .replace(/^#{1,4} /gm, '').replace(/\*\*|`/g, '').replace(/\s*\|\s*/g, ' · ')
  .replace(/\s+/g, ' ').replace(/(?:· ?){2,}/g, '· ').replace(/^[ ·]+|[ ·]+$/g, '');

/** Which part of the list a chat belongs to: 'today', 'yesterday', 'week' or 'older', by the reader's own calendar. */
export function groupOf(at, now = Date.now()) {
  const midnight = (time) => new Date(time).setHours(0, 0, 0, 0);
  const days = Math.round((midnight(now) - midnight(at)) / DAY_MS); // rounded: a day is 23 or 25 hours twice a year
  if (days <= 0) return 'today';
  if (days === 1) return 'yesterday';
  return days <= 7 ? 'week' : 'older';
}

// ------------------------------------------------------------------ what is saved
const isSource = (s) => Boolean(s && typeof s === 'object' && typeof s.id === 'string' && s.id);

/**
 * A message with only the fields a chat needs. A key pasted into a question by mistake is not saved. A damaged
 * field is left out; a message read back without an id gets `fallbackId`, so it keeps one id from read to read.
 */
function tidyMessage(m, fallbackId = '') {
  if (!m || typeof m !== 'object' || !['user', 'assistant'].includes(m.role)) return null;
  const said = { id: typeof m.id === 'string' && m.id ? m.id : fallbackId || newId(), role: m.role, content: withoutKeys(String(m.content ?? '')) };
  if (m.error) said.error = withoutKeys(String(m.error));
  if (m.stopped) said.stopped = true;
  if (m.pending) said.pending = true; // the answer was being written; still so after a reload = it was cut off
  const sources = Array.isArray(m.sources) ? m.sources.filter(isSource) : [];
  if (sources.length) said.sources = sources.map(({ id, name, name_uk }) => ({ id, name: String(name ?? id), ...(name_uk ? { name_uk: String(name_uk) } : {}) }));
  if (Array.isArray(m.links)) said.links = m.links.filter((l) => typeof l === 'string' && l.length <= LINK_CHARS).slice(0, MAX_LINKS); // an own-key answer links only to these
  if (m.usage && typeof m.usage === 'object') said.usage = { input: Number(m.usage.input) || 0, output: Number(m.usage.output) || 0, model: String(m.usage.model ?? '') };
  return said;
}

const tidyAll = (messages) => messages.map((m) => tidyMessage(m)).filter(Boolean);

/** A saved chat read back, or null when it is damaged beyond use. What is damaged inside it is left out. */
function readable(chat) {
  try {
    if (!chat || !isId(chat.id) || typeof chat.title !== 'string' || !Number.isFinite(chat.at) || !Array.isArray(chat.messages)) return null;
    const messages = chat.messages.map((m, i) => tidyMessage(m, `${chat.id}-${i}`)).filter(Boolean);
    return { ...chat, own: Boolean(chat.own), ...(chat.own ? { keyAt: Number(chat.keyAt) || 0 } : {}), messages };
  } catch (_) {
    return null;
  }
}

/** What the list shows of a chat: everything but the messages, and its first answer, which goes with the title. */
const summary = ({ messages, ...rest }) => ({ ...rest, count: messages.length, answer: cut(plain(messages.find((m) => m.role === 'assistant' && m.content)?.content), ANSWER_CHARS) });

const newestFirst = (a, b) => b.at - a.at;

// ------------------------------------------------------------------ three places, one shape
// all() → summaries · read(id) → chat or null · full() → chats · remove(ids)
// change(id, step): step gets the saved chat (or null) and returns the new one, or null to leave things as they are.

function memoryPlace() {
  const kept = new Map();
  return {
    kept,
    async all() { return [...kept.values()].map(summary); },
    async full() { return [...kept.values()]; },
    async read(id) { return kept.get(id) ?? null; },
    async change(id, step) { const next = step(kept.get(id) ?? null); if (next) kept.set(id, next); return next; },
    async remove(ids) { ids.forEach((id) => kept.delete(id)); },
  };
}

function tabPlace(tab, ownGone) {
  const keys = () => { try { return Array.from({ length: tab.length }, (_, i) => tab.key(i)).filter((k) => k?.startsWith(TAB_KEY)); } catch (_) { return []; } };
  const read = (id) => {
    try {
      const chat = readable(JSON.parse(tab.getItem(TAB_KEY + id)));
      if (!chat || !(chat.own && ownGone().includes(chat.keyAt))) return chat;
      tab.removeItem(TAB_KEY + id); // its key was removed with its chats while this tab was asleep
    } catch (_) { /* damaged, or storage blocked */ }
    return null;
  };
  const full = () => keys().map((k) => read(k.slice(TAB_KEY.length))).filter(Boolean);
  return {
    async all() { return full().map(summary); },
    async full() { return full(); },
    async read(id) { return read(id); },
    async change(id, step) {
      const next = step(read(id));
      if (next) tab.setItem(TAB_KEY + id, JSON.stringify(next));
      return next;
    },
    async remove(ids) { try { ids.forEach((id) => tab.removeItem(TAB_KEY + id)); } catch (_) { /* storage blocked: nothing is there */ } },
  };
}

/** Two stores: `chats` holds the summaries, so the list opens without reading every message; `texts` the messages. */
function devicePlace(factory) {
  let opening = null;
  const open = () => {
    opening ||= new Promise((resolve, reject) => {
      let late = 0;
      let given = false; // given up: a database that opens after all is closed again
      const fail = (error) => { clearTimeout(late); given = true; opening = null; reject(error); };
      late = setTimeout(() => fail(new Error('no answer')), OPEN_MS);
      let request;
      try { request = factory.open(DB, 1); } catch (error) { fail(error); return; }
      request.onupgradeneeded = () => { for (const name of ['chats', 'texts']) request.result.createObjectStore(name, { keyPath: 'id' }); };
      request.onerror = () => fail(request.error);
      request.onsuccess = () => {
        clearTimeout(late);
        const db = request.result;
        if (given) { db.close(); return; }
        db.onclose = () => { opening = null; }; // the browser closed it (site data cleared): open again next time
        db.onversionchange = () => { opening = null; db.close(); };
        resolve(db);
      };
    });
    return opening;
  };
  /** Run `work(chats, texts, give)` in one transaction; resolves with what it gave, once everything is written.
      A mistake of ours while reading is not the browser's refusal: it is marked `ours`, and nothing is written. */
  const step = async (mode, work) => {
    const db = await open();
    return new Promise((resolve, reject) => {
      const transaction = db.transaction(['chats', 'texts'], mode);
      let given = null;
      transaction.oncomplete = () => resolve(given);
      transaction.onabort = () => reject(transaction.error || new Error('aborted'));
      const careful = (f) => (...args) => {
        try { f(...args); } catch (error) { error.ours = true; transaction.abort?.(); reject(error); }
      };
      work(transaction.objectStore('chats'), transaction.objectStore('texts'), (value) => { given = value; }, careful);
    });
  };
  const joined = (chat, text) => readable(chat && text ? { ...chat, messages: text.messages } : null);
  const change = (id, next) => step(next ? 'readwrite' : 'readonly', (chats, texts, give, careful) => {
    chats.get(id).onsuccess = careful(({ target: { result: chat } }) => {
      texts.get(id).onsuccess = careful(({ target: { result: text } }) => {
        const saved = joined(chat, text);
        const wanted = next ? next(saved) : saved;
        give(wanted);
        if (!next || !wanted) return;
        chats.put(summary(wanted));
        texts.put({ id, messages: wanted.messages });
      });
    });
  });
  return {
    change,
    read: (id) => change(id, null),
    all: () => step('readonly', (chats, _, give, careful) => { chats.getAll().onsuccess = careful((e) => give(e.target.result.filter((c) => readable(c && { ...c, messages: [] })))); }),
    full: () => step('readonly', (chats, texts, give, careful) => {
      chats.getAll().onsuccess = careful(({ target: { result: list } }) => {
        texts.getAll().onsuccess = careful((e) => { const said = new Map(e.target.result.filter(Boolean).map((x) => [x.id, x])); give(list.map((c) => joined(c, said.get(c?.id))).filter(Boolean)); });
      });
    }),
    remove: (ids) => step('readwrite', (chats, texts) => ids.forEach((id) => { chats.delete(id); texts.delete(id); })),
  };
}

// ------------------------------------------------------------------ search
/** Every word must start a word in the title or the text ("курс" is not in "конкурс"). Any apostrophe matches any other. */
function wordsOf(query) {
  const literal = (word) => word.replace(/[.*+?^${}()|[\]\\]/g, '\\$&').replace(APOSTROPHES, '[\'’ʼ`]');
  return oneLine(query).split(' ').filter(Boolean).map((word) => new RegExp(String.raw`(?<![\p{L}\p{N}])${literal(word)}`, 'iu'));
}

/** The first place a word is found in a text, with a little around it: {before, match, after}. */
function around(text, word) {
  const found = word.exec(text);
  if (!found) return null;
  const end = found.index + found[0].length;
  let from = Math.max(0, found.index - 28); // a little before the word: on a phone the line is short
  if (from) from = text.indexOf(' ', from) + 1 || from;
  if (from > found.index) from = found.index;
  return { before: (from ? '…' : '') + text.slice(from, found.index), match: found[0], after: cut(text.slice(end), 110) };
}

// ------------------------------------------------------------------ the chats
const blocked = () => { throw new Error('blocked'); };
const isFull = (error) => error?.name === 'QuotaExceededError' || error?.name === 'NS_ERROR_DOM_QUOTA_REACHED';
const reach = (name) => { try { return globalThis[name] ?? null; } catch (_) { return null; } };

/**
 * The saved chats of this browser. A chat is {id, title, named, created, at, own, keyAt, place, messages}; in lists
 * `count` and `answer` (the first one, short) stand for the messages. `own`: held with the visitor's own key, the one
 * saved at `keyAt`. `trouble()` says why a chat could not be kept: '' | 'blocked' | 'full'.
 */
export function openChats({ database = reach('indexedDB'), tab = reach('sessionStorage'), local = reach('localStorage'), Channel = reach('BroadcastChannel'), now = Date.now } = {}) {
  let trouble = '';
  let ownGone = []; // keyAt of every key removed with its chats
  const readOwnGone = () => {
    try {
      const list = JSON.parse(local.getItem(OWN_GONE_KEY) || '[]');
      ownGone = Array.isArray(list) ? list.filter(Number.isFinite) : [];
    } catch (_) { /* storage blocked, or damaged: this page's own list */ }
    return ownGone;
  };
  const memory = memoryPlace();
  const places = { memory, tab: tabPlace(tab, readOwnGone), device: devicePlace(database ?? { open: blocked }) };
  const ORDER = ['memory', 'tab', 'device'];
  // A chat the browser refused to keep lives in memory until a later save works: id → the place it belongs in.
  const homeless = new Map();
  const listeners = new Set();
  const channel = Channel ? new Channel(DB) : null;
  channel?.unref?.(); // Node: an open channel must not keep the process alive
  const tell = (event) => listeners.forEach((listener) => listener(event));
  const announce = (event) => { tell(event); channel?.postMessage(event); };
  const ofKey = (keyAt) => (c) => c.own && c.keyAt === keyAt;
  /** The chats of one key that this page holds outside the device: in memory and in this tab. */
  const ownHere = async (keyAt) => [...await memory.all(), ...await places.tab.all().catch(() => [])].filter(ofKey(keyAt)).map((c) => c.id);
  const forget = (ids) => { ids.forEach((id) => homeless.delete(id)); return Promise.all([memory.remove(ids), places.tab.remove(ids)]); };
  if (channel) {
    channel.onmessage = async ({ data }) => {
      if (data.type === 'removed') await forget(data.own ? [...data.ids, ...await ownHere(data.keyAt)] : data.ids);
      tell({ ...data, remote: true }); // heard from another tab
    };
  }

  /** Ask one place; a place that does not answer holds nothing. Only the browser's refusal means storage is blocked. */
  const ask = async (name, method, ...args) => {
    try { return await places[name][method](...args); } catch (error) { if (name === 'device' && !error?.ours) trouble ||= 'blocked'; return method === 'read' ? null : []; }
  };
  const everywhere = async (method) => (await Promise.all(ORDER.map(async (place) => (await ask(place, method)).map((chat) => ({ ...chat, place }))))).flat()
    .filter((chat, i, list) => !chat.temporary && list.findIndex((c) => c.id === chat.id) === i).sort(newestFirst);
  const find = async (id) => {
    for (const place of ORDER) {
      const chat = await ask(place, 'read', id);
      if (chat) return { ...chat, place };
    }
    return null;
  };

  /** Make room by deleting the oldest tenth of the chats in a place. Never the one being written. */
  async function dropOldest(place, id) {
    const list = (await ask(place, 'all')).filter((c) => c.id !== id).sort(newestFirst);
    const ids = list.slice(-Math.ceil(list.length / 10)).map((c) => c.id);
    if (!list.length) return false;
    await places[place].remove(ids);
    announce({ type: 'removed', ids, toMakeRoom: true });
    return true;
  }

  /**
   * Change a chat where it is kept. Full: the oldest make room, a few times. Still refused: it lives in this page
   * until a later save works, and its old chats make room for it then: the newest is never the one that is lost.
   */
  async function change(place, id, step) {
    for (let round = 0; ; round += 1) {
      try {
        const chat = await places[place].change(id, step);
        if (place !== 'memory') { trouble = ''; homeless.delete(id); memory.kept.delete(id); }
        return chat && { ...chat, place };
      } catch (error) {
        trouble = isFull(error) ? 'full' : 'blocked';
        if (trouble === 'full' && round < ROOM_ROUNDS && await dropOldest(place, id).catch(() => false)) continue;
        const chat = step(memory.kept.get(id) ?? await ask(place, 'read', id));
        if (chat) { memory.kept.set(id, chat); homeless.set(id, place); }
        return chat && { ...chat, place: 'memory' };
      }
    }
  }

  /** `retry`: a chat that lives in this page only tries its own place again (a question, a finished answer, a name). */
  async function edit(id, step, { retry = true } = {}) {
    const saved = await find(id);
    if (!saved) return null;
    const home = saved.place === 'memory' && retry ? homeless.get(id) : '';
    const chat = home
      ? await change(home, id, () => step(memory.kept.get(id)))
      : await change(saved.place, id, (current) => current && step(current));
    if (chat && !chat.temporary) announce({ type: 'changed', ids: [id] });
    return chat;
  }

  /**
   * Delete `ids` everywhere and tell every tab, with `event`. When the browser refuses, the chats still there are
   * told as changed, never as gone: no tab blanks a chat that is kept. False: the browser refused.
   */
  async function drop(ids, event) {
    ids.forEach((id) => homeless.delete(id));
    const gone = await Promise.all(ORDER.map((place) => places[place].remove(ids).then(() => true, () => place !== 'device' || !database)));
    if (gone.every(Boolean)) { announce(event); return true; }
    const left = new Set((await everywhere('all')).map((c) => c.id));
    const removed = ids.filter((id) => !left.has(id));
    if (removed.length) announce({ type: 'removed', ids: removed });
    announce({ type: 'changed', ids: ids.filter((id) => left.has(id)) });
    return false;
  }

  const chats = {
    trouble: () => trouble,

    /** Every saved chat, newest first, without its messages. */
    list: () => everywhere('all'),

    /** One chat with its messages, or null: never saved here, or deleted. */
    get: async (id) => (isId(id) ? find(id) : null),

    /**
     * Save a new chat with its first messages. `keep`: 'device', 'tab', or 'none' for a temporary chat, which is in no
     * list and ends with the page. `own` with `keyAt`: held with the visitor's key saved at that moment.
     */
    async start(messages, { own = false, keyAt = 0, keep = 'device' } = {}) {
      const said = tidyAll(messages);
      const at = now();
      const fresh = {
        id: newId(), title: titleFrom(said[0]?.content), named: false, created: at, at, own, ...(own ? { keyAt: Number(keyAt) || 0 } : {}),
        messages: said, ...(keep === 'none' ? { temporary: true } : {}),
      };
      const chat = await change(keep === 'none' ? 'memory' : keep, fresh.id, () => fresh);
      if (!fresh.temporary) announce({ type: 'changed', ids: [fresh.id] });
      return chat;
    },

    /**
     * Add messages at the end; with `from`, in place of that message and everything after it (edit, ask again).
     * Null: the chat, or that message, is no longer there.
     */
    add(id, messages, { from = '' } = {}) {
      const said = tidyAll(messages);
      const at = now();
      return edit(id, (chat) => {
        const end = from ? chat.messages.findIndex((m) => m.id === from) : chat.messages.length;
        if (end < 0) return null;
        const title = end || chat.named ? chat.title : titleFrom(said[0]?.content);
        return { ...chat, title, at, messages: [...chat.messages.slice(0, end), ...said] };
      });
    },

    /** Fill in one message: an answer as it is written, and when it is done ({pending: false, sources, …}). */
    fill(id, messageId, fields) {
      const at = now();
      return edit(id, (chat) => (chat.messages.some((m) => m.id === messageId)
        ? { ...chat, at, messages: chat.messages.map((m) => (m.id === messageId ? tidyMessage({ ...m, ...fields, id: m.id, role: m.role }) : m)) }
        : null), { retry: fields?.pending === false });
    },

    /** Rename a chat. An empty name brings back the first question. */
    rename(id, name) {
      const title = cut(oneLine(name), 2 * TITLE_CHARS);
      return edit(id, (chat) => ({ ...chat, named: Boolean(title), title: title || titleFrom(chat.messages[0]?.content) }));
    },

    /** Chats with every word of the query in the title or the text, newest first, each with the place it was found. */
    async search(query) {
      const words = wordsOf(query);
      if (!words.length) return chats.list();
      const found = [];
      for (const chat of await everywhere('full')) {
        const text = chat.messages.map((m) => plain(m.content)).join(' · ');
        if (!words.every((w) => w.test(chat.title) || w.test(text))) continue;
        // The line under the title shows the word in an answer when it is in one: the question is the title already.
        const answers = chat.messages.filter((m) => m.role === 'assistant').map((m) => plain(m.content)).join(' · ');
        const inAnswer = words.find((w) => w.test(answers));
        const elsewhere = words.find((w) => !w.test(chat.title) && w.test(text)); // in a later question
        found.push({ ...summary(chat), hit: inAnswer ? around(answers, inAnswer) : elsewhere ? around(text, elsewhere) : null, inTitle: around(chat.title, words.find((w) => w.test(chat.title)) ?? /$^/) });
      }
      return found;
    },

    /** Delete chats, in every open tab. False: the browser refused, and they are still there. */
    async remove(...ids) {
      return drop(ids, { type: 'removed', ids });
    },

    /**
     * The key saved at `keyAt` was removed with its chats: delete them, here, on the device and in every other tab,
     * also in one that is asleep (it drops them when it wakes). Chats of other keys stay. False: the browser refused.
     */
    async removeOwn(keyAt) {
      const list = [...readOwnGone().filter((at) => at !== keyAt), keyAt].slice(-OWN_GONE_MAX);
      ownGone = list;
      try { local.setItem(OWN_GONE_KEY, JSON.stringify(list)); } catch (_) { /* storage blocked: no other tab keeps chats */ }
      const ids = [...new Set([...(await everywhere('all')).filter(ofKey(keyAt)).map((c) => c.id), ...await ownHere(keyAt)])];
      return drop(ids, { type: 'removed', ids, own: true, keyAt });
    },

    /**
     * "Remember on this device" was switched for the key saved at `keyAt`: its chats follow it, also one kept in the
     * page for now (it is written where the key is). False: one could not move and stays where it was, whole.
     */
    async moveOwn(keep, keyAt) {
      let moved = true;
      for (const { id, place } of (await everywhere('all')).filter(ofKey(keyAt))) {
        if (place === 'memory') { if (homeless.has(id)) homeless.set(id, keep); continue; }
        if (place === keep) continue;
        try {
          const chat = await places[place].read(id);
          if (chat) await places[keep].change(id, () => chat);
          await places[place].remove([id]);
        } catch (_) { trouble ||= 'blocked'; moved = false; }
      }
      announce({ type: 'changed', ids: [] });
      return moved;
    },

    /**
     * Carry over the one conversation this tab had before chats were saved. What was said with the visitor's own key
     * becomes its own chat, kept where `own` says with the key saved at `keyAt`, or dropped when there is no key (own: null).
     */
    async adopt({ own = null, keyAt = 0 } = {}) {
      let old = [];
      try { old = JSON.parse(tab.getItem(OLD_KEY) || '[]'); } catch (_) { /* damaged, or storage blocked */ }
      const saved = [];
      for (const [mine, keep] of [[false, 'device'], [true, own]]) {
        const said = (Array.isArray(old) ? old : []).filter((m) => m && Boolean(m.own) === mine);
        while (said.length && said[0].role !== 'user') said.shift();
        if (said.length && keep) saved.push(await chats.start(said, { own: mine, keyAt, keep }));
      }
      if (saved.every((chat) => chat.place !== 'memory')) try { tab.removeItem(OLD_KEY); } catch (_) { /* storage blocked */ }
      return saved;
    },

    /** Call `listener({type: 'changed' | 'removed', ids, own, keyAt, toMakeRoom, remote})` after a change here or in another tab. */
    onChange(listener) { listeners.add(listener); return () => listeners.delete(listener); },

    close() { channel?.close(); listeners.clear(); },
  };
  return chats;
}
