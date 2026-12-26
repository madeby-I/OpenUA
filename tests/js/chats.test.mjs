// Saved chats: kept in this browser only, found again, renamed, and really deleted, in every open tab.
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { test } from 'node:test';

import { browser as fakeBrowser, storage } from './helpers/fake_chats.mjs';
import { KEYS, fakeStorage } from './helpers/fake_services.mjs';

fakeStorage(); // for ownkey.js: no key is saved
const { groupOf, isId, newId, openChats, plain, titleFrom } = await import('../../web/js/chats.js');

const browser = (options = {}) => fakeBrowser(options, openChats);

const settle = () => new Promise((resolve) => { setTimeout(resolve, 5); });
const q = (content, extra = {}) => ({ role: 'user', content, ...extra });
const a = (content, extra = {}) => ({ role: 'assistant', content, ...extra });
const DIESEL = [q('Where is diesel cheapest right now?'), a('**BARS** at ₴79.90 a litre.', { sources: [{ id: 'minfin-fuel', name: 'Fuel prices', name_uk: 'Ціни на пальне', secret: 1 }] })];

// ------------------------------------------------------------------ titles, ids, dates
test('a title is the first question, short, without a model being asked', () => {
  assert.equal(titleFrom('  where is   diesel\ncheapest right now?? '), 'Where is diesel cheapest right now');
  assert.equal(titleFrom('скільки коштує долар?'), 'Скільки коштує долар');
  const long = titleFrom('What are the biggest open tenders this week in the Lviv region for road repair works?');
  assert.ok(long.length <= 61 && long.endsWith('…') && !long.includes('  '), long);
  assert.ok(!long.slice(0, -1).endsWith(' '));
  assert.ok(titleFrom('x'.repeat(500)).length <= 61);
  assert.equal(titleFrom(undefined), '');
});

test('an id is random and says nothing; nothing else passes for one', () => {
  const ids = new Set(Array.from({ length: 500 }, newId));
  assert.equal(ids.size, 500);
  assert.ok([...ids].every(isId));
  for (const bad of ['', 'chats', '../x', 'A'.repeat(20), `${newId()}x`, null, undefined]) assert.equal(isId(bad), false, String(bad));
});

test('chats are grouped by the reader’s calendar days, also when the clocks change', () => {
  const at = (...parts) => new Date(...parts).getTime();
  const now = at(2026, 2, 30, 0, 30); // the day after Kyiv's clocks went forward
  assert.equal(groupOf(at(2026, 2, 30, 0, 1), now), 'today');
  assert.equal(groupOf(now + 5000, now), 'today', 'a clock that was set back');
  assert.equal(groupOf(at(2026, 2, 29, 23, 59), now), 'yesterday');
  assert.equal(groupOf(at(2026, 2, 28, 12), now), 'week');
  assert.equal(groupOf(at(2026, 2, 23, 0), now), 'week');
  assert.equal(groupOf(at(2026, 2, 22, 23), now), 'older');
});

test('an answer in a list is plain text', () => {
  assert.equal(plain('**BARS** is [cheapest](https://x.test).\n\n| Chain | Diesel |\n|---|---|\n| BARS | ₴79.90 |\n| Faktor | ₴81.00 |'), 'BARS is cheapest. · Chain · Diesel · BARS · ₴79.90 · Faktor · ₴81.00');
  assert.equal(plain('Truck queue: 25 h – 2 h'), 'Truck queue: 25 h – 2 h');
});

