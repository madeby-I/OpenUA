// The full window (#/ask): a visitor of the site before saved chats, with its one conversation, finds it open.
import assert from 'node:assert/strict';
import { test } from 'node:test';

import { browser } from './helpers/fake_chats.mjs';
import { FakeElement, fakePage } from './helpers/fake_page.mjs';
import { fakeStorage } from './helpers/fake_services.mjs';

fakePage();
const stores = fakeStorage();
const address = { hash: '#/ask' };
const moves = [];
Object.assign(globalThis.window, { matchMedia: () => ({ matches: false, addEventListener() {}, removeEventListener() {} }) });
Object.assign(globalThis.document, { removeEventListener() {}, documentElement: { dataset: {}, classList: { add() {}, remove() {} } } });
globalThis.location = address;
globalThis.history = {
  state: null,
  pushState(_, __, hash) { moves.push(['push', hash]); address.hash = hash; },
  replaceState(_, __, hash) { moves.push(['replace', hash]); address.hash = hash; },
};
const copilot = await import('../../web/js/copilot.js');
const { openChats } = await import('../../web/js/chats.js');
const { askWindow } = await import('../../web/js/askwin.js');
const { setLang } = await import('../../web/js/i18n.js');
setLang('en');

const OLD = [{ role: 'user', content: 'Old question' }, { role: 'assistant', content: 'Old answer' }];

/** A tab of today's live site: its one conversation in sessionStorage, as that site keeps it. */
function oldTab() {
  const map = new Map([['openua.chat', JSON.stringify(OLD)]]);
  return { map, get length() { return map.size; }, key: (i) => [...map.keys()][i], getItem: (k) => map.get(k) ?? null, setItem: (k, v) => map.set(k, v), removeItem: (k) => map.delete(k) };
}

async function openWindow(first) {
  copilot.resetChat();
  moves.length = 0;
  address.hash = '#/ask';
  const device = browser({}, openChats);
  copilot.useChatStore(device.openTab({ tab: oldTab() }));
  const target = new FakeElement();
  const win = askWindow(target, { switchLang() {} });
  if (first === 'window') { await win.go(['ask']); await copilot.startChats({ where: 'ask' }); } else { await copilot.startChats({ where: 'ask' }); await win.go(['ask']); }
  return { win, target };
}

for (const first of ['chats', 'window']) {
  test(`#/ask opens the old conversation, not an empty chat (${first === 'chats' ? 'it was carried over before the window drew' : 'the window drew first'})`, async () => {
    const { win, target } = await openWindow(first);
    const chat = copilot.currentChat();
    assert.equal(chat?.title, 'Old question');
    assert.match(target.querySelector('[data-askwin]').querySelector('[data-body]').innerHTML, /Old answer/);
    assert.equal(address.hash, `#/ask/${chat.id}`, 'it has its own address');
    assert.deepEqual(moves.map(([how]) => how), ['replace'], 'in place of #/ask: Back does not return to an empty chat');
    await win.go(['ask']); // #/ask once more: a new chat, as always
    assert.equal(copilot.currentChat(), null);
    win.unmount();
  });
}

test('#/ask with an ordinary saved chat open is a new chat, as before', async () => {
  copilot.resetChat();
  address.hash = '#/ask';
  copilot.useChatStore(browser({}, openChats).openTab());
  const { id } = await copilot.chatStore().start(OLD);
  await copilot.openChat(id);
  const win = askWindow(new FakeElement(), { switchLang() {} });
  await win.go(['ask']);
  assert.equal(copilot.currentChat(), null);
  win.unmount();
  assert.ok(stores.tab, 'storage in place');
});
