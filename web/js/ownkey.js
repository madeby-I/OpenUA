// A visitor's own key for the copilot: which service it belongs to, the model, and where it is kept.
// The key lives in this browser only: in this tab (sessionStorage), or on this device (localStorage) when
// the visitor ticks "Remember". It is read here and handed to ownkey/providers.js, nowhere else: never to
// our server, an address, a message on screen, an error, the model or the saved conversation.
// Everything heavier (the form, the services, the tools) is in web/js/ownkey/ and loads when it is needed.

const STORE_KEY = 'openua.ownkey';
// When a key was last removed (a time, nothing else), kept on the device. A key saved before it is not used again and
// is wiped by whichever tab still holds it: a duplicated tab, one that was asleep, one reopened after closing.
const REMOVED_KEY = 'openua.ownkey.removed';
const CHANGED = 'openua:ownkey';
const MAX_MODELS = 600;
// A key is one word of printable ASCII, without quotes, ":" or an inner "=": those belong to a line it was copied from.
const KEY = /^(?=.{10,400}$)[\x21-\x7e]+$/;
const NOT_IN_A_KEY = /["'`:]|=(?!=*$)/;
// What looks like somebody's key in a text: never sent on, shown or saved (the testers' script has the same rule).
// "AIza" and "AQ." are Google's older and newer keys. A key may follow anything but a letter ("_", "-", a digit, a
// line's "KEY="), and an escaped character of an address (%3d or %3D is "="); after a letter it is part of a word.
const KEY_IN_TEXT = /(?:(?<![A-Za-z])|(?<=%[\dA-Fa-f]{2}))(?:sk-[\w-]{16,}|AIza[\w-]{16,}|AQ\.[\w.-]{16,})/g;

/** The services a key can belong to. `company` receives the key; `page` is where a visitor makes one. */
export const SERVICES = Object.freeze({
  anthropic: { name: 'Claude', company: 'Anthropic', page: 'https://platform.claude.com/keys/api-keys' },
  openai: { name: 'OpenAI', company: 'OpenAI', page: 'https://platform.openai.com/api-keys' },
  google: { name: 'Gemini', company: 'Google', page: 'https://aistudio.google.com/apikey' },
  openrouter: { name: 'OpenRouter', company: 'OpenRouter', page: 'https://openrouter.ai/settings/keys' },
});

let memory = null; // used only when the browser blocks storage: the key then lasts until the page closes

const stores = () => {
  try { return [globalThis.sessionStorage, globalThis.localStorage]; } catch (_) { return []; }
};

/** True when the text can be a key at all (checked before any request is made). */
export const looksLikeKey = (text) => KEY.test(text) && !NOT_IN_A_KEY.test(text);

/** The key in what was pasted: without spaces around it, quotes, or the `NAME=` or `NAME:` of a settings line. */
export const tidyKey = (text) => text.trim().replace(/^(?:export\s+)?[A-Za-z_]\w*\s*[=:]\s*(?=[^=\s])/, '').replace(/^(["'`])(.*)\1$/, '$2').trim();

/** A text without the saved key, and without anything else that looks like one. */
export function withoutKeys(text) {
  const own = readKey();
  return (own ? text.replaceAll(own.key, '…') : text).replace(KEY_IN_TEXT, '…');
}

const MARKS = [['sk-ant-', 'anthropic'], ['sk-or-', 'openrouter'], ['sk-proj-', 'openai'], ['sk-svcacct-', 'openai'], ['AIza', 'google'], ['AQ.', 'google']];

/** The service a key names by its first letters, or '' when they do not say: many companies' keys begin with "sk-". */
export const serviceOf = (key) => MARKS.find(([mark]) => key.startsWith(mark))?.[1] || '';

/**
 * May this key go to this service? A marked key only to its own. One without a mark only where the visitor chose
 * the service themselves (`chosen`), and only to the two that also have such keys: OpenAI ("sk-…") and Google.
 */
export function belongsTo(key, service, chosen) {
  const named = serviceOf(key);
  if (named) return named === service;
  return chosen === service && service === (key.startsWith('sk-') ? 'openai' : 'google');
}

function parse(raw) {
  try {
    const { service, key, model, models, at, saved } = JSON.parse(raw);
    if (!Object.hasOwn(SERVICES, service) || typeof key !== 'string' || !looksLikeKey(key)) return null;
    const list = (Array.isArray(models) ? models : []).filter((m) => m && typeof m.id === 'string' && typeof m.name === 'string');
    if (!list.length) return null;
    return { service, key, models: list, model: list.some((m) => m.id === model) ? model : list[0].id, at: Number(at) || 0, saved: Number(saved) || 0 };
  } catch (_) {
    return null;
  }
}

const forget = (store) => { try { store?.removeItem(STORE_KEY); } catch (_) { /* storage blocked */ } };

function removedAt() {
  try { return Number(stores()[1].getItem(REMOVED_KEY)) || 0; } catch (_) { return 0; }
}
const wasRemoved = (record) => { const at = removedAt(); return at > 0 && record.saved <= at; };

function read(store) {
  let found = null;
  try { found = parse(store.getItem(STORE_KEY)); } catch (_) { /* storage blocked */ }
  if (!found || !wasRemoved(found)) return found;
  forget(store);
  return null;
}

/** The saved {service, key, model, models, at}, or null. This tab's key goes before the device's. */
export function readKey() {
  if (memory && wasRemoved(memory)) memory = null;
  if (memory) return memory;
  for (const store of stores()) {
    const found = read(store);
    if (found) return found;
  }
  return null;
}

export const hasOwnKey = () => readKey() !== null;

/** Is the key kept on this device, or only until this tab closes? */
export function isRemembered() {
  const [tab, device] = stores();
  return Boolean(device && !memory && !read(tab) && read(device));
}

function clear() {
  memory = null;
  stores().forEach(forget);
}

/**
 * Put a record in one store, in one step: another tab must never see a moment without a key.
 * When the store refuses it (full, blocked), the key lives in memory, and the older one there is not used again.
 */
function put(record, remember) {
  const [tab, device] = stores();
  const store = remember ? device : tab;
  const kept = { ...record, models: record.models.slice(0, MAX_MODELS) };
  memory = null;
  try { store.setItem(STORE_KEY, JSON.stringify(kept)); } catch (_) { memory = kept; forget(store); }
}

/** Put a record in one store and take this tab's key out of the other. A key only another tab remembered stays. */
function move(record, remember) {
  const [tab, device] = stores();
  const remembered = isRemembered();
  put(record, remember);
  if (remember) forget(tab);
  else if (remembered) forget(device);
}

/** Keep a key. `remember` false = this tab only. */
export function saveKey({ service, key, model, models }, remember = false) {
  // After the last removal and the key before, also when the clock was set back: each key has its own moment, and
  // the chats asked with it are known by it (chats.js keyAt).
  const saved = Math.max(Date.now(), removedAt() + 1, (readKey()?.saved || 0) + 1);
  move({ service, key, model, models, at: Date.now(), saved }, remember);
  announce();
}

/** Forget the key, its model and the model list: in this tab, on this device, and in every other tab that has one. */
export function removeKey() {
  const at = Math.max(Date.now(), readKey()?.saved || 0);
  try { stores()[1].setItem(REMOVED_KEY, String(at)); } catch (_) { /* storage blocked: then no other tab has a key */ }
  clear();
  announce();
}

/** Move the saved key between "this tab" and "this device". */
export function setRemembered(remember) {
  const record = readKey();
  if (record) move(record, remember);
}

/** Change the model, or refresh the list of models, without touching where the key is kept. */
export function updateKey(changes) {
  const record = readKey();
  if (record) put({ ...record, ...changes }, isRemembered());
}

/** The name of a model as the service lists it (its id when it has none). */
export const modelName = (record) => record.models.find((m) => m.id === record.model)?.name || record.model;

/** <html data-ou-key> says only that a key is in use: the header's Ask button and the testers' script read it. */
export function markPage() {
  const root = globalThis.document?.documentElement;
  if (!root?.dataset) return;
  if (hasOwnKey()) root.dataset.ouKey = '1'; else delete root.dataset.ouKey;
}

function announce() {
  markPage();
  globalThis.document?.dispatchEvent?.(new Event(CHANGED));
}

/** Call `listener` when a key is saved or removed, here or in another tab. */
export function onKeyChange(listener) {
  document.addEventListener(CHANGED, listener);
  window.addEventListener('storage', (event) => {
    if (![STORE_KEY, REMOVED_KEY, null].includes(event.key)) return;
    // A removal elsewhere is news only to a tab that had a key: any other keeps what is typed in it.
    const had = document.documentElement.dataset.ouKey;
    markPage();
    if (event.key !== REMOVED_KEY || (had && !hasOwnKey())) listener();
  });
}

markPage();