// ------------------------------------------------------------------ keeping chats
test('a chat is saved on the device, listed newest first, and opens in another tab', async () => {
  const b = browser();
  const [one, two] = [b.openTab(), b.openTab()];
  const first = await one.start(DIESEL);
  const second = await one.start([q('Гранти для пекарні?')]);
  assert.deepEqual((await two.list()).map((c) => [c.title, c.count, c.answer, c.place]), [['Гранти для пекарні', 1, '', 'device'], ['Where is diesel cheapest right now', 2, 'BARS at ₴79.90 a litre.', 'device']]);
  assert.equal((await two.list())[0].messages, undefined);
  const opened = await two.get(first.id);
  assert.deepEqual(opened.messages.map((m) => m.content), DIESEL.map((m) => m.content));
  assert.deepEqual(opened.messages[1].sources, [{ id: 'minfin-fuel', name: 'Fuel prices', name_uk: 'Ціни на пальне' }], 'only what a chat needs');
  await two.add(first.id, [q('And petrol?'), a('₴69.15')]);
  assert.equal((await one.list())[0].answer, 'BARS at ₴79.90 a litre.', 'the line under the title answers the title');
  assert.deepEqual((await one.list()).map((c) => c.id), [first.id, second.id], 'the chat just used is first');
  assert.equal(await one.get(newId()), null);
  assert.equal(await one.get('constructor'), null);
});

test('two tabs that write to one chat at the same time lose nothing', async () => {
  const b = browser();
  const [one, two] = [b.openTab(), b.openTab()];
  const { id } = await one.start(DIESEL);
  await Promise.all([one.add(id, [q('one')]), two.add(id, [q('two')]), one.add(id, [q('three')])]);
  assert.deepEqual((await one.get(id)).messages.slice(2).map((m) => m.content).sort(), ['one', 'three', 'two']);
});

test('an answer is filled in as it is written; one cut off by a reload is still marked', async () => {
  const one = browser().openTab();
  const { id, messages: [, answer] } = await one.start([q('Hi?'), a('', { pending: true })]);
  await one.fill(id, answer.id, { content: 'Half an ans' });
  assert.deepEqual((await one.get(id)).messages[1], { id: answer.id, role: 'assistant', content: 'Half an ans', pending: true });
  await one.fill(id, answer.id, { content: 'Whole.', pending: false, usage: { input: 5, output: 2, model: 'M' }, role: 'user' });
  assert.deepEqual((await one.get(id)).messages[1], { id: answer.id, role: 'assistant', content: 'Whole.', usage: { input: 5, output: 2, model: 'M' } });
  assert.equal(await one.fill(id, 'no-such-message', { content: 'x' }), null);
});

test('editing a question replaces it and everything after it; an unnamed chat takes its new title', async () => {
  const one = browser().openTab();
  const { id, messages } = await one.start([...DIESEL, q('And petrol?'), a('₴69.15')]);
  const later = await one.add(id, [q('And gas?')], { from: messages[2].id });
  assert.deepEqual(later.messages.map((m) => m.content), [...DIESEL.map((m) => m.content), 'And gas?']);
  assert.equal(later.title, 'Where is diesel cheapest right now');
  assert.equal((await one.add(id, [q('Where is petrol cheapest?')], { from: messages[0].id })).title, 'Where is petrol cheapest');
  assert.equal(await one.add(id, [q('x')], { from: messages[2].id }), null, 'that message is gone: nothing is lost by accident');
  assert.equal((await one.get(id)).messages.length, 1);
});

test('a name the reader gave stays; an empty one brings the question back', async () => {
  const one = browser().openTab();
  const { id, messages } = await one.start(DIESEL);
  assert.equal((await one.rename(id, '  Fuel \n for the van ')).title, 'Fuel for the van');
  assert.equal((await one.add(id, [q('Other?')], { from: messages[0].id })).title, 'Fuel for the van');
  assert.equal((await one.rename(id, ' ')).title, 'Other');
});

test('a chat of 200 long messages, and hundreds of chats, stay whole', async () => {
  const one = browser().openTab();
  const long = Array.from({ length: 200 }, (_, i) => (i % 2 ? a(`Answer ${i} ${'x'.repeat(2000)}`) : q(`Question ${i}`)));
  const { id } = await one.start(long);
  for (let i = 0; i < 300; i += 1) await one.start([q(`Chat ${i}`)]);
  assert.equal((await one.get(id)).messages.length, 200);
  assert.equal((await one.list()).length, 301);
});

