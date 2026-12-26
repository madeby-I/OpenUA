// The countdown to the next round of checks: only where a round really comes, and in step with the clock.
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { test } from 'node:test';

globalThis.document = { documentElement: {}, hidden: false, addEventListener() {}, querySelectorAll: () => [] };
const { setLang } = await import('../../web/js/i18n.js');
const { beatAt, clockText, hasLanded, hasPulse, lateSince, promiseText, pulseHtml, roundOf, setPulse, startPulse } = await import('../../web/js/pulse.js');
const { homeTitle } = await import('../../web/js/title.js');
const { dateLine } = await import('../../web/js/dates.js');
const { setChecks } = await import('../../web/js/fresh.js');
const { dateNote } = await import('../../web/js/ui.js');
setLang('en');

const NOW = Date.parse('2026-12-25T14:07:18Z');
const minutesAgo = (n) => new Date(NOW - n * 60_000).toISOString();
const live = (n) => ({ round_seconds: 900, live: { reported_at: minutesAgo(n) } });

test('the clock counts down to the next quarter of the hour', () => {
  const { left, beat } = beatAt(NOW, 900);
  assert.equal(clockText(left), '07:42');
  assert.equal(new Date(beat).toISOString(), '2026-12-25T14:00:00.000Z');
  assert.equal(clockText(beatAt(beat, 900).left), '15:00'); // a round begins with a full clock, never 00:00
});

test('no countdown without a round to wait for', () => {
  assert.equal(roundOf(live(4), NOW), 900);
  assert.equal(roundOf({ round_seconds: 900 }, NOW), 900); // a local install is its own engine
  assert.equal(roundOf(live(50), NOW), 0); // the engine went silent
  assert.equal(roundOf({ live: { reported_at: minutesAgo(1) } }, NOW), 0); // each source keeps its own interval
  assert.equal(roundOf({ ...live(1), demo: true }, NOW), 0);
  assert.equal(roundOf(null, NOW), 0);
  setPulse({});
  assert.equal(hasPulse(), false);
  assert.equal(pulseHtml(), '');
});

test('the countdown names itself and its pace in brackets', () => {
  setPulse({ round_seconds: 900 });
  assert.match(pulseHtml({ large: true }), /Next pulse<\/span>[\s\S]*\d\d:\d\d<\/span>[\s\S]*\(data updates every 15 minutes\)/);
  setPulse(null);
});

test('numbers are late when the newest check is more than two rounds old', () => {
  const checked = (n) => ({ round_seconds: 900, updated: minutesAgo(n), live: { reported_at: minutesAgo(1) } });
  assert.equal(lateSince(checked(29), NOW), null);
  assert.equal(lateSince(checked(31), NOW), minutesAgo(31));
  assert.equal(lateSince({ ...checked(90), demo: true }, NOW), null); // the sample promises nothing
  assert.equal(lateSince({ updated: minutesAgo(90) }, NOW), null); // no common round, no promise
  assert.equal(lateSince({ round_seconds: 900 }, NOW), null); // nothing checked yet
  assert.equal(lateSince(null, NOW), null);
});

const lateStats = (minutes) => ({ round_seconds: 900, updated: new Date(Date.now() - minutes * 60_000).toISOString() });

test('late numbers say so in plain words, with no countdown and no promise in the title', () => {
  setPulse(lateStats(120));
  assert.equal(hasPulse(), false);
  assert.match(pulseHtml({ large: true }), /Numbers are late, last checked <span data-ago="[^"]+">2 h ago<\/span>/);
  assert.doesNotMatch(pulseHtml(), /\d\d:\d\d<\/span>|Next pulse|role="timer"/);
  setLang('uk');
  assert.match(pulseHtml(), /Дані запізнюються, перевірено <span data-ago="[^"]+">2 год тому<\/span>/);
  setLang('en');
  setPulse(lateStats(5));
  assert.equal(hasPulse(), true);
  assert.match(pulseHtml(), /Next pulse/);
  setPulse(null);
});

test('an open page changes over by itself, but not on an old answer just after coming back', (context) => {
  context.mock.timers.enable({ apis: ['setInterval', 'Date'], now: NOW });
  const line = { dataset: { pulse: '900' }, classList: { contains: () => false, toggle() {} }, style: { setProperty() {} }, querySelector: () => ({ textContent: '' }), html: '' };
  Object.defineProperty(line, 'outerHTML', { set(html) { line.html = html; if (html.includes('data-late')) line.dataset.late = ''; else delete line.dataset.late; } });
  globalThis.document.querySelectorAll = () => [line];
  try {
    setPulse({ round_seconds: 900, updated: minutesAgo(29) });
    startPulse(async () => {});
    assert.equal(line.html, '');
    for (let s = 0; s < 90; s += 1) context.mock.timers.tick(1000);
    assert.match(line.html, /Numbers are late/);
    setPulse({ round_seconds: 900, updated: new Date().toISOString() });
    context.mock.timers.tick(1000);
    assert.match(line.html, /Next pulse/);
    globalThis.document.hidden = true; // an hour in another tab
    for (let s = 0; s < 60; s += 1) context.mock.timers.tick(60_000);
    globalThis.document.hidden = false;
    context.mock.timers.tick(1000);
    assert.match(line.html, /Next pulse/); // the answer is old, not the numbers: ask first
    for (let s = 0; s < 25; s += 1) context.mock.timers.tick(1000);
    assert.match(line.html, /Numbers are late/); // no news came
  } finally {
    globalThis.document.querySelectorAll = () => [];
    setPulse(null);
  }
});

