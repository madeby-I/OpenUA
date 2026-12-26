// Open pages stay fresh: every two minutes while the tab is visible, and on coming back to it, ask the
// server whether the page's data changed (an unchanged answer is an empty 304) and, only then, let the
// page redraw itself in place. Relative times ("4 хв тому") tick on every round either way.
import { changed, forget } from './api.js';
import { checkedText } from './dates.js';
import { ago } from './format.js';
import { freshness, freshText, lastCheck } from './fresh.js';
import { $$ } from './ui.js';

const POLL_MS = 120_000;
const subscribers = new Map(); // name -> {paths, refresh}
let timer = null;
let running = false;

/** Re-run `refresh` whenever one of `paths` changes. A name replaces its previous subscription. */
export function watch(name, paths, refresh) {
  subscribers.set(name, { paths, refresh });
}

export function unwatch(name) {
  subscribers.delete(name);
}

/** Times written as data-ago / data-check / data-fresh keep counting without a redraw. */
export function tickClocks(root = document) {
  $$('[data-check]', root).forEach((el) => {
    el.dataset.at = lastCheck(el.dataset.check, el.dataset.at) || '';
    el.textContent = checkedText(el.dataset.at);
  });
  $$('[data-ago]', root).forEach((el) => { el.textContent = ago(el.dataset.ago); });
  $$('[data-fresh]', root).forEach((el) => {
    el.textContent = freshText(freshness({ dataAt: el.dataset.at || null, reportedAt: el.dataset.reported || null }));
  });
}

/** Ask for everything the open page shows and redraw what changed. True when something did. */
export async function round() {
  if (running || document.hidden) return false;
  running = true;
  let news = false;
  try {
    const watching = [...subscribers.values()];
    const paths = [...new Set(watching.flatMap((s) => s.paths))];
    const fresh = new Set();
    await Promise.all(paths.map(async (path) => {
      try {
        if (await changed(path)) fresh.add(path);
      } catch (_) { /* offline or a hiccup: try again next round */ }
    }));
    news = fresh.size > 0;
    for (const subscriber of watching) {
      // Skip anyone who left (a new page) while we were asking.
      if (![...subscribers.values()].includes(subscriber)) continue;
      const mine = subscriber.paths.filter((p) => fresh.has(p));
      if (!mine.length) continue;
      try {
        await subscriber.refresh();
      } catch (error) {
        mine.forEach(forget); // so the next round sees the new data as new and redraws again
        console.error('page refresh failed:', error);
      }
    }
    tickClocks();
  } finally {
    running = false;
  }
  return news;
}

function schedule() {
  clearTimeout(timer);
  timer = setTimeout(() => { round().catch(() => {}).finally(schedule); }, POLL_MS);
}

export function startLive() {
  schedule();
  document.addEventListener('visibilitychange', () => {
    if (document.hidden) return;
    round().catch(() => {}).finally(schedule); // back on the tab: check now, then every two minutes again
  });
}