// ------------------------------------------------------------------ search
test('search looks in titles and texts, by the start of words, in both languages', async () => {
  const one = browser().openTab();
  await one.start(DIESEL);
  await one.start([q('Який курс долара?'), a('Банки продають по **45,25 ₴**.')]);
  await one.start([q('Чи відкрито конкурс?'), a('Так, у здоров’ї.')]);
  const titles = async (query) => (await one.search(query)).map((c) => c.title);
  assert.deepEqual(await titles('КУРС'), ['Який курс долара'], '"курс" is not in "конкурс"');
  assert.deepEqual(await titles("здоров'ї"), ['Чи відкрито конкурс'], 'any apostrophe');
  assert.deepEqual(await titles('bars dies'), ['Where is diesel cheapest right now'], 'one word in the text, one in the title');
  assert.deepEqual(await titles('45,25'), ['Який курс долара']);
  assert.deepEqual(await titles('.*'), [], 'a pattern is only text');
  assert.equal((await titles('  ')).length, 3);
  const [found] = await one.search('litre');
  assert.deepEqual([found.hit.match, found.inTitle], ['litre', null]);
  assert.match(found.hit.before, /₴79\.90 a $/);
  assert.equal(found.messages, undefined);
  const [inBoth] = await one.search('diesel');
  assert.deepEqual([inBoth.inTitle.match, inBoth.hit], ['diesel', null], 'the line under the title does not repeat the question');
  const [answered] = await one.search('cheapest bars');
  assert.deepEqual([answered.inTitle.match, answered.hit.match], ['cheapest', 'BARS'], 'it shows the word where an answer has it');
});

// ------------------------------------------------------------------ deleting
test('a deleted chat is gone from the browser and from other tabs, and a late answer does not bring it back', async () => {
  const b = browser();
  const [one, two] = [b.openTab(), b.openTab()];
  const { id, messages: [, answer] } = await two.start([q('Hi?'), a('', { pending: true })]);
  const heard = [];
  two.onChange((e) => heard.push(e.type));
  assert.equal(await one.remove(id), true);
  await settle();
  assert.deepEqual(heard, ['removed']);
  assert.equal(await two.fill(id, answer.id, { content: 'late', pending: false }), null);
  assert.equal(await two.add(id, [q('more')]), null);
  assert.deepEqual([b.database.stores.chats.size, b.database.stores.texts.size], [0, 0]);
});

test('a delete the browser refuses says so, and no tab treats the chat as gone', async () => {
  const refuse = { on: false };
  const b = browser({ refuse });
  const [one, two] = [b.openTab(), b.openTab()];
  const { id } = await one.start(DIESEL);
  const heard = [];
  two.onChange((e) => heard.push([e.type, e.ids]));
  refuse.on = true;
  assert.equal(await one.remove(id), false);
  await settle();
  assert.ok(!heard.some(([type, ids]) => type === 'removed' && ids.includes(id)), JSON.stringify(heard));
  refuse.on = false;
  assert.equal((await two.get(id)).messages.length, 2, 'it is still there, as the list shows');
});

test('an own-key chat that cannot move with its key is said, and one kept in the page follows the key', async () => {
  const refuse = { on: false };
  const b = browser({ refuse });
  const tab = storage();
  const one = b.openTab({ tab });
  const kept = await one.start(DIESEL, { own: true, keyAt: 7, keep: 'device' });
  refuse.on = true;
  const inPage = await one.start([q('Asked while the browser refused')], { own: true, keyAt: 7, keep: 'device' });
  assert.equal(inPage.place, 'memory');
  tab.blocked = true;
  assert.equal(await one.moveOwn('tab', 7), false, 'the remembered chat could not leave the device');
  tab.blocked = false;
  assert.equal((await one.get(kept.id)).place, 'device', 'it stays where it was, whole');
  refuse.on = false;
  assert.equal(await one.moveOwn('tab', 7), true);
  await one.add(inPage.id, [a('An answer.')]);
  assert.equal((await one.get(inPage.id)).place, 'tab', 'the chat kept in the page is written where the key is now');
  assert.equal(b.database.stores.chats.size, 0, 'nothing of the tab-only key is left on the device');
});

