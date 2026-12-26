// Anonymous daily page loads for public guests (public mode only). Guests are not tracked: nothing is
// sent from the browser for this and nothing is stored on it. The Worker counts the reads a page makes
// anyway (the home page, a topic, a page, a source) as one total per page per Kyiv day: table
// page_loads (day, page, loads), no ids, no IPs, no times. Counts pile up in the isolate's memory and
// are written in batches (one upsert per page), so a busy minute costs a few D1 writes, not hundreds,
// within a daily budget per isolate; an isolate that is shut down loses its last unwritten minute
// (the totals are approximate).

import { kyivDay } from './kyiv.js';

const ID = '[a-z0-9][a-z0-9-]{0,120}';
const PAGE_READS = [
  [new RegExp(`^/api/views/(${ID})$`), 'v'],
  [new RegExp(`^/api/hubs/(${ID})$`), 't'],
  [new RegExp(`^/api/sources/(${ID})$`), 's'],
];
const FLUSH_MS = 60_000;
const MAX_PENDING = 500; // loads held in memory before an early write
const MAX_ROWS_PER_FLUSH = 25; // D1 statements per batch; the rest waits for the next flush
// Rows one isolate may write per Kyiv day: a scraper walking every page cannot spend the account's
// D1 writes (shared with other projects); past it, that isolate's counts are dropped for the day.
const MAX_ROWS_PER_DAY = 1_000;
const BOTS = /bot|crawl|spider|slurp|preview|facebookexternalhit|embedly|headless|lighthouse/i;

/** The portal route behind a read (the analytics ROUTE shape), or null when it is not a page load. */
export function pageOf(pathname) {
  if (pathname === '/' || pathname === '/index.html') return '/';
  for (const [pattern, prefix] of PAGE_READS) {
    const match = pathname.match(pattern);
    if (match) return `/${prefix}/${match[1]}`;
  }
  return null;
}

/** A person opening the page: not a background refresh (fetch cache 'no-cache'), not HEAD, not a bot. */
function isLoad(request) {
  if (request.method !== 'GET') return false;
  if (/max-age=0|no-cache/i.test(request.headers.get('Cache-Control') || '')) return false;
  return !BOTS.test(request.headers.get('User-Agent') || '');
}

const UPSERT = `INSERT INTO page_loads (day, page, loads) VALUES (?, ?, ?)
  ON CONFLICT(day, page) DO UPDATE SET loads = loads + excluded.loads`;

export class LoadCounter {
  constructor({ flushMs = FLUSH_MS, maxPending = MAX_PENDING, maxRowsPerDay = MAX_ROWS_PER_DAY } = {}) {
    this.flushMs = flushMs;
    this.maxPending = maxPending;
    this.maxRowsPerDay = maxRowsPerDay;
    this.pending = new Map(); // "day page" -> loads
    this.size = 0;
    this.lastFlush = 0;
    this.written = { day: '', rows: 0 }; // rows written today by this isolate
  }

  /** Count one load of `page`; writes in the background when the batch is due. */
  add(env, ctx, request, page, now = Date.now()) {
    if (!env.DB || !page || !isLoad(request)) return;
    const day = kyivDay(now);
    if (this.written.day !== day) this.written = { day, rows: 0 };
    if (this.written.rows >= this.maxRowsPerDay) return;
    const key = `${day} ${page}`;
    this.pending.set(key, (this.pending.get(key) || 0) + 1);
    this.size += 1;
    if (now - this.lastFlush >= this.flushMs || this.size >= this.maxPending) {
      this.lastFlush = now;
      ctx.waitUntil(this.flush(env));
    }
  }

  /** Write what is pending (one upsert per page and day). Never throws: counting must not break a page. */
  async flush(env) {
    const room = Math.max(0, this.maxRowsPerDay - this.written.rows);
    const entries = [...this.pending].slice(0, Math.min(MAX_ROWS_PER_FLUSH, room));
    if (!entries.length || !env.DB) return;
    this.written = { ...this.written, rows: this.written.rows + entries.length };
    for (const [key] of entries) this.pending.delete(key);
    this.size = [...this.pending.values()].reduce((n, v) => n + v, 0);
    try {
      await env.DB.batch(entries.map(([key, n]) => {
        const [day, page] = key.split(' ');
        return env.DB.prepare(UPSERT).bind(day, page, n);
      }));
    } catch (error) {
      console.error('page counts not written:', error?.message || String(error));
    }
  }
}

/** The Worker's counter (one per isolate). */
export const loads = new LoadCounter();
