// The copilot with saved chats: each question saved as it is asked, an answer as it is written, chats opened,
// asked again, edited, deleted in another tab, temporary, and kept where the visitor's key is.
import assert from 'node:assert/strict';
import { beforeEach, test } from 'node:test';

import { browser } from './helpers/fake_chats.mjs';
import { FakeElement, fakePage } from './helpers/fake_page.mjs';
import { KEYS, fakeNetwork, fakeStorage, stream, turns } from './helpers/fake_services.mjs';

fakePage();
const LOCKS = globalThis.navigator?.locks; // Web Locks, as a browser has them (Node has them too)
let stores = fakeStorage();
const copilot = await import('../../web/js/copilot.js');
const { chatStore, currentChat, isTemporary, mountChat, newChat, onChatChange, openChat, resetChat, send, setEnabled, startChats, useChatStore } = copilot;
const { openChats } = await import('../../web/js/chats.js');
const { setLang } = await import('../../web/js/i18n.js');
const { removeKey, saveKey, setRemembered } = await import('../../web/js/ownkey.js');
await import('../../web/js/ownkey/form.js');
setLang('en');

const record = { service: 'anthropic', key: KEYS.anthropic, model: 'claude-a', models: [{ id: 'claude-a', name: 'A' }] };
const settle = () => new Promise((resolve) => { setTimeout(resolve, 15); });
const until = async (ready) => { for (let i = 0; i < 200 && !ready(); i += 1) await new Promise((resolve) => { setTimeout(resolve, 5); }); assert.ok(ready(), 'in time'); };
let device;
let root;
let asked; // what our copilot was sent

/** Our copilot answers every question with `text`; `hang`: it keeps writing until stopped. */
function ourCopilot(text = 'An answer.', { hang = false } = {}) {
  asked = [];
  globalThis.fetch = async (url, init) => {
    asked.push(JSON.parse(init.body));
    return stream([`data: ${JSON.stringify({ type: 'text', text })}\n\n`, ...(hang ? [] : ['data: {"type":"done"}\n\n'])], { signal: init.signal, hang });
  };
}
const messages = async (id = currentChat()?.id) => ((id && await chatStore().get(id))?.messages || []).map((m) => [m.role, m.content]);
const click = (chat, act, id = '') => chat.fire('click', { target: { closest: () => ({ dataset: { act, id }, isConnected: false, setAttribute() {} }) } });

beforeEach(() => {
  resetChat();
  removeKey();
  stores = fakeStorage();
  device = browser({}, openChats);
  useChatStore(device.openTab());
  setEnabled(true);
  ourCopilot();
  root = new FakeElement();
});

test('a question is saved as it is asked, with its answer, under the question as title', async () => {
  mountChat(root);
  const seen = [];
  onChatChange((chat) => seen.push(chat?.title));
  await send('How much is the dollar at banks?');
  assert.deepEqual(await messages(), [['user', 'How much is the dollar at banks?'], ['assistant', 'An answer.']]);
  assert.equal(currentChat().title, 'How much is the dollar at banks');
  assert.ok(seen.includes('How much is the dollar at banks'), 'the window hears of it, to give it its address');
  await send('And the euro?');
  assert.deepEqual(asked[1].history, [{ role: 'user', content: 'How much is the dollar at banks?' }, { role: 'assistant', content: 'An answer.' }]);
  assert.equal((await chatStore().list()).length, 1);
});

test('an answer is saved about once a second while it is written, not on every word', async () => {
  mountChat(root);
  ourCopilot('First words', { hang: true });
  const fills = [];
  const store = chatStore();
  const { fill } = store;
  store.fill = (...args) => { fills.push(args[2].content); return fill(...args); };
  const asking = send('Question');
  await until(() => currentChat());
  await new Promise((resolve) => { setTimeout(resolve, 1100); });
  assert.deepEqual(fills, ['First words']);
  assert.deepEqual(await messages(), [['user', 'Question'], ['assistant', 'First words']]);
  assert.equal((await store.get(currentChat().id)).messages[1].pending, true, 'still marked as being written');
  await root.querySelector('[data-form]').fire('submit'); // Stop
  await asking;
  const reply = (await store.get(currentChat().id)).messages[1];
  assert.deepEqual([reply.pending, reply.stopped], [undefined, true]);
});

