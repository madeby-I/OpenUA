// Where a visitor's own key is kept: this tab by default, this device when asked, nowhere after "Remove".
import assert from 'node:assert/strict';
import { beforeEach, test } from 'node:test';

import { KEYS, fakeStorage } from './helpers/fake_services.mjs';

fakeStorage();
globalThis.document = { documentElement: { dataset: {} }, dispatchEvent: () => true };
const { SERVICES, hasOwnKey, isRemembered, looksLikeKey, modelName, readKey, removeKey, saveKey, serviceOf, setRemembered, updateKey } = await import('../../web/js/ownkey.js');
const { copilotClosed } = await import('../../web/js/ui.js');

const record = { service: 'anthropic', key: KEYS.anthropic, model: 'claude-b', models: [{ id: 'claude-a', name: 'A' }, { id: 'claude-b', name: 'B' }] };
let stores;
beforeEach(() => { removeKey(); stores = fakeStorage(); });

test('a key stays in this tab unless the visitor asks to remember it', () => {
  saveKey(record);
  assert.equal(stores.tab.map.size, 1);
  assert.equal(stores.device.map.size, 0, 'nothing on the device');
  assert.equal(isRemembered(), false);
  assert.equal(readKey().key, KEYS.anthropic);
  assert.equal(modelName(readKey()), 'B');
});

test('"Remember" moves it to the device and back, never to both', () => {
  saveKey(record, true);
  assert.deepEqual([stores.tab.map.size, stores.device.map.size, isRemembered()], [0, 1, true]);
  setRemembered(false);
  assert.deepEqual([stores.tab.map.size, stores.device.map.size, isRemembered()], [1, 0, false]);
  setRemembered(true);
  updateKey({ model: 'claude-a' });
  assert.deepEqual([stores.tab.map.size, stores.device.map.size, readKey().model], [0, 1, 'claude-a'], 'the model choice is kept in the same place');
});

test('"Remove key" clears the tab and the device, and the page says no more that a key is in use', () => {
  saveKey(record, true);
  stores.tab.setItem('openua.ownkey', stores.device.getItem('openua.ownkey'));
  assert.equal(document.documentElement.dataset.ouKey, '1', 'only the fact, never the key');
  removeKey();
  assert.deepEqual([stores.tab.map.size, hasOwnKey(), document.documentElement.dataset.ouKey], [0, false, undefined]);
  const [[name, when], ...more] = [...stores.device.map];
  assert.deepEqual([name, more], ['openua.ownkey.removed', []], 'only when it was removed');
  assert.match(when, /^\d{13}$/);
});

test('a removed key is not used again by any tab that still holds a copy, also one that was closed or asleep', () => {
  saveKey(record);
  const copy = stores.tab.getItem('openua.ownkey'); // "Duplicate tab" copies it
  removeKey();
  stores.tab.setItem('openua.ownkey', copy); // that tab wakes up, or is opened again
  assert.equal(readKey(), null);
  assert.equal(stores.tab.getItem('openua.ownkey'), null, 'and the copy is wiped');
  saveKey(record);
  assert.equal(readKey().key, KEYS.anthropic, 'the same key can be given again at once');
  updateKey({ model: 'claude-a', at: 1 });
  assert.equal(readKey().model, 'claude-a');
});

test('a clock that was set back loses no new key and revives no removed one', () => {
  const { now } = Date;
  try {
    saveKey(record);
    const copy = stores.tab.getItem('openua.ownkey');
    Date.now = () => now() - 3_600_000;
    removeKey();
    stores.tab.setItem('openua.ownkey', copy);
    assert.equal(readKey(), null);
    saveKey(record);
    assert.equal(readKey().key, KEYS.anthropic);
  } finally { Date.now = now; }
});

test('each key has its own moment, also two saved in one millisecond or after the clock went back: chats know their key', () => {
  const { now } = Date;
  try {
    Date.now = () => 1_800_000_000_000;
    saveKey(record);
    const first = readKey().saved;
    saveKey({ ...record, key: KEYS.openai, service: 'openai' });
    assert.ok(readKey().saved > first, 'the second key in the same millisecond');
    const second = readKey().saved;
    Date.now = () => 1_700_000_000_000;
    saveKey(record);
    assert.ok(readKey().saved > second, 'a clock set back');
  } finally { Date.now = now; }
});

test('a browser that blocks storage keeps the key for this page only', () => {
  fakeStorage({ blocked: true });
  saveKey(record, true);
  assert.equal(readKey().key, KEYS.anthropic);
  removeKey();
  assert.equal(readKey(), null);
});

test('a damaged or foreign saved value is no key', () => {
  for (const bad of ['', '{', '[]', '{"service":"evil","key":"0123456789ab","models":[{"id":"a","name":"A"}]}', '{"service":"constructor","key":"0123456789ab"}',
    '{"service":"openai","key":"has space 123","models":[{"id":"a","name":"A"}]}', '{"service":"openai","key":"0123456789ab","models":[]}']) {
    stores.tab.setItem('openua.ownkey', bad);
    assert.equal(readKey(), null, bad);
  }
});

test('the first letters of a key name its service, so it never goes to another company', () => {
  for (const [service, key] of Object.entries(KEYS)) assert.equal(serviceOf(key), service);
  for (const other of ['sk-0123456789abcdef', 'gsk_0123456789abcdef']) assert.equal(serviceOf(other), '', 'other companies have such keys too');
  assert.equal(serviceOf('0123456789abcdef'), '');
  assert.deepEqual([looksLikeKey('short'), looksLikeKey('sk-ant key with spaces'), looksLikeKey('ключ-0123456789'), looksLikeKey(KEYS.openai)], [false, false, false, true]);
  for (const { page } of Object.values(SERVICES)) assert.match(page, /^https:\/\//);
});

test('where the site has no copilot for the reader, a saved key opens it, and removing the key closes it', () => {
  document.documentElement.dataset.ouCopilot = 'closed';
  assert.equal(copilotClosed(), true);
  saveKey(record);
  assert.equal(copilotClosed(), false);
  removeKey();
  assert.equal(copilotClosed(), true);
  delete document.documentElement.dataset.ouCopilot;
});
