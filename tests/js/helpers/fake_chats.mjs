// A browser, as far as saved chats need one: storage that can be blocked or full, enough of IndexedDB, and
// channels between tabs. Used by the saved-chats tests and by the copilot's.
import assert from 'node:assert/strict';

/** `blocked` can be switched on later. */
export function storage({ blocked = false, room = Infinity } = {}) {
  const map = new Map();
  const allow = () => { if (store.blocked) throw new Error('SecurityError'); };
  const store = {
    blocked,
    map,
    get length() { allow(); return map.size; },
    key: (i) => [...map.keys()][i] ?? null,
    getItem: (k) => { allow(); return map.get(k) ?? null; },
    setItem(k, v) {
      allow();
      const used = [...map].reduce((n, [key, value]) => n + (key === k ? 0 : value.length), 0);
      if (used + v.length > room) throw Object.assign(new Error('full'), { name: 'QuotaExceededError' });
      map.set(k, String(v));
    },
    removeItem: (k) => { allow(); map.delete(k); },
  };
  return store;
}

/**
 * Enough of IndexedDB: two stores, one transaction at a time, all of it written or nothing. `refuse.on`: every write
 * is refused, as by a browser that lets a site read but no longer write.
 */
export function database({ room = Infinity, refuse = null } = {}) {
  let stores = null;
  let queue = Promise.resolve();
  const size = () => Object.values(stores).reduce((n, s) => n + JSON.stringify([...s.values()]).length, 0);
  const db = {
    close() {},
    createObjectStore: (name) => { stores = { ...stores, [name]: new Map() }; },
    transaction(names, mode) {
      const transaction = { error: null };
      const waiting = [];
      const request = (work) => { const r = {}; waiting.push(() => { r.result = work(); r.onsuccess?.({ target: r }); }); return r; };
      const copy = (v) => structuredClone(v);
      transaction.objectStore = (name) => ({
        get: (id) => request(() => copy(stores[name].get(id))),
        getAll: () => request(() => [...stores[name].values()].map(copy)),
        put: (v) => { assert.equal(mode, 'readwrite'); return request(() => { stores[name].set(v.id, copy(v)); }); },
        delete: (id) => request(() => { stores[name].delete(id); }),
        clear: () => request(() => stores[name].clear()),
      });
      queue = queue.then(async () => {
        await null;
        if (mode === 'readwrite' && refuse?.on) {
          transaction.error = Object.assign(new Error('refused'), { name: 'UnknownError' });
          transaction.onabort();
          return;
        }
        const before = Object.fromEntries(Object.entries(stores).map(([k, v]) => [k, new Map(v)]));
        while (waiting.length) { waiting.shift()(); await null; }
        if (mode === 'readwrite' && size() > room && size() > JSON.stringify(Object.values(before).map((m) => [...m.values()])).length) {
          stores = before;
          transaction.error = Object.assign(new Error('full'), { name: 'QuotaExceededError' });
          transaction.onabort();
        } else transaction.oncomplete();
      });
      return transaction;
    },
  };
  return {
    get stores() { return stores; },
    open() {
      const request = { result: db };
      setTimeout(() => { if (!stores) request.onupgradeneeded(); request.onsuccess(); }, 0);
      return request;
    },
  };
}

/** Channels of one browser: a message reaches every tab but its sender, unless that tab is asleep. */
export function channels() {
  const open = new Set();
  return class {
    static open = open;
    constructor() { open.add(this); }
    postMessage(data) { for (const c of open) if (c !== this && !c.asleep) c.onmessage({ data }); }
    close() { open.delete(this); }
  };
}

export function browser(options = {}, openChats = null) {
  const shared = { database: database(options), local: storage(options), Channel: channels() };
  let time = Date.UTC(2026, 11, 25, 12);
  const openTab = (extra = {}) => openChats({ ...shared, tab: storage(options), now: () => (time += 1000), ...extra });
  return { ...shared, openTab };
}