test('words that keep coming for over a second are saved a few times, not once per word', async () => {
  mountChat(root);
  const encoder = new TextEncoder();
  const WORDS = 20;
  globalThis.fetch = async (url, init) => {
    let i = 0;
    const body = new ReadableStream({
      async pull(controller) {
        await new Promise((resolve) => { setTimeout(resolve, 60); });
        if (i < WORDS) { controller.enqueue(encoder.encode(`data: ${JSON.stringify({ type: 'text', text: `w${i} ` })}\n\n`)); i += 1; return; }
        controller.enqueue(encoder.encode('data: {"type":"done"}\n\n'));
        controller.close();
      },
    });
    return new Response(body, { status: 200, headers: { 'content-type': 'text/event-stream' } });
  };
  const fills = [];
  const store = chatStore();
  const { fill } = store;
  store.fill = (...args) => { fills.push(args[2].content); return fill(...args); };
  await send('Question');
  assert.ok(fills.length >= 2 && fills.length <= 4, `${fills.length} writes for ${WORDS} words over about 1.2 s`);
  assert.equal((await messages()).at(-1)[1].trim().split(' ').length, WORDS, 'the last write has every word');
});

test('a saved chat opens again; one that is not in this browser says so', async () => {
  mountChat(root);
  await send('First chat');
  const first = currentChat().id;
  newChat();
  await send('Second chat');
  assert.equal(await openChat(first), true);
  assert.match(root.innerHTML, /First chat/);
  assert.doesNotMatch(root.innerHTML, /Second chat/);
  assert.equal(await openChat('a'.repeat(20)), false);
  assert.equal(currentChat().id, first, 'the open one stays');
});

test('"Ask again" and "Edit" replace a question and everything after it', async () => {
  mountChat(root);
  await send('Dollar?');
  ourCopilot('Second answer.');
  await send('Euro?');
  const [, firstAnswer] = (await chatStore().get(currentChat().id)).messages;
  ourCopilot('Fresh answer.');
  await click(root.firstElementChild, 'again', firstAnswer.id);
  await until(() => asked.length === 1);
  await settle();
  assert.deepEqual(await messages(), [['user', 'Dollar?'], ['assistant', 'Fresh answer.']]);
  assert.deepEqual(asked[0].history, [], 'asked as if for the first time');
  const [question] = (await chatStore().get(currentChat().id)).messages;
  await send('Pound?', { from: question.id });
  assert.deepEqual(await messages(), [['user', 'Pound?'], ['assistant', 'Fresh answer.']]);
  assert.equal(currentChat().title, 'Pound', 'an unnamed chat takes its new first question as title');
});

test('the actions are on every answer and question, and none can ask again while an answer is written', async () => {
  mountChat(root);
  await send('Dollar?');
  assert.match(root.querySelector('[data-msgs]').innerHTML, /data-act="copy"[^]*data-act="edit"[^]*data-act="copy"[^]*data-act="again"/);
  ourCopilot('Writing', { hang: true });
  const asking = send('Euro?');
  await until(() => root.innerHTML.includes('is-working'));
  assert.doesNotMatch(root.innerHTML, /data-act="(?:again|edit)"/);
  await root.querySelector('[data-form]').fire('submit');
  await asking;
});

test('copy puts the answer as written on the clipboard', async () => {
  mountChat(root);
  ourCopilot('**BARS** at ₴79.90');
  await send('Diesel?');
  const copied = [];
  Object.defineProperty(globalThis, 'navigator', { value: { clipboard: { writeText: async (text) => { copied.push(text); } } }, configurable: true });
  const [, answer] = (await chatStore().get(currentChat().id)).messages;
  await click(root.firstElementChild, 'copy', answer.id);
  assert.deepEqual(copied, ['**BARS** at ₴79.90']);
});

test('a chat deleted in another tab stops its answer there and says so; it never comes back', async () => {
  mountChat(root);
  ourCopilot('Being written', { hang: true });
  const asking = send('Question');
  await until(() => currentChat());
  const id = currentChat().id;
  await device.openTab().remove(id);
  await asking;
  await settle();
  assert.equal(currentChat(), null);
  assert.match(root.innerHTML, /This chat was deleted in another tab\./);
  assert.equal(await chatStore().get(id), null, 'the last words of the answer did not bring it back');
  assert.deepEqual(await device.openTab().list(), []);
});