test('a chat deleted between another tab’s reading it and writing to it stays deleted', async () => {
  for (let steps = 0; steps < 40; steps += 1) { // the deletion lands a little later each time
    const b = browser();
    const [one, two] = [b.openTab(), b.openTab()];
    const { id } = await one.start(DIESEL);
    await two.list();
    const writing = two.add(id, [q('late')]);
    for (let i = 0; i < steps; i += 1) await null;
    await Promise.all([writing, one.remove(id)]);
    assert.deepEqual([b.database.stores.chats.size, b.database.stores.texts.size], [0, 0], `after ${steps} steps`);
  }
});

test('deleting the chats a list showed deletes those, in every tab, and none saved after it was drawn', async () => {
  const b = browser();
  const [one, two] = [b.openTab(), b.openTab()];
  await one.start(DIESEL);
  await two.start([q('Kept in the other tab only')], { own: true, keyAt: 1, keep: 'tab' });
  const shown = (await one.list()).map((c) => c.id);
  const later = await two.start([q('Saved while the question was open')]);
  assert.equal(await one.remove(...shown), true);
  await settle();
  assert.deepEqual((await two.list()).map((c) => c.title), ['Saved while the question was open', 'Kept in the other tab only']);
  assert.ok(await one.get(later.id));
});

// ------------------------------------------------------------------ temporary chats and the visitor's own key
test('a temporary chat is stored nowhere and listed nowhere', async () => {
  const b = browser();
  const tab = storage();
  const one = b.openTab({ tab });
  const { id } = await one.start(DIESEL, { keep: 'none' });
  await one.add(id, [q('more')]);
  assert.equal((await one.get(id)).messages.length, 3);
  assert.deepEqual([await one.list(), await one.search('diesel'), tab.map.size, b.local.map.size, b.database.stores?.chats.size ?? 0], [[], [], 0, 0, 0]);
  assert.equal(await b.openTab({ tab }).get(id), null, 'after a reload it is gone');
});

test('own-key chats follow the key: this tab, this device, or gone', async () => {
  const b = browser();
  const [tab, other] = [storage(), b.openTab()];
  const one = b.openTab({ tab });
  await one.start([q('Site chat')]);
  const own = await one.start(DIESEL, { own: true, keyAt: 7, keep: 'tab' });
  assert.deepEqual([(await one.get(own.id)).place, (await one.get(own.id)).keyAt], ['tab', 7]);
  assert.equal((await other.list()).length, 1, 'not on the device, not in other tabs');
  await one.moveOwn('device', 7);
  assert.deepEqual([(await other.get(own.id)).messages.length, tab.map.size], [2, 0]);
  await one.moveOwn('tab', 7);
  assert.equal(await other.get(own.id), null);
  assert.equal((await one.get(own.id)).messages.length, 2);
  await one.start([q('Private, not saved')], { own: true, keyAt: 7, keep: 'none' });
  await one.moveOwn('device', 7);
  await one.removeOwn(7);
  assert.deepEqual((await one.list()).map((c) => c.title), ['Site chat']);
  assert.equal(b.database.stores.texts.size, 1);
});

test('chats kept from an earlier key are not counted, moved or deleted with the next one', async () => {
  const b = browser();
  const [tab, asleepTab] = [storage(), storage()];
  const one = b.openTab({ tab });
  const earlierHere = await one.start([q('With the first key, remembered')], { own: true, keyAt: 1, keep: 'device' });
  const earlierTab = await one.start([q('With the first key, this tab')], { own: true, keyAt: 1, keep: 'tab' });
  let channel;
  class Channel extends b.Channel { constructor(name) { super(name); channel = this; } }
  const sleepy = b.openTab({ tab: asleepTab, Channel });
  await sleepy.start([q('First key, in a tab asleep')], { own: true, keyAt: 1, keep: 'tab' });
  const now = await one.start([q('With the second key')], { own: true, keyAt: 2, keep: 'tab' });
  assert.deepEqual((await one.list()).filter((c) => c.own && c.keyAt === 2).map((c) => c.id), [now.id]);
  await one.moveOwn('device', 2);
  assert.deepEqual([(await one.get(now.id)).place, (await one.get(earlierTab.id)).place], ['device', 'tab'], 'only its own chat moves');
  await one.moveOwn('tab', 2);
  assert.equal((await one.get(earlierHere.id)).place, 'device', 'switching "Remember" off leaves the earlier chats where they are');
  channel.asleep = true;
  assert.equal(await one.removeOwn(2), true);
  channel.asleep = false;
  assert.equal(await one.get(now.id), null);
  assert.deepEqual((await one.list()).map((c) => c.title).sort(), ['With the first key, remembered', 'With the first key, this tab']);
  assert.deepEqual((await sleepy.list()).map((c) => c.title), ['First key, in a tab asleep', 'With the first key, remembered'], 'a tab asleep keeps them too');
});

