// The chat with a visitor's own key, from the question to what is saved and sent afterwards.
import assert from 'node:assert/strict';
import { beforeEach, test } from 'node:test';

import { browser } from './helpers/fake_chats.mjs';
import { FakeElement, fakePage } from './helpers/fake_page.mjs';
import { KEYS, fakeNetwork, fakeStorage, json, stream, turns } from './helpers/fake_services.mjs';

const page = fakePage();
let stores = fakeStorage();
const { chatStore, currentChat, mountChat, removeKeyAsking, resetChat, send, setEnabled, unmountChat, useChatStore } = await import('../../web/js/copilot.js');
const { openChats } = await import('../../web/js/chats.js');
const { setLang } = await import('../../web/js/i18n.js');
const { belongsTo, hasOwnKey, readKey, removeKey, saveKey, setRemembered, tidyKey, updateKey, withoutKeys } = await import('../../web/js/ownkey.js');
const { fromLink } = await import('../../web/js/askwin.js');
const { optionHtml } = await import('../../web/js/search.js');
const { ERRORS } = await import('../../web/js/ownkey/words.js');
await import('../../web/js/ownkey/form.js');
setLang('en');

const record = { service: 'anthropic', key: KEYS.anthropic, model: 'claude-a', models: [{ id: 'claude-a', name: 'A' }, { id: 'claude-b', name: 'B' }] };
/** The messages of the open chat, as this browser saved them. */
const saved = async () => { const open = currentChat(); return (open && (await chatStore().get(open.id))?.messages) || []; };
const titles = async () => (await chatStore().list()).map((c) => c.title);
/** The next question that asks for an answer is answered `value` ('yes', 'no', or '' for Escape). */
function answerDialog(value) {
  const asked = [];
  document.body = { append() {} };
  document.createElement = () => {
    const box = new FakeElement();
    Object.assign(box, { remove() {}, showModal() { asked.push(box.innerHTML); box.returnValue = value; box.fire('close'); } });
    return box;
  };
  return asked;
}
let device; // this browser, as far as saved chats need one
const settle = () => new Promise((resolve) => { setTimeout(resolve, 15); });
const until = async (ready) => { for (let i = 0; i < 200 && !ready(); i += 1) await new Promise((resolve) => { setTimeout(resolve, 5); }); assert.ok(ready(), 'in time'); };
const answers = (text) => (request) => stream(turns.anthropic({ text }), { signal: request.signal });
const endless = (request) => stream(turns.anthropic({ text: 'First words of an answer' }).slice(0, 7), { signal: request.signal, hang: true });
const firstWords = () => root.querySelector('.is-working')?.querySelector('.msg__body')?.innerHTML.includes('First');
const otherTab = (change) => { change(); page.emit('storage', { key: 'openua.ownkey' }); };
let root;

beforeEach(() => {
  resetChat();
  removeKey();
  stores = fakeStorage();
  device = browser({}, openChats);
  useChatStore(device.openTab());
  document.documentElement.dataset = {};
  setEnabled(true);
  root = new FakeElement();
});