test('two tabs in one chat: the other tab shows what this one wrote', async () => {
  mountChat(root);
  await send('Question');
  const id = currentChat().id;
  const other = device.openTab();
  await other.add(id, [{ role: 'user', content: 'Asked in the other tab' }, { role: 'assistant', content: 'Answered there' }]);
  await settle();
  assert.match(root.querySelector('[data-msgs]').innerHTML, /Asked in the other tab[^]*Answered there/);
});

test('a temporary chat is in no list and ends with the page', async () => {
  mountChat(root);
  newChat({ temporary: true });
  assert.equal(isTemporary(), true);
  assert.match(root.innerHTML, /Temporary chat[^]*Not saved/);
  await send('Not to be kept');
  assert.equal(currentChat().temporary, true);
  assert.deepEqual(await chatStore().list(), []);
  assert.deepEqual(await device.openTab().list(), []);
  newChat();
  assert.equal(isTemporary(), false, 'the next new chat is saved again');
});

test("an own-key chat is kept where the key is: this tab, or this device when it is remembered", async () => {
  saveKey(record);
  mountChat(root);
  globalThis.fetch = async (url, init) => stream(turns.anthropic({ text: 'Theirs.' }), { signal: init.signal });
  await send('Mine');
  const { id } = currentChat();
  assert.equal((await chatStore().get(id)).place, 'tab');
  assert.deepEqual(await device.openTab().list(), [], 'not on the device');
  setRemembered(true);
  await chatStore().moveOwn('device', (await chatStore().get(id)).keyAt);
  assert.equal((await device.openTab().get(id)).messages.length, 2);
});

test('the one conversation a tab had before chats were saved opens as a saved chat', async () => {
  stores.tab.setItem('openua.chat', JSON.stringify([{ role: 'user', content: 'Old question' }, { role: 'assistant', content: 'Old answer' }]));
  const tab = device.openTab({ tab: (() => { const map = new Map(); return { map, get length() { return map.size; }, key: (i) => [...map.keys()][i], getItem: (k) => stores.tab.getItem(k) ?? map.get(k) ?? null, setItem: (k, v) => map.set(k, v), removeItem: (k) => { stores.tab.removeItem(k); map.delete(k); } }; })() });
  useChatStore(tab);
  mountChat(root);
  await startChats();
  assert.equal(currentChat().title, 'Old question');
  assert.match(root.innerHTML, /Old answer/);
  assert.equal(stores.tab.getItem('openua.chat'), null);
});

test('a chat of 200 messages opens whole, and only twelve go along with the next question', async () => {
  const long = Array.from({ length: 200 }, (_, i) => ({ role: i % 2 ? 'assistant' : 'user', content: `${i % 2 ? 'Answer' : 'Question'} ${i} ${'x'.repeat(300)}` }));
  const { id } = await chatStore().start(long);
  mountChat(root);
  await openChat(id);
  assert.equal((root.querySelector('[data-msgs]').innerHTML.match(/class="msg msg--user"/g) || []).length, 100);
  await send('One more');
  assert.equal(asked[0].history.length, 12);
  assert.equal((await chatStore().get(id)).messages.length, 202);
});

test('when the browser keeps nothing, the chat still works in the page and the box says so', async () => {
  useChatStore(openChats({ database: null, tab: null, local: null, Channel: null }));
  mountChat(root);
  await send('Question');
  assert.deepEqual(await messages(), [['user', 'Question'], ['assistant', 'An answer.']]);
  mountChat(root); // drawn again: the line stays
  assert.match(root.innerHTML, /does not let the site keep chats/);
});

test('after a reload an unfinished answer says "Stopped." with "Ask again"; "another tab" only while one writes it', async () => {
  Object.defineProperty(globalThis, 'navigator', { value: { locks: LOCKS }, configurable: true });
  const { id } = await chatStore().start([{ role: 'user', content: 'Question' }, { role: 'assistant', content: 'Half an', pending: true }]);
  mountChat(root);
  const thread = () => root.querySelector('[data-msgs]').innerHTML;
  await openChat(id);
  await settle();
  assert.match(thread(), /Half an[^]*Stopped\.[^]*data-act="again"/, 'nobody writes it: it was cut off');
  assert.doesNotMatch(thread(), /another tab|is-working/);
  let release = null;
  const elsewhere = LOCKS.request(`openua.chat-writing.${id}`, () => new Promise((resolve) => { release = resolve; }));
  await until(() => release);
  newChat();
  await openChat(id);
  await until(() => thread().includes('Being written in another tab'));
  assert.doesNotMatch(thread(), /data-act="again"/);
  release();
  await elsewhere;
  await until(() => thread().includes('Stopped.'));
  assert.doesNotMatch(thread(), /another tab/, 'the other tab stopped writing (closed, reloaded): this one says so at once');
});

