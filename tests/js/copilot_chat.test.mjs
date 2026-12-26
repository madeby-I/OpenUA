// The chat's own logic: Stop on the site's copilot, and which earlier turns go to whom.
import assert from 'node:assert/strict';
import { test } from 'node:test';

import { fakeStorage, stream } from './helpers/fake_services.mjs';

fakeStorage();
globalThis.document = { documentElement: { dataset: {} }, addEventListener: () => {}, dispatchEvent: () => true };
globalThis.window = { addEventListener: () => {} };
const { askServer, earlierTurns } = await import('../../web/js/copilot.js');
const { setLang } = await import('../../web/js/i18n.js');
setLang('en');

test("Stop closes the request to the site's own copilot, so the server stops as well", async () => {
  const run = new AbortController();
  let signal = null;
  let closed = false;
  globalThis.fetch = async (url, init) => {
    assert.equal(url, '/api/copilot/chat');
    assert.deepEqual(JSON.parse(init.body), { message: 'Hi', history: [], lang: 'en' });
    signal = init.signal;
    return stream(['data: {"type":"text","text":"One "}\n\n', 'data: {"type":"text","text":"two"}\n\n'], { signal, hang: true, onCancel: () => { closed = true; } });
  };
  let text = '';
  const emit = (event) => { text += event.text; if (text === 'One two') run.abort(); };
  await assert.rejects(askServer({ message: 'Hi', history: [], signal: run.signal, emit }), { name: 'AbortError' });
  assert.deepEqual([signal.aborted, closed, text], [true, true, 'One two']);
});

test("a talk held with the visitor's own key never goes to our server, nor the other way round", () => {
  const history = [
    { role: 'user', content: 'ours' }, { role: 'assistant', content: 'our answer' },
    { role: 'user', content: 'theirs', own: true }, { role: 'assistant', content: 'their answer', own: true },
    { role: 'user', content: 'failed', own: true }, { role: 'assistant', content: '', error: 'x', own: true },
  ];
  assert.deepEqual(earlierTurns(history, false, 1000), [{ role: 'user', content: 'ours' }, { role: 'assistant', content: 'our answer' }]);
  assert.deepEqual(earlierTurns(history, true, 1000), [{ role: 'user', content: 'theirs' }, { role: 'assistant', content: 'their answer' }]);
  assert.deepEqual(earlierTurns(history, true, 10), [], 'no room: nothing rather than half a turn');
});

test('at most twelve earlier messages are sent, beginning with a question', () => {
  const long = Array.from({ length: 31 }, (_, i) => ({ role: i % 2 ? 'assistant' : 'user', content: `m${i}`, own: true }));
  const sent = earlierTurns(long.slice(0, 30), true, 50_000);
  assert.deepEqual([sent.length, sent[0].role, sent.at(-1).content], [12, 'user', 'm29']);
});
