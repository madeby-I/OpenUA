// The list of saved chats: "Delete all" deletes what it says, and is there only when it means every chat.
import assert from 'node:assert/strict';
import { beforeEach, test } from 'node:test';

import { browser } from './helpers/fake_chats.mjs';
import { FakeElement, fakePage } from './helpers/fake_page.mjs';
import { fakeStorage } from './helpers/fake_services.mjs';

fakePage();
document.removeEventListener = () => {};
fakeStorage();
const { useChatStore } = await import('../../web/js/copilot.js');
const { openChats } = await import('../../web/js/chats.js');
const { mountChatList } = await import('../../web/js/chatlist.js');
const { setLang } = await import('../../web/js/i18n.js');
setLang('en');

const SEARCH_WAIT_MS = 300; // the list searches once the typing pauses (250 ms)
const pause = (ms) => new Promise((resolve) => { setTimeout(resolve, ms); });
let device;
let store;
let asked;
let answer;
let whileAsking; // something that happens while the question is open

beforeEach(() => {
  device = browser({}, openChats);
  store = device.openTab();
  useChatStore(store);
  asked = [];
  answer = 'yes';
  whileAsking = null;
  document.body = { append() {} };
  document.createElement = () => Object.assign(new FakeElement(), { remove() {}, showModal() { asked.push(this.innerHTML); this.returnValue = answer; Promise.resolve(whileAsking?.()).then(() => this.fire('close')); } });
});

async function list(...titles) {
  for (const title of titles) await store.start([{ role: 'user', content: title }, { role: 'assistant', content: `About ${title}` }]);
  const root = new FakeElement();
  const handle = mountChatList(root, { full: true });
  await pause(20);
  return { root, handle, section: root.firstElementChild, button: () => root.firstElementChild.querySelector('[data-remove-all]') };
}

test('while a search is on there is no "Delete all", and pressing it anyway deletes nothing', async () => {
  const { section, button, handle } = await list('Diesel prices', 'Dollar rate', 'Grants', 'Tenders');
  const find = section.querySelector('input');
  find.value = 'diesel';
  await find.fire('input');
  await pause(SEARCH_WAIT_MS);
  assert.equal(button().hidden, true);
  await button().fire('click'); // a style that shows it after all
  assert.deepEqual([asked.length, (await store.list()).length], [0, 4]);
  handle.unmount();
});

test('with no chats there is no "Delete all"', async () => {
  const { button, handle } = await list();
  assert.equal(button().hidden, true);
  await button().fire('click');
  assert.equal(asked.length, 0);
  handle.unmount();
});

test('the number in the question is the number deleted, also when a chat came in after the list was drawn', async () => {
  const { button, handle } = await list('One', 'Two');
  await device.openTab().start([{ role: 'user', content: 'Three, from another tab' }]);
  await button().fire('click');
  await pause(20);
  assert.match(asked[0], /Delete all chats \(3\)\?/);
  assert.deepEqual(await store.list(), []);
  handle.unmount();
});

test('a chat saved in another tab while the question is open is not deleted with the others', async () => {
  const { button, handle } = await list('One', 'Two');
  whileAsking = () => device.openTab().start([{ role: 'user', content: 'Saved while asking' }]);
  await button().fire('click');
  await pause(20);
  assert.match(asked[0], /Delete all chats \(2\)\?/);
  assert.deepEqual((await store.list()).map((c) => c.title), ['Saved while asking']);
  handle.unmount();
});

test('"Cancel" deletes nothing', async () => {
  const { button, handle } = await list('One', 'Two');
  answer = 'no';
  await button().fire('click');
  await pause(20);
  assert.equal((await store.list()).length, 2);
  handle.unmount();
});