test('the tab writing an answer holds its chat while it writes, and lets go when it is done', async () => {
  Object.defineProperty(globalThis, 'navigator', { value: { locks: LOCKS }, configurable: true });
  mountChat(root);
  ourCopilot('Writing', { hang: true });
  const asking = send('Question');
  await until(() => currentChat());
  const name = `openua.chat-writing.${currentChat().id}`;
  const held = async () => (await LOCKS.query()).held.some((lock) => lock.name === name);
  await until(() => true);
  for (let i = 0; i < 50 && !await held(); i += 1) await settle();
  assert.equal(await held(), true);
  await root.querySelector('[data-form]').fire('submit'); // Stop
  await asking;
  assert.equal(await held(), false);
});

test('without Web Locks a cut-off answer still says "Stopped.", never "another tab" for good', async () => {
  Object.defineProperty(globalThis, 'navigator', { value: {}, configurable: true });
  const { id } = await chatStore().start([{ role: 'user', content: 'Question' }, { role: 'assistant', content: '', pending: true }]);
  mountChat(root);
  await openChat(id);
  await settle();
  assert.match(root.querySelector('[data-msgs]').innerHTML, /Stopped\.[^]*data-act="again"/);
  Object.defineProperty(globalThis, 'navigator', { value: { locks: LOCKS }, configurable: true });
});

test('a chat changed in another tab while its answer is written says so, not "deleted", and shows what is there now', async () => {
  mountChat(root);
  ourCopilot('Being written', { hang: true });
  const asking = send('Question');
  await until(() => currentChat());
  const { id } = currentChat();
  await settle();
  const [question] = (await chatStore().get(id)).messages;
  await device.openTab().add(id, [{ role: 'user', content: 'Asked there instead' }, { role: 'assistant', content: 'Answered there' }], { from: question.id });
  await root.querySelector('[data-form]').fire('submit'); // Stop: what was written cannot go in any more
  await asking;
  await settle();
  mountChat(root);
  assert.match(root.innerHTML, /This chat was changed in another tab\./);
  assert.doesNotMatch(root.innerHTML, /deleted/);
  assert.equal(currentChat()?.id, id, 'the chat stays open');
  assert.match(root.querySelector('[data-msgs]').innerHTML, /Asked there instead[^]*Answered there/);
  assert.doesNotMatch(root.querySelector('[data-msgs]').innerHTML, /Being written/);
});

test('a delete the browser refuses says so, and the chat stays open', async () => {
  const refuse = { on: false };
  device = browser({ refuse }, openChats);
  useChatStore(device.openTab());
  mountChat(root);
  await send('Question');
  const { id } = currentChat();
  refuse.on = true;
  assert.equal(await copilot.deleteChat(id), false);
  await settle();
  assert.equal(currentChat()?.id, id);
  mountChat(root);
  assert.match(root.innerHTML, /did not let everything be deleted/);
  refuse.on = false;
  assert.equal(await copilot.deleteChat(id), true);
  await settle();
  assert.equal(currentChat(), null);
  assert.equal(await chatStore().get(id), null);
});

test('chats that cannot follow the key when "Remember" is switched are said', async () => {
  const tab = device.openTab();
  useChatStore({ ...tab, moveOwn: async () => false });
  mountChat(root);
  await copilot.keyRemembered(false);
  mountChat(root);
  assert.match(root.innerHTML, /did not let every chat move with the key/);
});

