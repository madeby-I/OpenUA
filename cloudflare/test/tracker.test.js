// The tracker (/t.js) and a visitor's own key: nothing of a conversation held with it is ever recorded.
// The script runs here as in a browser, on a very small page; every batch it would send is read back.
import assert from 'node:assert/strict';
import { readFile } from 'node:fs/promises';
import { test } from 'node:test';
import vm from 'node:vm';

const SOURCE = await readFile(new URL('../public/t.js', import.meta.url), 'utf8');
const KEY = ['sk', 'ant', 'test-FAKE-0000000000'].join('-'); // made up; joined so scripts/check_public.py stays quiet
const NEW_GOOGLE_KEY = ['AQ', 'Ab8FAKE_test-0000000000'].join('.');
const QUESTION = 'my private question';

class Element {
  constructor(tag, attributes = {}, parent = null, text = '') {
    Object.assign(this, { nodeType: 1, tagName: tag.toUpperCase(), attributes, parent, innerText: text, textContent: text, value: '', id: attributes.id || '', type: attributes.type || '' });
    this.classList = (attributes.class || '').split(' ').filter(Boolean);
    this.placeholder = attributes.placeholder || '';
  }
  getAttribute(name) { return this.attributes[name] ?? null; }
  matches(selector) {
    return selector.split(',').some((part) => {
      const [, tag, id, cls, attribute, value] = part.trim().match(/^([a-z]*)(?:#([\w-]+))?(?:\.([\w-]+))?(?:\[([\w-]+)(?:="([^"]*)")?\])?/);
      return (tag || id || cls || attribute) && (!tag || this.tagName === tag.toUpperCase()) && (!id || this.id === id) && (!cls || this.classList.includes(cls))
        && (!attribute || (attribute in this.attributes && (value === undefined || this.attributes[attribute] === value)));
    });
  }
  closest(selector) { return this.matches(selector) ? this : this.parent?.closest(selector) || null; }
  querySelector() { return null; }
}

/** Run the tracker on a page. Returns the page's handles and `sent()`: everything it recorded, as one text. */
function page({ hash = '#/', dataset = {}, saved = {}, heading = 'Copilot' } = {}) {
  const listeners = {};
  const on = (type, handler) => { (listeners[type] ||= []).push(handler); };
  const bodies = [];
  const timers = [];
  const input = new Element('input', { id: 'cmdk-input' });
  const storage = (values) => Object.assign(Object.create({ getItem(k) { return this[k] ?? null; }, setItem(k, v) { this[k] = v; } }), values);
  const location = { hash, search: '', host: 'openua.example.dev' };
  const document = {
    documentElement: { dataset: { ouRole: 'beta', ...dataset }, lang: 'en', scrollHeight: 1000 }, cookie: '', title: 'OpenUA', referrer: '', hidden: false, readyState: 'complete',
    addEventListener: on, getElementById: (id) => (id === 'cmdk-input' ? input : null), querySelector: (s) => (s === '#view h1' ? { textContent: heading } : null), querySelectorAll: () => [],
  };
  const context = {
    document, location, Element, URLSearchParams, URL, Blob, Map, Date, JSON, Math, Intl, console,
    localStorage: storage({ ou_notice_v1: '1', ...saved }), sessionStorage: storage({}), navigator: { language: 'en', sendBeacon: () => false },
    crypto: { getRandomValues: (b) => b }, innerWidth: 1200, innerHeight: 800, scrollY: 0, performance: { getEntriesByType: () => [] }, devicePixelRatio: 1, getSelection: () => 'x'.repeat(7),
    fetch: async (url, options) => { bodies.push(options.body.text()); return new Response(); }, addEventListener: on, setInterval: () => 0, clearTimeout: () => {}, setTimeout: (f) => { timers.push(f); return timers.length; },
  };
  context.window = context;
  context.top = context;
  vm.runInNewContext(SOURCE, context);
  const fire = (type, event = {}) => (listeners[type] || []).forEach((f) => f(event));
  return {
    document, location, input, fire,
    click: (target) => fire('click', { target, clientX: 10, clientY: 10, pageY: 10 }),
    async sent() {
      timers.splice(0).forEach((f) => f());
      fire('pagehide');
      const events = (await Promise.all(bodies)).flatMap((body) => JSON.parse(body).events);
      return { events, types: events.map((e) => e.type), text: JSON.stringify(events) };
    },
  };
}

const chat = new Element('div', { class: 'chat', 'data-private': '' });
const keyForm = new Element('div', { class: 'chat chat--key', 'data-private': '' });

test('typing, pasting and clicking in the key form leaves no trace', async () => {
  const p = page({ hash: '#/ask', dataset: { ouCopilot: 'closed' } });
  const field = new Element('input', { id: 'own-key', type: 'password' }, keyForm);
  field.value = KEY;
  for (const type of ['input', 'keydown', 'paste', 'change', 'focusin']) p.fire(type, { target: field, key: 'Enter' });
  for (let i = 0; i < 4; i += 1) p.click(field);
  p.click(new Element('button', { type: 'submit' }, keyForm, 'Continue'));
  const { text, types } = await p.sent();
  assert.ok(!text.includes(KEY) && !text.includes('own-key') && !text.includes('Continue'));
  assert.ok(!types.includes('click') && !types.includes('rage'));
  assert.ok(types.includes('pageview'), 'the page view itself is recorded');
});

for (const [how, options] of [['marked on the page', { dataset: { ouKey: '1' } }], ['only in storage yet (a slow page)', { saved: { 'openua.ownkey': JSON.stringify({ key: KEY }) } }]]) {
  test(`with a key ${how}, no question is recorded: not a click, the address, the ⌘K text or an error`, async () => {
    const p = page({ hash: `#/ask?q=${encodeURIComponent(QUESTION)}`, ...options });
    p.click(new Element('p', {}, chat, QUESTION));
    p.click(new Element('button', { class: 'chip', 'data-ask': QUESTION }, null, QUESTION));
    p.input.value = QUESTION;
    p.fire('input', { target: p.input });
    p.fire('keydown', { target: p.input, key: 'Enter' });
    p.fire('error', { message: `${QUESTION} ${KEY}`, filename: '/js/main.js', lineno: 3 });
    p.fire('unhandledrejection', { reason: new Error(`${QUESTION} ${KEY}`) });
    p.fire('copy');
    const { text, types, events } = await p.sent();
    assert.ok(!decodeURIComponent(text).includes(QUESTION), text);
    assert.ok(!text.includes(KEY));
    assert.ok(!types.includes('search') && !types.includes('click'));
    assert.deepEqual(events.filter((e) => e.type === 'pageview').map((e) => [e.label, e.data.query]), [['Copilot', '']]);
    assert.equal(types.filter((type) => type === 'error').length, 2, 'that an error happened is still known');
    assert.deepEqual(events.filter((e) => e.type === 'copy').map((e) => e.value), [7]);
  });
}

test("a tester on the site's own copilot is recorded as before", async () => {
  const p = page({ hash: '#/ask?q=dollar' });
  p.click(new Element('button', { class: 'chip', 'data-ask': 'How much is the dollar?' }, null, 'How much is the dollar?'));
  p.click(new Element('button', { type: 'submit' }, new Element('div', { class: 'chat' }), 'Ask'));
  p.input.value = 'pension';
  p.fire('keydown', { target: p.input, key: 'Enter' });
  p.fire('error', { message: 'x is not a function', filename: '/js/main.js', lineno: 3 });
  p.fire('unhandledrejection', { reason: new Error('late') });
  const { events } = await p.sent();
  const seen = events.filter((e) => ['pageview', 'click', 'search', 'error'].includes(e.type)).map((e) => [e.type, e.label, e.data?.query]);
  assert.deepEqual(seen, [['click', 'How much is the dollar?', undefined], ['click', 'Ask', undefined], ['search', 'pension', undefined],
    ['error', 'x is not a function', undefined], ['error', 'Unhandled: late', undefined], ['pageview', 'Copilot', 'q=dollar']]);
});

test('a saved chat is never recorded: not its address, its title, the list of chats or their search', async () => {
  const id = 'k3v9q0x2m7c1r8t5w4zb';
  for (const ownKey of [false, true]) {
    const p = page({ hash: `#/ask/${id}`, dataset: ownKey ? { ouKey: '1' } : {} });
    const list = new Element('section', { class: 'chats', 'data-private': '' });
    const bar = new Element('div', { class: 'cwbar__list', 'data-private': '' });
    p.click(new Element('a', { class: 'chatrow__main', href: `#/ask/${id}` }, list, QUESTION));
    p.click(new Element('a', { class: 'cwbar__chat', href: `#/ask/${id}` }, bar, QUESTION));
    p.click(new Element('button', { class: 'cwtop__name' }, new Element('div', { class: 'cwtop__title', 'data-private': '' }), QUESTION));
    p.click(new Element('a', { class: 'cwbar__link', href: '#/ask/chats' }, null, 'Chats'));
    p.click(new Element('a', { class: 'link', href: `#/ask/${id}` }, null, 'Open'));
    const search = new Element('input', { type: 'search', placeholder: 'Search chats' }, list);
    search.value = QUESTION;
    p.fire('input', { target: search });
    p.fire('keydown', { target: search, key: 'Enter' });
    p.location.hash = `#/ask/${id.split('').reverse().join('')}`;
    p.fire('hashchange');
    const { text, events } = await p.sent();
    assert.ok(!text.includes(id) && !text.includes(id.split('').reverse().join('')) && !text.includes(QUESTION), text);
    assert.ok(events.filter((e) => e.route).every((e) => ['/ask'].includes(e.route)), 'every route is /ask');
    assert.deepEqual(events.filter((e) => e.type === 'click').map((e) => [e.label, e.href]), [['Chats', '#/ask'], ['Open', '#/ask']]);
  }
});

test('a key pasted into the search before it is saved is not recorded, also not by a click on its line', async () => {
  const p = page({ hash: '#/' });
  p.input.value = `${KEY} dollar`;
  p.fire('keydown', { target: p.input, key: 'Enter' });
  p.click(new Element('button', { class: 'cmdk__item' }, null, `Ask the copilot: «${KEY}»`));
  const { events, text } = await p.sent();
  assert.deepEqual(events.filter((e) => e.type === 'search').map((e) => e.label), ['… dollar']);
  assert.deepEqual(events.filter((e) => e.type === 'click').map((e) => e.label), ['Ask the copilot: «…»']);
  assert.ok(!text.includes(KEY));
});

test("a key in the address, a link or a page's title is not recorded, also not Google's newer kind", async () => {
  for (const key of [KEY, NEW_GOOGLE_KEY]) {
    for (const hash of [`#/ask?q=${key}`, `#/data?q=${encodeURIComponent(`my ${key}`)}`, `#/s/${key}`]) {
      const p = page({ hash, heading: `Results for ${key}` });
      p.input.value = key;
      p.fire('keydown', { target: p.input, key: 'Enter' });
      p.click(new Element('a', { href: hash }, null, 'Open'));
      p.fire('error', { message: `bad ${key}`, filename: `/js/main.js?${key}`, lineno: 3 });
      const { text, types } = await p.sent();
      assert.ok(!text.includes(key) && !text.includes(key.slice(-12)), text);
      assert.deepEqual(types.filter((type) => ['click', 'search', 'pageview', 'error', 'leave'].includes(type)).sort(), ['click', 'error', 'leave', 'pageview', 'search']);
    }
  }
});

test('the tracker knows a key by the same rule as the portal', async () => {
  const rule = (source) => source.match(/const KEY_IN_TEXT = (.+);/)[1];
  assert.equal(rule(SOURCE), rule(await readFile(new URL('../../web/js/ownkey.js', import.meta.url), 'utf8')));
});

test('a search typed while our copilot is closed is not recorded: it may become a question for an own key', async () => {
  const p = page({ hash: '#/', dataset: { ouCopilot: 'closed' } });
  p.input.value = QUESTION;
  p.fire('input', { target: p.input });
  p.fire('keydown', { target: p.input, key: 'Enter' });
  const { text, types } = await p.sent();
  assert.ok(!types.includes('search') && !text.includes(QUESTION), text);
  const open = page({ hash: '#/' });
  open.input.value = 'pension';
  open.fire('keydown', { target: open.input, key: 'Enter' });
  assert.ok((await open.sent()).types.includes('search'), 'with our copilot there, as before');
});

test('a key is masked also right after "%3d", "_", "-" or a digit in an address', async () => {
  for (const before of ['%3d', '%3D', '_', '-', '1']) {
    const p = page({ hash: `#/data?q=a${before}${KEY}` });
    p.click(new Element('a', { href: `#/s/x${before}${KEY}` }, null, 'Open'));
    const { text } = await p.sent();
    assert.ok(!text.includes(KEY.slice(-12)), `${before}: ${text}`);
  }
});

test("a click on a question or an answer in a chat records nothing of its text", async () => {
  const p = page({ hash: '#/ask' });
  const turn = new Element('div', { class: 'turn-q', 'data-private': '' }, new Element('div', { class: 'chat' }));
  p.click(new Element('p', {}, new Element('div', { class: 'msg msg--user' }, turn), QUESTION));
  const { text } = await p.sent();
  assert.ok(!text.includes(QUESTION), text);
});