test('what the testers\' script must skip is marked: the chat, the key form, the "Ask" line of the search', async () => {
  mountChat(root);
  assert.ok(!root.innerHTML.includes('data-private'), "the site's own copilot is recorded as before");
  assert.ok(!optionHtml({ ask: 'x', title: 'x' }, 0, false).includes('data-private'));
  assert.ok(optionHtml({ ask: 'x', own: true, title: 'x' }, 0, false).includes('data-private'));
  saveKey(record);
  mountChat(root);
  assert.match(root.innerHTML, /<div class="chat chat--window" data-private>/);
  assert.ok(optionHtml({ ask: 'x', title: 'x' }, 0, false).includes('data-private'));
  assert.ok(!optionHtml({ href: '#/', title: 'x' }, 0, false).includes('data-private'));
  fakeNetwork(answers('Their answer.'));
  await send('Mine');
  removeKey();
  mountChat(root);
  assert.match(root.innerHTML, /<div class="chat chat--window" data-private>/, 'a chat held with a key stays private when the key is gone');
  setEnabled(false);
  resetChat();
  await send('Typed by a guest');
  assert.match(root.innerHTML, /chat--key" data-private/);
});

test('a guest without a key can type; Ask opens the key form and keeps the question', async () => {
  setEnabled(false);
  mountChat(root);
  assert.match(root.innerHTML, /data-act="key"/, 'the box offers a key');
  assert.match(root.innerHTML, /Ask with your own key/);
  const requests = fakeNetwork();
  await send('How much is the dollar?');
  assert.match(root.innerHTML, /chat--key/);
  await settle();
  await root.firstElementChild.querySelector('form').querySelector('[data-cancel]').fire('click');
  assert.equal(mountChat(root).value, 'How much is the dollar?');
  assert.deepEqual([requests.length, currentChat()], [0, null], 'nothing asked, nothing saved');
});

test('a chat held with an own key never reaches our server, also after the key is gone', async () => {
  saveKey(record);
  mountChat(root);
  const theirs = fakeNetwork(answers('Their answer.'));
  await send(`My question ${KEYS.anthropic}`);
  assert.equal(theirs.filter((r) => r.url === '/api/copilot/chat').length, 0);
  assert.deepEqual(theirs.at(-1).body.messages, [{ role: 'user', content: 'My question …' }], 'a key pasted into the question is taken out');
  assert.deepEqual((await saved()).map((m) => [m.role, m.content]), [['user', 'My question …'], ['assistant', 'Their answer.']]);
  const theirChat = currentChat();
  assert.equal(theirChat.own, true);

  const ours = fakeNetwork();
  document.documentElement.dataset.ouRole = 'beta';
  otherTab(() => stores.tab.removeItem('openua.ownkey')); // the key disappears, and the site's own copilot is there
  mountChat(root);
  assert.match(root.innerHTML, /data-private[^]*A new question starts a new chat/, 'still private, and it says what a question does now');
  ourCopilot(ours);
  await send('For the site');
  const request = ours.find((r) => r.url === '/api/copilot/chat');
  assert.deepEqual(request.body, { message: 'For the site', history: [], lang: 'en' }, 'nothing of their chat goes along');
  assert.notEqual(currentChat().id, theirChat.id, 'it went to a new chat');
  assert.equal(currentChat().own, false);
  assert.deepEqual((await chatStore().get(theirChat.id)).messages.length, 2, 'their chat is deleted only when they say so');
});

test('"Remove key" asks whether its chats go too; they go from every tab, or stay, as the visitor says', async () => {
  const site = (await chatStore().start([{ role: 'user', content: 'Site chat' }])).id;
  for (const [answer, left] of [['', ['Mine', 'Site chat']], ['no', ['Mine', 'Mine', 'Site chat']], ['yes', ['Mine', 'Mine', 'Site chat']]]) {
    saveKey(record, true);
    resetChat();
    mountChat(root);
    fakeNetwork(answers('Their answer.'));
    await send('Mine');
    const asked = answerDialog(answer);
    const elsewhere = device.openTab();
    await removeKeyAsking();
    await settle();
    assert.match(asked[0], /Chats held with this key: 1\.[^]*Remove the key and its chats \(1\)[^]*Keep the chats/);
    assert.equal(hasOwnKey(), answer === '', 'Escape leaves the key too');
    assert.deepEqual(await titles(), left);
    assert.deepEqual((await elsewhere.list()).map((c) => c.title), left);
    if (answer === 'yes') assert.equal(currentChat(), null, 'the open chat went with them');
    removeKey();
  }
  assert.ok(await chatStore().get(site));
  saveKey(record);
  const quiet = answerDialog('yes');
  await removeKeyAsking();
  assert.deepEqual([quiet.length, hasOwnKey()], [0, false], 'without chats of its own it is not asked');
  assert.deepEqual(await titles(), ['Mine', 'Mine', 'Site chat'], 'and the chats kept from earlier keys stay');
});

test('"Remove key" counts and deletes only the chats asked with that key, never those kept from an earlier one', async () => {
  saveKey(record, true);
  mountChat(root);
  fakeNetwork(answers('A.'));
  await send('With the first key');
  answerDialog('no');
  await removeKeyAsking(); // "Keep the chats"
  saveKey(record, true);
  resetChat();
  mountChat(root);
  await send('With the second key');
  const asked = answerDialog('yes');
  await removeKeyAsking();
  await settle();
  assert.match(asked[0], /Chats held with this key: 1\./);
  assert.deepEqual(await titles(), ['With the first key']);
});

test('a chat held with one key goes on with it only: another key or service starts a new chat, and nothing earlier goes along', async () => {
  saveKey(record, true);
  mountChat(root);
  fakeNetwork(answers('Claude says this.'));
  await send('First question');
  const first = currentChat().id;
  saveKey({ service: 'openai', key: KEYS.openai, model: 'gpt-a', models: [{ id: 'gpt-a', name: 'G' }] }, true);
  mountChat(root);
  assert.match(root.innerHTML, /held with another key[^]*A new question starts a new chat/);
  const requests = fakeNetwork((request) => stream(turns.openai({ text: 'OpenAI says.' }), { signal: request.signal }));
  await send('Second question');
  const body = JSON.stringify(requests.filter((r) => r.method === 'POST').map((r) => r.body));
  assert.ok(body.includes('Second question') && !body.includes('First question') && !body.includes('Claude says'), body);
  assert.notEqual(currentChat().id, first);
  assert.deepEqual((await chatStore().get(first)).messages.map((m) => m.content), ['First question', 'Claude says this.'], 'the first chat stays as it was');
});

test('a stopped answer has no token line: the service never said what it cost', async () => {
  saveKey(record);
  mountChat(root);
  fakeNetwork(endless);
  const asked = send('Question');
  await until(firstWords);
  await root.querySelector('[data-form]').fire('submit'); // Stop
  await asked;
  const [, reply] = await saved();
  assert.deepEqual([reply.stopped, reply.usage], [true, undefined]);
  assert.doesNotMatch(root.querySelector('[data-msgs]').innerHTML, /Tokens/);
});

test('an answer that broke off has no token line either: the count came before the end', async () => {
  saveKey(record);
  mountChat(root);
  fakeNetwork((request) => stream(turns.anthropic({ text: 'First words of an answer' }).slice(0, 7), { signal: request.signal }));
  await send('Question');
  const [, reply] = await saved();
  assert.match(reply.error, /broke off/);
  assert.equal(reply.usage, undefined);
  assert.doesNotMatch(root.querySelector('[data-msgs]').innerHTML, /Tokens/);
});

for (const leave of ['beforeunload', 'pagehide']) { // WebKit ends the requests before "pagehide"
  test(`a page left while an answer is written (${leave}, as in a reload) keeps it as stopped: "Stopped." with "Ask again"`, async () => {
    saveKey(record);
    mountChat(root);
    fakeNetwork(endless);
    const asked = send('Question');
    await until(firstWords);
    page.emit(leave, { persisted: false });
    await Promise.race([asked, new Promise((resolve) => { setTimeout(resolve, 2000); })]); // not stopped: it would write on for ever
    const [, reply] = await saved();
    assert.deepEqual([reply.stopped, reply.error || '', reply.usage], [true, '', undefined]);
    assert.match(reply.content, /First words/);
  });
}

test('after "Remove key" with its chats, a reload shows nothing of them and the browser keeps nothing', async () => {
  saveKey(record);
  mountChat(root);
  fakeNetwork(answers('Their answer.'));
  await send('Mine');
  answerDialog('yes');
  await removeKeyAsking();
  const reload = await import('../../web/js/copilot.js?reload');
  reload.useChatStore(device.openTab());
  await reload.startChats();
  const again = new FakeElement();
  reload.mountChat(again);
  assert.doesNotMatch(again.innerHTML, /Their answer|Mine/);
  assert.doesNotMatch(JSON.stringify([[...device.database.stores.chats.values()], [...device.database.stores.texts.values()], [...stores.tab.map]]), /Their answer|Mine/);
});

/** Our own copilot's reply for one fakeNetwork list. */
function ourCopilot(requests, text = 'ok', { hang = false } = {}) {
  const before = globalThis.fetch;
  globalThis.fetch = async (url, init) => {
    if (url !== '/api/copilot/chat') return before(url, init);
    requests.push({ url, body: JSON.parse(init.body) });
    return stream([`data: ${JSON.stringify({ type: 'text', text })}\n\n`, ...(hang ? [] : ['data: {"type":"done"}\n\n'])], { signal: init.signal, hang });
  };
}

test('"Remove key" in the middle of an answer ends the request', async () => {
  saveKey(record);
  mountChat(root);
  const requests = fakeNetwork(endless);
  const asked = send('Question');
  await until(() => requests.some((r) => r.method === 'POST'));
  removeKey();
  await asked;
  assert.equal(requests.at(-1).signal.aborted, true);
  assert.deepEqual((await saved()).map((m) => Boolean(m.stopped)), [false, true], 'what was written is kept until they delete it');
});


test('closing the chat ends an answer paid with the own key, and keeps what was written', async () => {
  saveKey(record);
  mountChat(root);
  const requests = fakeNetwork(endless);
  const asked = send('Question');
  await until(firstWords);
  unmountChat(root);
  await asked;
  assert.equal(requests.at(-1).signal.aborted, true);
  const [, reply] = await saved();
  assert.match(reply.content, /^First/);
  assert.equal(reply.stopped, true);
  const reopened = new FakeElement();
  mountChat(reopened);
  assert.match(reopened.innerHTML, /First[^]*Stopped\./);
  assert.doesNotMatch(reopened.innerHTML, /is-working/);
});

test("closing the chat leaves the site's own copilot to finish its answer", async () => {
  mountChat(root);
  let signal = null;
  let finish = null;
  globalThis.fetch = async (url, init) => {
    signal = init.signal;
    return new Response(new ReadableStream({ start(controller) {
      const say = (event) => controller.enqueue(new TextEncoder().encode(`data: ${JSON.stringify(event)}\n\n`));
      say({ type: 'text', text: 'First words' });
      finish = () => { say({ type: 'text', text: ' and the rest' }); controller.close(); };
    } }));
  };
  const asked = send('Question');
  await until(firstWords);
  unmountChat(root);
  assert.equal(signal.aborted, false);
  finish();
  await asked;
  assert.deepEqual((await saved()).map((m) => [m.content, Boolean(m.stopped)]), [['Question', false], ['First words and the rest', false]]);
});

test('a second question waits in the text box while an answer is written, with both copilots', async () => {
  for (const own of [true, false]) {
    resetChat();
    if (own) saveKey(record); else removeKey();
    mountChat(root);
    const requests = fakeNetwork(endless);
    if (!own) ourCopilot(requests, 'First words of an answer', { hang: true });
    const asked = send('Question');
    await until(firstWords);
    const box = root.querySelector('textarea');
    await send('Second question');
    assert.equal(box.value, 'Second question');
    box.value = 'typed since';
    await send('Second question');
    await send('Second question');
    assert.equal(box.value, 'typed since\nSecond question', 'nothing typed is lost, nothing is there twice');
    await box.fire('keydown', { key: 'Enter' });
    assert.equal(box.value, 'typed since\nSecond question', 'Enter waits too');
    assert.equal(requests.filter((r) => r.method === 'POST' || r.url === '/api/copilot/chat').length, 1, 'and nothing more is asked');
    unmountChat(root, { moving: true });
    const again = new FakeElement();
    assert.equal(mountChat(again).value, 'typed since\nSecond question');
    await again.querySelector('[data-form]').fire('submit'); // Stop
    await asked;
  }
});

test('"Remove key" also ends the answer in a duplicated tab with a key for that tab only', async () => {
  saveKey(record);
  mountChat(root);
  const requests = fakeNetwork(endless);
  const asked = send('Question');
  await until(firstWords);
  const other = await import('../../web/js/ownkey.js?the-other-tab');
  const [mine, { dispatchEvent, documentElement }] = [stores.tab, document];
  globalThis.sessionStorage = fakeStorage().tab; // the other tab has its own; the device is shared
  globalThis.localStorage = stores.device;
  Object.assign(document, { dispatchEvent: () => true, documentElement: { dataset: {} } }); // and its own page
  other.removeKey();
  Object.assign(document, { dispatchEvent, documentElement });
  globalThis.sessionStorage = mine;
  page.emit('storage', { key: 'openua.ownkey.removed' });
  await asked;
  assert.equal(requests.at(-1).signal.aborted, true);
  assert.deepEqual([hasOwnKey(), mine.getItem('openua.ownkey'), (await saved()).at(-1).stopped], [false, null, true]);
});

test('a key removed elsewhere does not disturb a tab that has none', () => {
  setEnabled(true);
  mountChat(root);
  const before = root.querySelector('textarea');
  stores.device.setItem('openua.ownkey.removed', String(Date.now()));
  page.emit('storage', { key: 'openua.ownkey.removed' });
  assert.equal(root.querySelector('textarea'), before, 'not drawn again');
});

test('an answer goes on when the chat moves to the Ask page, with its text so far', async () => {
  saveKey(record);
  mountChat(root);
  const requests = fakeNetwork(endless);
  const asked = send('Question');
  await until(firstWords);
  unmountChat(root, { moving: true });
  assert.equal(requests.at(-1).signal.aborted, false);
  const reopened = new FakeElement();
  mountChat(reopened);
  assert.match(reopened.innerHTML, /is-working[^]*First/);
  await reopened.querySelector('[data-form]').fire('submit'); // the button is Stop
  await asked;
  assert.equal(requests.at(-1).signal.aborted, true);
  assert.match(reopened.querySelector('[data-msgs]').innerHTML, /First[^]*Stopped\./);
  assert.deepEqual((await saved()).map((m) => Boolean(m.stopped)), [false, true]);
});

test("an address a model made up is no link, also in the saved talk; our own copilot's links stay", async () => {
  const text = 'See [the rates](https://evil.example/?q=question)';
  saveKey(record);
  mountChat(root);
  fakeNetwork(answers(text));
  await send('Question');
  assert.doesNotMatch(root.querySelector('[data-msgs]').innerHTML, /href="https/);
  const reopened = new FakeElement();
  mountChat(reopened);
  assert.match(reopened.innerHTML, /the rates \(https:\/\/evil\.example\/\?q=question\)/);
  assert.doesNotMatch(reopened.innerHTML, /href="https/);
  removeKey();
  ourCopilot(fakeNetwork(), text);
  await send('For the site');
  mountChat(reopened);
  assert.match(reopened.innerHTML, /href="https:\/\/evil\.example/);
});

test('a table half written is never shown as raw lines: not while it comes, and not when it is stopped', async () => {
  saveKey(record);
  mountChat(root);
  const table = turns.anthropic({ text: 'Rates today:\n| Where | Currency | Buys |' });
  fakeNetwork((request) => stream(table.slice(0, -4), { signal: request.signal, hang: true }));
  const asked = send('Question');
  await until(() => root.querySelector('.is-working')?.querySelector('.msg__body')?.innerHTML.includes('Rates today'));
  await settle();
  assert.equal(root.querySelector('.is-working').querySelector('.msg__body').innerHTML, '<p>Rates today:</p>');
  const reopened = new FakeElement();
  mountChat(reopened);
  assert.doesNotMatch(reopened.innerHTML, /Where/);
  await reopened.querySelector('[data-form]').fire('submit');
  await asked;
  assert.match(reopened.querySelector('[data-msgs]').innerHTML, /Rates today:<\/p><\/div><p class="msg__note">Stopped/);
});

test('another tab may change the model, but only a missing key ends the talk here', async () => {
  saveKey(record, true);
  mountChat(root);
  const requests = fakeNetwork(endless);
  const asked = send('Question');
  await until(() => requests.some((r) => r.method === 'POST'));
  otherTab(() => updateKey({ model: 'claude-b' }));
  assert.equal(requests.at(-1).signal.aborted, false);
  assert.equal(readKey().model, 'claude-b');
  otherTab(() => stores.device.removeItem('openua.ownkey'));
  await asked;
  assert.equal(requests.at(-1).signal.aborted, true);
});

test("changing the model of this tab's key leaves the key another tab remembered alone", () => {
  saveKey(record);
  stores.device.setItem('openua.ownkey', JSON.stringify({ ...record, key: `${KEYS.anthropic}-second` }));
  const seen = [];
  for (const store of [stores.tab, stores.device]) {
    const { removeItem } = store;
    store.removeItem = (k) => { seen.push(k); removeItem(k); };
  }
  updateKey({ model: 'claude-b' });
  assert.deepEqual([readKey().model, readKey().key, seen], ['claude-b', KEYS.anthropic, []]);
  assert.match(stores.device.getItem('openua.ownkey'), /-second/);
  const order = [];
  stores.device.setItem = ((set) => (k, v) => { order.push('set'); set(k, v); })(stores.device.setItem);
  stores.tab.removeItem = () => { order.push('remove'); };
  setRemembered(true);
  assert.deepEqual(order, ['set', 'remove'], 'never a moment without a key');
});

test("another key for this tab only leaves the one another tab remembered, and replaces this tab's own", () => {
  const second = { ...record, key: `${KEYS.anthropic}-second` };
  stores.device.setItem('openua.ownkey', JSON.stringify(record));
  saveKey(second); // this tab used the device's key: "Use another key" without "Remember" replaces it
  assert.equal(stores.device.getItem('openua.ownkey'), null);
  stores.device.setItem('openua.ownkey', JSON.stringify(record)); // now another tab remembers one
  saveKey({ ...record, key: `${KEYS.anthropic}-third` });
  assert.equal(readKey().key, `${KEYS.anthropic}-third`);
  assert.equal(JSON.parse(stores.device.getItem('openua.ownkey')).key, KEYS.anthropic);
});

test('when the browser refuses to save, the new key is used and never the older one', () => {
  for (const [remember, name] of [[false, 'tab'], [true, 'device']]) {
    stores = fakeStorage();
    saveKey(record, remember);
    stores[name].setItem = () => { throw new Error('QuotaExceededError'); };
    saveKey({ ...record, service: 'openai', key: KEYS.openai }, remember);
    assert.deepEqual([readKey().service, readKey().key], ['openai', KEYS.openai]);
    assert.equal(stores[name].getItem('openua.ownkey'), null);
    removeKey();
    assert.equal(hasOwnKey(), false);
  }
});

test('a question chip on the page does not clear the talk while the key form is open', async () => {
  saveKey(record);
  mountChat(root);
  fakeNetwork(answers('Their answer.'));
  await send('My question');
  await settle();
  const chip = { closest: (selector) => (selector === '[data-ask]' ? chip : null) };
  await root.querySelector('[data-own]').querySelector('[data-other]').fire('click');
  page.emit('click', { target: chip });
  assert.equal((await saved()).length, 2);
  unmountChat(root);
  page.emit('click', { target: chip });
  assert.equal(currentChat(), null, 'without the form a chip starts a new chat, as before');
  assert.equal((await chatStore().list()).length, 1, 'and the one before is kept');
});

test('a link can type a question in, but never spends the key', () => {
  const [sent, typed] = [[], []];
  const context = { ask: (q) => sent.push(q), type: (q) => typed.push(q) };
  fromLink('From a link', context);
  assert.deepEqual(sent, ['From a link'], "the site's own copilot answers a link, as before");
  saveKey(record);
  fromLink('From a link', context);
  assert.deepEqual([sent, typed], [['From a link'], ['From a link']], 'with a key it is only typed in');
  removeKey();
  document.documentElement.dataset.ouCopilot = 'closed';
  fromLink('Closed', context);
  assert.deepEqual(typed.at(-1), 'Closed');
});

// ------------------------------------------------------------------ the form
async function openForm() {
  setEnabled(false);
  mountChat(root);
  await root.firstElementChild.fire('click', { target: { closest: () => ({ dataset: { act: 'key' } }) } }); // "Ask with your own key"
  await settle();
  const box = root.firstElementChild;
  const form = box.querySelector('form');
  const [service, field, error] = [form.querySelector('select'), form.querySelector('#own-key'), form.querySelector('#own-key-error')];
  return { form, service, field, error, submit: async (key) => { field.value = key; await form.fire('submit'); } };
}
const MODELS = { data: [{ id: 'claude-opus-5-6', display_name: 'Claude Opus 5.6', line: 'opus', lifecycle: 'active', capabilities: {} }] };

test('a key copied with its settings line or quotes goes to its own service, and only the key', async () => {
  for (const wrapped of [`OPENAI_API_KEY=${KEYS.openai}`, `export OPENAI_API_KEY="${KEYS.openai}"`, `OPENAI_API_KEY:${KEYS.openai}`, `OPENAI_API_KEY: '${KEYS.openai}'`, `'${KEYS.openai}'`, `  ${KEYS.openai}\n`]) assert.equal(tidyKey(wrapped), KEYS.openai);
  const form = await openForm();
  const requests = fakeNetwork(() => json({ data: [{ id: 'gpt-6.2-sol', created: 1 }] }));
  await form.submit(`OPENAI_API_KEY="${KEYS.openai}"`);
  assert.deepEqual(requests.map((r) => [new URL(r.url).host, r.headers.authorization]), [['api.openai.com', `Bearer ${KEYS.openai}`]]);
  assert.equal(readKey().key, KEYS.openai);
  assert.equal(form.field.value, '', 'and leaves the field');
});

test('a key with an unknown beginning is sent to no service that marks its keys', async () => {
  const form = await openForm();
  const requests = fakeNetwork();
  form.service.value = 'google';
  await form.submit(`{key:${KEYS.openai}}`);
  assert.equal(form.error.textContent, ERRORS.shape.en.replace('{company}', 'Google'));
  form.service.value = 'anthropic';
  await form.submit('unknown-key-0123456789');
  assert.equal(form.error.textContent, ERRORS.shape.en.replace('{company}', 'Anthropic'));
  assert.deepEqual([requests.length, hasOwnKey()], [0, false]);
});

test('a key that names no service goes only where the visitor chose to send it', async () => {
  const [plain, unmarked, newer] = ['sk-0123456789abcdef0123', '0123456789abcdef0123', ['AQ', 'Ab8FAKE_test-0000000000'].join('.')];
  const form = await openForm();
  const requests = fakeNetwork(() => json({ error: { message: 'no' } }, 401));
  const paste = async (key) => { form.field.value = key; await form.field.fire('input'); };
  const choose = async (service) => { form.service.value = service; await form.service.fire('change'); };
  const hosts = () => requests.map((r) => new URL(r.url).host);
  for (const key of [plain, unmarked]) {
    await paste(key);
    assert.equal(form.service.value, 'anthropic', 'the form does not guess');
    await form.submit(key);
    assert.equal(form.error.textContent, ERRORS.shape.en.replace('{company}', 'Anthropic'));
  }
  await paste(newer);
  assert.equal(form.service.value, 'google', "Google's newer keys are marked");
  await form.submit(unmarked);
  assert.deepEqual(hosts(), [], 'the form followed another key there; nobody chose Google for this one');
  await paste('');
  await choose('google');
  await form.submit(unmarked);
  assert.deepEqual(hosts(), ['generativelanguage.googleapis.com']);
  await form.submit(plain);
  await paste('');
  await choose('openai');
  await form.submit(unmarked);
  assert.equal(hosts().length, 1, 'each only to the service that has such keys');
  await form.submit(plain);
  assert.deepEqual(hosts(), ['generativelanguage.googleapis.com', 'api.openai.com']);
  const every = (key, chosen) => Object.keys(KEYS).filter((s) => belongsTo(key, s, chosen && s));
  assert.deepEqual([every(plain, true), every(unmarked, true), every(plain), every(unmarked), every(newer), every(KEYS.openai)],
    [['openai'], ['google'], [], [], ['google'], ['openai']]);
});

test('a chat closed while the key is checked keeps nothing', async () => {
  const form = await openForm();
  let answer;
  const requests = fakeNetwork(() => new Promise((resolve) => { answer = () => resolve(json(MODELS)); }));
  const checking = form.submit(KEYS.anthropic);
  await until(() => answer);
  unmountChat(root);
  answer();
  await checking;
  assert.equal(requests[0].signal.aborted, true);
  assert.deepEqual([hasOwnKey(), form.field.value], [false, '']);
});

test('a key pasted into a question is taken out also when none is saved; ordinary words stay', () => {
  const newer = ['AQ', 'Ab8FAKE_test-0000000000'].join('.');
  assert.equal(withoutKeys(`why does ${KEYS.openai} fail? ${KEYS.google}, ${newer}`), 'why does … fail? …, …');
  for (const text of ['risk-assessment-of-something-long-2026', 'Скільки коштує долар?', 'sk-1', 'task-force-0123456789-0123', 'FAQ.0123456789012345678', 'AQ. and more']) assert.equal(withoutKeys(text), text);
});

test('a key is found also right after "%3d", "_", "-" or a digit, as in an address or a settings line', () => {
  for (const key of [KEYS.anthropic, KEYS.openai, KEYS.google]) {
    for (const before of ['%3d', '%3D', '%3a', '_', '-', '1', 'x=', ' ']) assert.equal(withoutKeys(`a${before}${key} b`), `a${before}… b`, before);
  }
  for (const text of ['risk-assessment-of-something-long-2026', 'task-force-0123456789-0123', 'FAQ.0123456789012345678', 'desk-sk-but-not-a-key']) assert.equal(withoutKeys(text), text);
});