test('"Remove the key and its chats" reaches every tab, also one that was asleep; other chats stay', async () => {
  const b = browser();
  const [tabA, tabB, tabC] = [storage(), storage(), storage()];
  const [one, two, three] = [b.openTab({ tab: tabA }), b.openTab({ tab: tabB }), b.openTab({ tab: tabC })];
  const mine = { own: true, keyAt: 5, keep: 'tab' };
  await one.start([q('Site chat')]);
  await one.start(DIESEL, mine);
  await two.start([q('Theirs, in another tab')], mine);
  await three.start([q('Theirs, in a tab asleep')], mine);
  await one.start([q('Remembered')], { ...mine, keep: 'device' });
  const heard = [];
  two.onChange((e) => heard.push(e));
  const channel = [...b.Channel.open].at(-1);
  channel.asleep = true; // the third tab hears nothing
  assert.equal(await one.removeOwn(5), true);
  await settle();
  assert.deepEqual([tabA.map.size, tabB.map.size], [0, 0]);
  assert.ok(heard.some((e) => e.own && e.keyAt === 5 && e.remote));
  channel.asleep = false;
  assert.deepEqual((await three.list()).map((c) => c.title), ['Site chat'], 'it wakes up without them');
  assert.equal(tabC.map.size, 0);
  const after = await three.start([q('A new key, a new chat')], { own: true, keyAt: 6, keep: 'tab' });
  assert.equal((await three.get(after.id)).title, 'A new key, a new chat', 'what is said after the removal stays');
});

test('a tab hears which changes came from another tab', async () => {
  const b = browser();
  const [one, two] = [b.openTab(), b.openTab()];
  const [here, there] = [[], []];
  one.onChange((e) => here.push(e));
  two.onChange((e) => there.push(e));
  await one.start([q('Hello')]);
  assert.deepEqual([here.map((e) => Boolean(e.remote)), there.map((e) => e.remote)], [[false], [true]]);
});

test('an own-key answer keeps the addresses it may link to, and nothing else', async () => {
  const one = browser().openTab();
  const links = ['https://data.gov.ua/dataset/1', 'https://example.org/x', 7, { href: 'x' }];
  const { id } = await one.start([q('Where?'), a('See [the data](https://data.gov.ua/dataset/1).', { links })], { own: true });
  assert.deepEqual((await one.get(id)).messages[1].links, ['https://data.gov.ua/dataset/1', 'https://example.org/x']);
});

test('a key is never saved inside a chat, a title or a name', async () => {
  const b = browser();
  const tab = storage();
  const one = b.openTab({ tab });
  const key = KEYS.anthropic;
  const { id } = await one.start([q(`${key} why?`), a(`You sent ${key}`, { error: `bad ${key}` })]);
  await one.rename(id, `my ${key}`);
  await one.start([q(key)], { own: true, keep: 'tab' });
  const everything = JSON.stringify([[...b.database.stores.chats.values()], [...b.database.stores.texts.values()], [...tab.map], [...b.local.map]]);
  assert.ok(everything.includes('why?') && !everything.includes(key));
});