test('old chats deleted to make room are said once, not with every question', async () => {
  device = browser({ room: 9000 }, openChats);
  const store = device.openTab();
  useChatStore(store);
  let rounds = 0;
  store.onChange((e) => { if (e.toMakeRoom) rounds += 1; });
  ourCopilot('x'.repeat(1500));
  mountChat(root);
  let said = 0;
  for (let i = 0; i < 10; i += 1) {
    newChat();
    await send(`Question ${i}`);
    mountChat(root);
    if (root.innerHTML.includes('the oldest chats were deleted')) said += 1;
  }
  assert.ok(rounds >= 2, String(rounds));
  assert.equal(said, 1);
});

test('what the testers\' script must skip is marked on every question and answer', async () => {
  mountChat(root);
  await send('My question');
  assert.match(root.querySelector('[data-msgs]').innerHTML, /class="turn-q" data-private[^]*class="msg__body" data-private/);
});

// A reload: the page's code starts afresh (a new copy of the module), the tab keeps its sessionStorage.
let reloads = 0;
async function reloaded() {
  reloads += 1;
  const page = await import(`../../web/js/copilot.js?reload-${reloads}`);
  page.useChatStore(device.openTab());
  return page;
}

test('after a reload the side panel shows the chat it had', async () => {
  mountChat(root);
  await send('How much is the dollar at banks?');
  const { id } = currentChat();
  const page = await reloaded();
  const panel = new FakeElement();
  page.mountChat(panel, { compact: true });
  await page.startChats();
  assert.equal(page.currentChat()?.id, id);
  assert.match(panel.innerHTML, /An answer\./);
});

test('after a reload a temporary chat never comes back, nor the saved chat that was open before it', async () => {
  mountChat(root);
  await send('Saved question');
  newChat({ temporary: true });
  await send('Temporary question');
  const page = await reloaded();
  const panel = new FakeElement();
  page.mountChat(panel, { compact: true });
  await page.startChats();
  assert.equal(page.currentChat(), null);
  assert.doesNotMatch(panel.innerHTML, /Temporary question|Saved question/);
});

test('after a reload a chat deleted meanwhile, or a new chat started, does not come back', async () => {
  mountChat(root);
  await send('Question');
  newChat();
  let page = await reloaded();
  await page.startChats();
  assert.equal(page.currentChat(), null, 'a new chat was open');
  await openChat((await chatStore().list())[0].id);
  await chatStore().remove(currentChat().id);
  page = await reloaded();
  await page.startChats();
  assert.equal(page.currentChat(), null, 'deleted');
});

test('in the full window its address decides: a reload does not open the chat from before', async () => {
  mountChat(root);
  await send('Question');
  const page = await reloaded();
  await page.startChats({ where: 'chat' });
  assert.equal(page.currentChat(), null);
});

/** This tab as chats.js sees it, reading the old conversation from the tab's sessionStorage, as a browser does. */
const tabWithOld = () => { const map = new Map(); return { map, get length() { return map.size; }, key: (i) => [...map.keys()][i], getItem: (k) => stores.tab.getItem(k) ?? map.get(k) ?? null, setItem: (k, v) => map.set(k, v), removeItem: (k) => { stores.tab.removeItem(k); map.delete(k); } }; };

test('the old conversation, carried over on another page, still opens on #/ask after a reload, once', async () => {
  stores.tab.setItem('openua.chat', JSON.stringify([{ role: 'user', content: 'Old question' }, { role: 'assistant', content: 'Old answer' }]));
  useChatStore(device.openTab({ tab: tabWithOld() }));
  await startChats(); // the home page: it opens beside the page
  const { id } = currentChat();
  let page = await reloaded(); // the visitor reloads on #/ask
  await page.startChats({ where: 'ask' });
  assert.equal(page.currentChat()?.id, id);
  assert.equal(page.takeCarried(id), true, 'the window shows it instead of a new chat');
  page = await reloaded();
  await page.startChats({ where: 'ask' });
  assert.equal(page.currentChat(), null, 'shown once: #/ask is a new chat again');
});

test('the old conversation is #/ask\'s no more once the visitor opens another chat', async () => {
  const other = await chatStore().start([{ role: 'user', content: 'Another' }]);
  stores.tab.setItem('openua.chat', JSON.stringify([{ role: 'user', content: 'Old question' }]));
  useChatStore(device.openTab({ tab: tabWithOld() }));
  await startChats();
  assert.equal(currentChat()?.title, 'Old question');
  await openChat(other.id);
  const page = await reloaded();
  await page.startChats({ where: 'ask' });
  assert.equal(page.currentChat(), null);
});
