// The question asked before anything is deleted: where the keyboard goes when it closes.
import assert from 'node:assert/strict';
import { test } from 'node:test';

import { FakeElement, fakePage } from './helpers/fake_page.mjs';

fakePage();
const { choose } = await import('../../web/js/dialog.js');

/** A browser's <dialog>, answered `value` as soon as it is shown. Returns the focus calls, in order. */
function dialogs(value) {
  const focused = [];
  document.body = { append() {}, isConnected: true, focus() { focused.push('the page'); } }; // as in a browser: the page is always there
  document.createElement = () => Object.assign(new FakeElement(), { remove() {}, showModal() { this.returnValue = value; this.fire('close'); } });
  const element = (name, connected = true) => ({ name, isConnected: connected, focus() { focused.push(name); } });
  return { focused, element };
}

test('when it closes, the keyboard goes back where it was, or to the place given when that is gone', async () => {
  for (const value of ['no', '', 'yes']) {
    const { focused, element } = dialogs(value);
    document.activeElement = element('menu item, removed with its menu', false);
    await choose({ title: 'Delete?', yes: 'Delete', no: 'Cancel', back: element('the row\'s menu button') });
    assert.deepEqual(focused, ["the row's menu button"], value);
    document.activeElement = element('the button pressed');
    await choose({ title: 'Delete?', yes: 'Delete', no: 'Cancel' });
    assert.deepEqual(focused, ["the row's menu button", 'the button pressed']);
  }
});

test('a menu item removed before the question leaves the focus on the page: it goes to the chat named instead', async () => {
  for (const value of ['no', '']) {
    const { focused, element } = dialogs(value);
    document.activeElement = document.body; // the menu closed before the question: the browser put the focus on the page
    await choose({ title: 'Delete?', yes: 'Delete', no: 'Cancel', back: element("the chat's name") });
    assert.deepEqual(focused, ["the chat's name"], value);
  }
});

test('the place to go back to is looked up when the question closes: the list may have been drawn again meanwhile', async () => {
  const { focused, element } = dialogs('no');
  document.activeElement = document.body;
  await choose({ title: 'Delete?', yes: 'Delete', no: 'Cancel', back: () => element('the name, drawn again') });
  assert.deepEqual(focused, ['the name, drawn again']);
});

test('in Safari a clicked menu item never had the focus, its page did: it still goes to the chat named', async () => {
  const { focused, element } = dialogs('no');
  document.activeElement = element('the page\'s main part, focused by Safari on the click');
  await choose({ title: 'Delete?', yes: 'Delete', no: 'Cancel', back: () => element("the chat's name") });
  assert.deepEqual(focused, ["the chat's name"]);
});