test('when the numbers turn late on an open page, the headline and the tab title turn with the line, and back', (context) => {
  context.mock.timers.enable({ apis: ['setInterval', 'Date'], now: NOW });
  const line = { dataset: { pulse: '900' }, classList: { contains: () => true, toggle() {} }, style: { setProperty() {} }, querySelector: () => ({ textContent: '' }) };
  Object.defineProperty(line, 'outerHTML', { set(html) { if (html.includes('data-late')) line.dataset.late = ''; else delete line.dataset.late; } });
  const headline = { textContent: "Ukraine's data. Every 15 minutes." };
  const said = () => [headline.textContent, globalThis.document.title, 'late' in line.dataset ? 'late' : 'counting down'];
  globalThis.document.querySelectorAll = (selector) => (selector === '[data-pulse]' ? [line] : selector === '[data-promise]' ? [headline] : []);
  try {
    globalThis.location = { hash: '#/' }; // the home page
    setPulse({ round_seconds: 900, updated: minutesAgo(29) });
    globalThis.document.title = homeTitle(hasPulse());
    startPulse(async () => {});
    assert.deepEqual(said(), ["Ukraine's data. Every 15 minutes.", "OpenUA — Ukraine's data. Every 15 minutes.", 'counting down']);
    for (let s = 0; s < 90; s += 1) context.mock.timers.tick(1000); // the engine went quiet
    assert.deepEqual(said(), ["Ukraine's data in one place.", "OpenUA — Ukraine's data in one place.", 'late']);
    setPulse({ round_seconds: 900, updated: new Date().toISOString() }); // fresh numbers came
    context.mock.timers.tick(1000);
    assert.deepEqual(said(), ["Ukraine's data. Every 15 minutes.", "OpenUA — Ukraine's data. Every 15 minutes.", 'counting down']);
    assert.equal(promiseText(), "Ukraine's data. Every 15 minutes.");
  } finally {
    globalThis.document.querySelectorAll = () => [];
    setPulse(null);
  }
});

test('the live dot at "Right now" stays green when the numbers turn late: no class, no colour of its own', (context) => {
  context.mock.timers.enable({ apis: ['setInterval', 'Date'], now: NOW });
  const touched = [];
  const record = (what) => (...args) => touched.push([what, ...args]);
  const dot = { classList: { add: record('add'), remove: record('remove'), toggle: record('toggle'), replace: record('replace') },
    style: new Proxy({}, { set: (_, key) => touched.push(['style', key]) }), setAttribute: record('attr') };
  globalThis.document.querySelectorAll = (selector) => (/\.now\b/.test(selector) ? [dot] : []);
  globalThis.document.querySelector = (selector) => (/\.now\b/.test(selector) ? dot : null);
  try {
    setPulse({ round_seconds: 900, updated: minutesAgo(29) });
    startPulse(async () => {});
    for (let s = 0; s < 90; s += 1) context.mock.timers.tick(1000); // past two rounds without news
    assert.ok(lateSince({ round_seconds: 900, updated: minutesAgo(29) }), 'the numbers are late by now');
    setPulse({ round_seconds: 900, updated: new Date().toISOString() });
    context.mock.timers.tick(1000);
    assert.deepEqual(touched, []);
  } finally {
    globalThis.document.querySelectorAll = () => [];
    delete globalThis.document.querySelector;
    setPulse(null);
  }
  // The stylesheet: the dot changes only when the engine is silent (grey), never in the warn colour.
  const css = readFileSync(new URL('../../web/styles.css', import.meta.url), 'utf8');
  const dotRules = css.match(/^[^{}\n]*\.now[^{}\n]*::before[^{}]*\{[^}]*\}/gm) || [];
  assert.ok(dotRules.length >= 2, 'the dot and its silent state are found');
  for (const rule of dotRules) assert.doesNotMatch(rule, /warn|amber/, rule);
  assert.deepEqual([...new Set(css.match(/\.now\.is-[a-z-]+/g))], ['.now.is-stale']);
  assert.doesNotMatch(css, /is-late/);
});

