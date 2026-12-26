// How fresh the numbers on screen are, in words. Every time comes from the data itself (when a source
// was last checked, when the engine last reported), never from when the page was loaded.
import { ago, formatDateTime, toDate } from './format.js';
import { t } from './i18n.js';

export const ENGINE_SILENT_MS = 3 * 3600_000; // after this, say "data as of …" instead of "N min ago"
const BEHIND_FACTOR = 3; // a source this many refresh intervals late shows its own date
const BEHIND_SLACK_MS = 3600_000;

let demo = false; // the bundled sample: a page without data is not an outage there

export function setDemo(on) {
  demo = Boolean(on);
}

/** What a block without data says. */
export function missingText() {
  return t(demo ? 'not_in_demo' : 'unavailable');
}

/** Titles of the blocks the demo does not carry: one line names them, instead of an empty box for each. */
export function leftOut(blocks) {
  return demo ? blocks.filter((b) => b.unavailable) : [];
}

const timeOf = (value) => toDate(value)?.getTime() ?? null;

// When each source was last checked, from /api/checks. That list is sent every few minutes, a page only when
// its figures change, so the check times inside a page are a floor.
let checks = {};

export function setChecks(map) {
  checks = map || {};
}

const TYPICAL_WINDOW_MS = 24 * 3600_000; // a source without a good check for a day is off or failing, not late

let typical = { map: null, at: null }; // the pulse asks every second; the answer changes only with the list

/** When the typical working source was last checked: the middle of the checks made within a day of the newest
    one. Sources switched off or failing for good fall out of that day, and a few late ones never move the middle.
    When most sources fall out of it, the stall itself is older than a day: then the middle of all of them. */
export function typicalCheck(map = checks) {
  if (map !== typical.map) typical = { map, at: middleCheck(map) };
  return typical.at;
}

function middleCheck(map) {
  const times = Object.values(map || {}).map((at) => [at, timeOf(at)]).filter(([, time]) => time != null);
  if (!times.length) return null;
  const newest = Math.max(...times.map(([, time]) => time));
  const day = times.filter(([, time]) => newest - time <= TYPICAL_WINDOW_MS);
  const working = (day.length * 2 >= times.length ? day : times).sort((a, b) => b[1] - a[1]);
  return working[Math.floor((working.length - 1) / 2)][0];
}

/** The last check of a source: the later of what the page says and what the checks list says. */
export function lastCheck(id, at = null) {
  return latest([at, id ? checks[id] : null]);
}

/** The latest of some timestamps (unparseable ones ignored), or null. */
export function latest(values) {
  let best = null;
  let bestTime = -Infinity;
  for (const value of values || []) {
    const time = timeOf(value);
    if (time != null && time > bestTime) [best, bestTime] = [value, time];
  }
  return best;
}

/** When the engine last reported: the live copy's heartbeat, an old static snapshot, or null (local). */
export function reportedAt(stats) {
  return stats?.live?.reported_at || stats?.snapshot_at || null;
}

/** {kind: 'ago' | 'asof' | 'none', at}: how to describe data last checked at `dataAt`. */
export function freshness({ dataAt = null, reportedAt: reported = null, now = Date.now() } = {}) {
  const reportedTime = timeOf(reported);
  if (reportedTime != null && now - reportedTime > ENGINE_SILENT_MS) return { kind: 'asof', at: dataAt || reported };
  if (timeOf(dataAt) != null) return { kind: 'ago', at: dataAt };
  if (reportedTime != null) return { kind: 'ago', at: reported };
  return { kind: 'none', at: null };
}

/** "Оновлено 4 хв тому" / "Дані на 24 грудня, 18:05" / ''. */
export function freshText(line, now = Date.now()) {
  if (line.kind === 'ago') return `${t('updated_ago')} ${ago(line.at, now)}`;
  if (line.kind === 'asof') return `${t('data_as_of')} ${formatDateTime(line.at)}`;
  return '';
}

/** Is the source behind a number far later than its own refresh interval (so show its date)? */
export function isBehind(behind, now = Date.now()) {
  const time = timeOf(lastCheck(behind?.id, behind?.updated));
  if (time == null || !behind.every) return false;
  return now - time > BEHIND_FACTOR * behind.every * 1000 + BEHIND_SLACK_MS;
}

/** Topics with a number to show, leaving out one that repeats another topic's (same value, same date). */
export function distinctNumbers(hubs) {
  const seen = new Set();
  return hubs.filter(({ headline }) => {
    if (headline?.value == null) return false;
    const key = `${headline.value}|${headline.as_of?.value ?? ''}`;
    if (seen.has(key)) return false;
    seen.add(key);
    return true;
  });
}
