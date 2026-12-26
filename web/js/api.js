// Thin fetch helpers with a short client cache for GETs.
const cache = new Map(); // path -> {at, data, tag}
const CACHE_MS = 30_000;

const AGAIN_MS = 4_000;

async function read(path, init) {
  const response = await fetch(path, { ...init, headers: { Accept: 'application/json' } });
  if (!response.ok) {
    const error = new Error(`HTTP ${response.status}`);
    error.status = response.status;
    throw error;
  }
  return { response, text: await response.text() };
}

/** One lost request must not leave the page blank: no answer in AGAIN_MS asks again, and the first answer wins. */
async function readTwice(path, init) {
  let timer;
  const again = new Promise((resolve, reject) => {
    timer = setTimeout(() => read(path, { ...init, cache: 'no-store' }).then(resolve, reject), AGAIN_MS);
  });
  try { return await Promise.race([read(path, init), again]); } finally { clearTimeout(timer); }
}

async function load(path, init = {}) {
  const { response, text } = await readTwice(path, init);
  // The server's ETag when it sends one; otherwise the text itself tells versions apart.
  const entry = { at: Date.now(), data: JSON.parse(text), tag: response.headers.get('ETag') || text };
  cache.set(path, entry);
  return entry;
}

export async function get(path, { fresh = false } = {}) {
  const hit = cache.get(path);
  if (!fresh && hit && Date.now() - hit.at < CACHE_MS) return hit.data;
  return (await load(path)).data;
}

/**
 * Ask the server whether `path` changed since this page read it. The browser revalidates with
 * If-None-Match, so an unchanged answer is an empty 304. True when the data is new (cache updated).
 */
export async function changed(path) {
  const before = cache.get(path);
  const after = await load(path, { cache: 'no-cache' });
  return !before || before.tag !== after.tag;
}

/** Drop what this page holds for `path`, so the next changed() reports it as new. */
export function forget(path) {
  cache.delete(path);
}

export async function post(path, body) {
  const response = await fetch(path, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body || {}) });
  let data = null;
  try { data = await response.json(); } catch (_) { /* empty body */ }
  if (!response.ok) {
    const error = new Error((data && data.detail) || `HTTP ${response.status}`);
    error.status = response.status;
    throw error;
  }
  return data;
}