test('late is when the typical working source is old, and sources off or failing for good never say so', (context) => {
  const at = (minutes) => minutesAgo(minutes).slice(0, 16); // /api/checks: to the minute
  const list = (groups) => Object.fromEntries(groups.flatMap(([n, minutes], g) => Array.from({ length: n }, (_, i) => [`s${g}-${i}`, at(minutes)])));
  const stats = { round_seconds: 900, updated: minutesAgo(1) };
  const offForGood = [[57, 20 * 24 * 60], [64, 26 * 60]]; // switched off weeks ago; failing since yesterday
  assert.equal(lateSince(stats, NOW, list([[915, 6], ...offForGood])), null);
  assert.equal(lateSince(stats, NOW, list([[915, 6], [121, 3 * 60]])), null); // even all of them failing for hours
  // a partial stall: the newest check is a minute old, but most of the round never came
  const stalled = list([[300, 1], [615, 50], ...offForGood]);
  assert.equal(lateSince(stats, NOW, stalled), at(50));
  context.mock.timers.enable({ apis: ['Date'], now: NOW });
  setPulse(stats);
  setChecks(stalled);
  try {
    assert.equal(hasPulse(), false);
    assert.match(pulseHtml(), /Numbers are late, last checked <span data-ago="[^"]+">50 min ago<\/span>/);
  } finally {
    setChecks({});
    setPulse(null);
  }
  assert.equal(lateSince({ round_seconds: 900, updated: minutesAgo(40) }, NOW, {}), minutesAgo(40)); // no list: the newest check
  // stalled for longer than a day, one source just pulled by hand
  assert.equal(lateSince(stats, NOW, list([[1, 1], [915, 30 * 60], ...offForGood])), at(30 * 60));
});

test('when the numbers turn late, only the home page’s tab title drops the promise; another page keeps its own name', (context) => {
  context.mock.timers.enable({ apis: ['setInterval', 'Date'], now: NOW });
  globalThis.document.querySelectorAll = () => [];
  try {
    globalThis.location = { hash: '' }; // the home page, opened without a hash
    setPulse({ round_seconds: 900, updated: minutesAgo(29) });
    globalThis.document.title = homeTitle(hasPulse());
    startPulse(async () => {});
    for (let s = 0; s < 90; s += 1) context.mock.timers.tick(1000);
    assert.equal(globalThis.document.title, "OpenUA — Ukraine's data in one place.");
  } finally {
    setPulse(null);
  }
});

test('review finding 1: on exchange-rates the turn of the numbers leaves the page’s own tab title alone', (context) => {
  context.mock.timers.enable({ apis: ['setInterval', 'Date'], now: NOW });
  globalThis.document.querySelectorAll = () => [];
  try {
    globalThis.location = { hash: '#/v/exchange-rates' };
    setPulse({ round_seconds: 900, updated: minutesAgo(29) });
    globalThis.document.title = 'Exchange rates — OpenUA';
    startPulse(async () => {});
    for (let s = 0; s < 90; s += 1) context.mock.timers.tick(1000); // late: before, the tab read the home title here
    assert.equal(globalThis.document.title, 'Exchange rates — OpenUA');
    setPulse({ round_seconds: 900, updated: new Date().toISOString() });
    context.mock.timers.tick(1000);
    assert.equal(globalThis.document.title, 'Exchange rates — OpenUA');
  } finally {
    setPulse(null);
    delete globalThis.location;
  }
  assert.doesNotMatch(readFileSync(new URL('../../web/js/pulse.js', import.meta.url), 'utf8'), /export const pageTitle/, 'one pageTitle: title.js');
});

test('a round has landed once the push that carries it came', () => {
  const beat = Date.parse('2026-12-25T14:15:00Z');
  assert.equal(hasLanded({ live: { reported_at: '2026-12-25T14:13:00Z' } }, beat), true);
  assert.equal(hasLanded({ live: { reported_at: '2026-12-25T14:08:00Z' } }, beat), false);
  assert.equal(hasLanded({}, beat), true);
});

test('a number says how long ago its source was checked, by the newest check known', () => {
  const rate = { as_of: { value: '2026-10-30', precision: 'day', since: true }, source: { id: 'rate', name: 'NBU' }, checked: '2026-12-25T10:00:00' };
  setChecks({ rate: '2026-12-25T14:03' });
  try {
    assert.deepEqual(dateLine(rate, NOW).checked, { id: 'rate', at: '2026-12-25T14:03' });
    assert.match(dateNote(rate), /unchanged since 30.Oct.2026<\/span> <span>NBU<\/span> <span data-check="rate" data-at="2026-12-25T14:03">checked /);
    setChecks({ rate: '2026-12-25T09:00' }); // an older list never turns the clock back
    assert.equal(dateLine(rate, NOW).checked.at, '2026-12-25T10:00:00');
  } finally {
    setChecks({});
  }
});