test('nothing in the module can send a chat anywhere', () => {
  const code = readFileSync(new URL('../../web/js/chats.js', import.meta.url), 'utf8');
  assert.doesNotMatch(code, /fetch|XMLHttpRequest|sendBeacon|WebSocket|EventSource|https?:|location|document\.title|history\./);
  assert.deepEqual([...code.matchAll(/from '([^']+)'|import\(/g)].map((m) => m[1]), ['./ownkey.js']);
});

// ------------------------------------------------------------------ when storage lets us down
test('with storage blocked a chat lasts as long as the page, and that can be said', async () => {
  const refuse = { open() { throw new Error('SecurityError'); } };
  for (const shape of [refuse, null, { open: () => { const r = { error: new Error('no') }; setTimeout(() => r.onerror(), 0); return r; } }]) {
    const one = openChats({ database: shape, tab: storage({ blocked: true }), local: storage({ blocked: true }), Channel: null });
    const { id, place } = await one.start(DIESEL);
    assert.deepEqual([place, one.trouble()], ['memory', 'blocked']);
    await one.add(id, [q('more')]);
    assert.deepEqual((await one.list()).map((c) => c.count), [3]);
    await one.remove(...(await one.list()).map((c) => c.id));
    assert.deepEqual(await one.list(), []);
  }
});

test('when storage is full the oldest chats make room, and the reader can be told', async () => {
  const b = browser({ room: 12_000 });
  const one = b.openTab();
  const dropped = [];
  one.onChange((e) => { if (e.toMakeRoom) dropped.push(...e.ids); });
  const ids = [];
  for (let i = 0; i < 12; i += 1) ids.push((await one.start([q(`Chat ${i}`), a('x'.repeat(1000))])).id);
  const kept = (await one.list()).map((c) => c.id);
  assert.ok(dropped.length > 0);
  assert.deepEqual([...kept].reverse(), ids.slice(dropped.length), 'the newest stay');
  assert.deepEqual(dropped, ids.slice(0, dropped.length));
  assert.equal(one.trouble(), '', 'and the new one is saved');
});

/** Writes are refused `refusals` times, as when a browser frees the room of deleted chats only later. */
function freesLate(b) {
  const opened = Object.assign(b.database.open(), { onupgradeneeded() {}, onsuccess() {} });
  const db = opened.result;
  const { transaction } = db;
  const late = { refusals: 0 };
  db.transaction = (names, mode) => {
    const tx = transaction.call(db, names, mode);
    if (mode !== 'readwrite') return tx;
    const { objectStore } = tx;
    let wrote = false;
    let complete = null;
    tx.objectStore = (name) => ({ ...objectStore(name), put: (v) => { wrote = true; return late.refusals ? {} : objectStore(name).put(v); } });
    Object.defineProperty(tx, 'oncomplete', {
      set(f) { complete = f; },
      get() {
        if (!wrote || !late.refusals) return complete;
        return () => { late.refusals -= 1; tx.error = Object.assign(new Error('full'), { name: 'QuotaExceededError' }); tx.onabort(); };
      },
    });
    return tx;
  };
  return late;
}

test('a browser that frees room late: the newest chat is saved at its next question, never an old one in its place', async () => {
  const b = browser();
  const one = b.openTab();
  for (let i = 0; i < 20; i += 1) await one.start([q(`Chat ${i}`)]);
  const late = freesLate(b);
  const gone = [];
  one.onChange((e) => { if (e.toMakeRoom) gone.push(...e.ids); });
  late.refusals = 4; // the first try and the three after making room
  const fresh = await one.start([q('New one')]);
  assert.deepEqual([fresh.place, one.trouble()], ['memory', 'full']);
  const before = gone.length;
  assert.ok(before > 0 && before <= 6, String(before));
  const asked = await one.add(fresh.id, [q('And more?')]);
  assert.deepEqual([asked.place, one.trouble()], ['device', ''], 'saved once there is room');
  assert.equal(gone.length, before, 'nothing more went for it');
  assert.deepEqual((await one.get(fresh.id)).messages.map((m) => m.content), ['New one', 'And more?']);
  late.refusals = 4;
  const next = await one.start([q('Another')]);
  late.refusals = 1;
  await one.fill(next.id, 'no-such-message', { content: 'x' });
  assert.equal((await one.get(next.id)).place, 'memory', 'not tried again while an answer is written');
  await one.rename(next.id, 'Another, named');
  assert.equal((await one.get(next.id)).place, 'device');
  assert.ok(gone.length > before, 'old chats made room for the newest, not the other way round');
});

test('one chat too big for the browser costs a few old ones at most, and lives in the page', async () => {
  const one = browser({ room: 12_000 }).openTab();
  for (let i = 0; i < 9; i += 1) await one.start([q(`Chat ${i}`), a('x'.repeat(500))]);
  const big = await one.start([q('Big'), a('x'.repeat(50_000))]);
  assert.deepEqual([big.place, one.trouble()], ['memory', 'full']);
  assert.equal((await one.get(big.id)).messages[1].content.length, 50_000);
  assert.equal((await one.list()).length, 1 + 6);
});

test('a damaged entry is skipped, and does not take the others with it', async () => {
  const b = browser();
  const tab = storage();
  const one = b.openTab({ tab });
  const good = await one.start(DIESEL);
  const mine = await one.start(DIESEL, { own: true, keep: 'tab' });
  tab.map.set(`openua.chats.${newId()}`, '{"id":');
  tab.map.set(`openua.chats.${newId()}`, 'null');
  const [textless, odd] = [newId(), newId()];
  b.database.stores.chats.set(textless, { id: textless, title: 'No texts', at: 1 });
  b.database.stores.chats.set(odd, { id: odd, title: 7, at: 'x' });
  b.database.stores.texts.get(good.id).messages.push(null, { role: 'system', content: 'x' }, 5);
  const broken = await one.start([q('Broken diesel note')]);
  b.database.stores.texts.get(broken.id).messages.push({ role: 'assistant', content: 'diesel', sources: [null, 5, { id: 'fuel', name: 'Fuel' }], usage: 'x', links: 'x' }, { role: 'user' });
  delete b.database.stores.texts.get(broken.id).messages[0].id;
  assert.deepEqual((await one.list()).map((c) => c.id), [broken.id, mine.id, good.id, textless]);
  assert.equal((await one.get(good.id)).messages.length, 2);
  const repaired = (await one.get(broken.id)).messages;
  assert.deepEqual(repaired[1].sources, [{ id: 'fuel', name: 'Fuel' }]);
  assert.deepEqual([repaired[0].id, (await one.get(broken.id)).messages[0].id].map(Boolean), [true, true]);
  assert.equal(repaired[0].id, (await one.get(broken.id)).messages[0].id, 'a repaired message keeps one id');
  assert.equal((await one.search('diesel')).length, 3, 'search goes on past it');
  assert.equal(one.trouble(), '', 'and storage is not called blocked');
  assert.equal(await one.get(textless), null);
  await one.remove(textless);
  assert.equal((await one.list()).length, 3, 'and it can be deleted');
});

// ------------------------------------------------------------------ the conversation from before
test('the one conversation a tab had is carried over, own-key words apart from the rest', async () => {
  const b = browser();
  const tab = storage();
  const old = [a('cut off'), ...DIESEL, q('Own?', { own: true }), a('Yes', { own: true })];
  tab.setItem('openua.chat', JSON.stringify(old));
  const one = b.openTab({ tab });
  const saved = await one.adopt({ own: 'tab' });
  assert.deepEqual(saved.map((c) => [c.title, c.own, c.place, c.messages.length]), [['Where is diesel cheapest right now', false, 'device', 2], ['Own', true, 'tab', 2]]);
  assert.equal(tab.getItem('openua.chat'), null);
  assert.deepEqual(await one.adopt({ own: 'tab' }), [], 'once');
  tab.setItem('openua.chat', JSON.stringify(old.slice(3)));
  assert.deepEqual(await one.adopt(), [], 'no key any more: its words are dropped, as before');
  for (const bad of ['{', '{}', '[null,5]']) { tab.setItem('openua.chat', bad); assert.deepEqual(await one.adopt({ own: 'tab' }), [], bad); }
});

test('a closed page hears nothing more', async () => {
  const b = browser();
  const [one, two] = [b.openTab(), b.openTab()];
  let heard = 0;
  const stop = two.onChange(() => { heard += 1; });
  await one.start(DIESEL);
  stop();
  await one.start(DIESEL);
  two.close();
  await one.start(DIESEL);
  await settle();
  assert.equal(heard, 1);
});
