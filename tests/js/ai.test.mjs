// The "Copy for your AI" button: copies the exact prompt, says so, and says so when it could not.
import assert from 'node:assert/strict';
import { test } from 'node:test';

globalThis.document = { documentElement: {} };
const { setLang } = await import('../../web/js/i18n.js');
const { PROMPT, aiCard, bindAiCard } = await import('../../web/js/ai.js');

function page() {
  const button = { textContent: '', addEventListener(_, fn) { this.click = fn; } };
  const status = { textContent: '' };
  return { button, status, querySelector: (s) => (s === '[data-copy-ai]' ? button : status) };
}

test('the card shows what will be copied, in both languages', () => {
  setLang('uk');
  assert.match(aiCard(), /Скопіювати для свого ШІ/);
  setLang('en');
  const card = aiCard();
  assert.match(card, /Copy for your AI/);
  assert.ok(card.includes(PROMPT.replaceAll("'", '&#39;')));
});

test('a click copies the prompt and the button says what to do next', async (t) => {
  t.mock.timers.enable({ apis: ['setTimeout'] });
  setLang('en');
  const view = page();
  let copied;
  bindAiCard(view, async (text) => { copied = text; return true; });
  await view.button.click();
  assert.equal(copied, PROMPT);
  assert.match(view.button.textContent, /^Copied\. Paste it into Claude Code or Codex$/);
  assert.equal(view.status.textContent, view.button.textContent);
  t.mock.timers.tick(6000);
  assert.equal(view.button.textContent, 'Copy for your AI');
});

test('a browser that refuses to copy is not reported as success', async (t) => {
  t.mock.timers.enable({ apis: ['setTimeout'] });
  setLang('en');
  const view = page();
  bindAiCard(view, async () => false);
  await view.button.click();
  assert.match(view.button.textContent, /did not work/);
});
