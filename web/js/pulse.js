// The pulse: a countdown to the next round of checks. The engine keeps its rounds to the clock (:00, :15, …;
// openua/checks.py) and updates this copy just before each one ends, so at zero there is new data to load.
// No countdown without a promise behind it: an install that checks at each source's own interval, the demo
// and an engine that went silent show none. When the checks fall behind, the page says so instead, and its
// headline drops the 15-minute promise with it, and so does the tab title on the home page (other pages are titled
// by their own heading: title.js).
import { ago, esc, toDate } from './format.js';
import { ENGINE_SILENT_MS, reportedAt, typicalCheck } from './fresh.js';
import { t } from './i18n.js';
import { homeTitle } from './title.js';

const ARRIVING_MS = 90_000; // how long "arriving" may show when the new round is late
const LANDING_MS = 3_000; // and how long it shows at least, so the moment can be seen
const ASK_AGAIN_MS = 10_000;
const LAST_PUSH_MS = 150_000; // the push that carries a round starts this long before it ends, at most
const SILENT_ROUNDS = 3; // rounds without a word from the engine before the countdown stops
const LATE_ROUNDS = 2; // the typical check may be this many rounds old before the numbers count as late
const AWAY_MS = 30_000; // no tick for this long: the tab was hidden or the computer slept
const RETURN_MS = 20_000; // after that, time to ask for news before judging by the old answer

let stats = null; // the last answer of /api/stats

export function setPulse(latest) {
  stats = latest;
}

/** Seconds of a round from /api/stats, or 0 when there is nothing to count down to. */
export function roundOf(answer, now = Date.now()) {
  const round = answer && !answer.demo ? Number(answer.round_seconds) || 0 : 0;
  const reported = toDate(reportedAt(answer))?.getTime();
  const silent = reported != null && now - reported > Math.min(ENGINE_SILENT_MS, SILENT_ROUNDS * round * 1000);
  return silent ? 0 : round;
}

/** When the typical working source was last checked (fresh.typicalCheck; the newest check without the list),
    if that is more than two rounds ago; null while the rounds keep coming. */
export function lateSince(answer, now = Date.now(), checks = undefined) {
  const round = answer && !answer.demo ? Number(answer.round_seconds) || 0 : 0;
  const since = typicalCheck(checks) || answer?.updated;
  const time = toDate(since)?.getTime();
  return round && time != null && now - time > LATE_ROUNDS * round * 1000 ? since : null;
}

export const hasPulse = () => roundOf(stats) > 0 && !lateSince(stats);

/** The first page's headline: the 15-minute promise only while it is kept. */
export const promiseText = () => t(hasPulse() ? 'home_title' : 'home_title_plain');
// The home page is #/ (or no hash): only there does the tab title carry the promise.
const onHome = () => typeof location !== 'undefined' && /^(#\/?)?$/.test(location.hash);

/** Has the data of the round that ended at `beat` come? (A local install is its own engine: always.) */
export function hasLanded(answer, beat) {
  const reported = toDate(reportedAt(answer))?.getTime();
  return reported == null || reported >= beat - LAST_PUSH_MS;
}

/** {left, beat}: seconds to the end of the round `now` is in, and the moment that round began. */
export function beatAt(now, round) {
  const length = round * 1000;
  const beat = Math.floor(now / length) * length;
  return { left: Math.ceil((beat + length - now) / 1000), beat };
}

export const clockText = (seconds) => `${String(Math.floor(seconds / 60)).padStart(2, '0')}:${String(seconds % 60).padStart(2, '0')}`;

/** The countdown: large on the first page, one line elsewhere. The ticker keeps it going. When the numbers
    are late, a plain sentence with the time of the last check takes its place. */
export function pulseHtml({ large = false } = {}) {
  const late = lateSince(stats);
  if (late) {
    return `<p class="beat${large ? ' beat--large' : ''}" data-pulse="${Number(stats.round_seconds)}" data-late style="--beat-left:0">
    <span>${esc(t('pulse_late'))} <span data-ago="${esc(late)}">${esc(ago(late))}</span></span>
  </p>`;
  }
  const round = roundOf(stats);
  if (!round) return '';
  const note = t('pulse_note').replace('{n}', Math.round(round / 60));
  const { left } = beatAt(Date.now(), round);
  return `<p class="beat${large ? ' beat--large' : ''}" role="timer" data-pulse="${round}" style="--beat-left:${(left / round).toFixed(4)}">
    <span class="beat__name">${esc(t('pulse'))}</span>
    <span class="beat__clock" data-pulse-clock>${clockText(left)}</span>
    <span class="beat__note">(${esc(note)})</span>
  </p>`;
}

/** Move the clocks every second. When a round ends, `load()` brings the new data, again until it is there. */
export function startPulse(load) {
  let beat = null;
  let landing = null; // {from, asked}: the end of a round being shown
  let ticked = Date.now();
  let judgeFrom = 0;
  let promised = promiseText(); // what the headline says, and the tab title on the home page
  const tick = () => {
    if (document.hidden) return;
    const now = Date.now();
    if (now - ticked > AWAY_MS) judgeFrom = now + RETURN_MS;
    ticked = now;
    const judging = now >= judgeFrom;
    if (judging && promiseText() !== promised) { // on every page, with a pulse line or without
      promised = promiseText();
      document.querySelectorAll('[data-promise]').forEach((el) => { el.textContent = promised; });
      if (onHome()) document.title = homeTitle(hasPulse());
    }
    const pulses = [...document.querySelectorAll('[data-pulse]')];
    if (!pulses.length) return;
    const late = Boolean(lateSince(stats, now));
    const wrong = judging ? pulses.filter((el) => 'late' in el.dataset !== late) : [];
    if (wrong.length) {
      wrong.forEach((el) => { el.outerHTML = pulseHtml({ large: el.classList.contains('beat--large') }); });
      beat = null;
      landing = null;
      return; // the next tick finds the new line
    }
    if ('late' in pulses[0].dataset) return; // live.js keeps asking and keeps the time of the last check going
    const round = Number(pulses[0].dataset.pulse);
    const at = beatAt(now, round);
    if (beat !== null && at.beat > beat) landing = { from: now, asked: 0 };
    beat = at.beat;
    const since = landing ? now - landing.from : 0;
    if (landing && (since > ARRIVING_MS || (since > LANDING_MS && landing.asked && hasLanded(stats, beat)))) landing = null;
    if (landing && now - landing.asked > ASK_AGAIN_MS) {
      landing.asked = now;
      load().catch(() => {}); // offline or a hiccup: asked again
    }
    const arriving = Boolean(landing);
    const text = arriving ? `${t('pulse_now')}…` : clockText(at.left);
    pulses.forEach((el) => {
      const clock = el.querySelector('[data-pulse-clock]');
      if (clock.textContent !== text) clock.textContent = text;
      el.classList.toggle('is-arriving', arriving);
      el.style.setProperty('--beat-left', (at.left / round).toFixed(4));
    });
  };
  setInterval(tick, 1000);
  document.addEventListener('visibilitychange', () => { beat = null; landing = null; tick(); }); // coming back loads by itself (live.js)
  tick();
}
