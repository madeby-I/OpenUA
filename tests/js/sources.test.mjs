// A source's "last checked" time is the later of its own row and the small list sent with every push (web/js/sources.js).
import assert from 'node:assert/strict';
import { test } from 'node:test';

const answers = {
  '/api/sources/nbu': { id: 'nbu', state: { last_success_at: '2026-12-24T22:37:09.641841' } },
  '/api/sources?fields=brief': {
    fields: ['id', 'name', 'name_uk', 'publisher', 'category', 'tags', 'off', 'records', 'updated'], publishers: [['NBU', 'НБУ']],
    reasons: [{ uk: 'Сайт відмовляє кожному клієнту.', en: 'The site refuses every client.' }],
    rows: [['nbu', 'Rates', 'Курси', 0, 'finance', [], null, 45, '2026-12-24T22:37:09'], ['silent', 'Old', 'Старе', 0, 'finance', [], null, 0, null],
      ['refused', 'Gone', 'Нема', 0, 'finance', [], 0, 0, null]],
  },
  '/api/checks': { nbu: '2026-12-25T03:37' },
};
let checksDown = false;
globalThis.fetch = async (path) => {
  if (!(path in answers) || (checksDown && path === '/api/checks')) return new Response('{}', { status: 404 });
  return new Response(JSON.stringify(answers[path]));
};
const fresh = () => import(`../../web/js/sources.js?${Math.random()}`);

test('the source page and the full list show the latest check', async () => {
  const { loadSource, loadSources } = await fresh();
  assert.equal((await loadSource('nbu')).state.last_success_at, '2026-12-25T03:37');
  const [nbu, silent] = await loadSources();
  assert.equal(nbu.state.last_success_at, '2026-12-25T03:37');
  assert.equal(silent.state.last_success_at, null);
});

test('a newer time in the row itself wins', async () => {
  answers['/api/sources/later'] = { id: 'later', state: { last_success_at: '2026-12-25T04:00:00' } };
  answers['/api/checks'].later = '2026-12-25T03:37';
  const { loadSource } = await fresh();
  assert.equal((await loadSource('later')).state.last_success_at, '2026-12-25T04:00:00');
});

test('a copy without the list still opens the page', async () => {
  checksDown = true;
  answers['/api/sources/alone'] = { id: 'alone', state: { last_success_at: null } };
  const { get, forget } = await import('../../web/js/api.js');
  assert.ok(get);
  forget('/api/checks');
  const { loadSource } = await fresh();
  assert.equal((await loadSource('alone')).id, 'alone');
});

test('a switched-off source carries its own reason from the list and from its page, in both languages', async () => {
  globalThis.document = { documentElement: {} };
  const { loadSources, neverChecked, offNote, offReason } = await fresh();
  const { setLang } = await import('../../web/js/i18n.js');
  const sources = await loadSources();
  const refused = sources.find((s) => s.id === 'refused');
  assert.equal(offReason(sources.find((s) => s.id === 'nbu')), null);
  setLang('en');
  assert.equal(offNote(refused), 'Switched off. The site refuses every client.');
  setLang('uk');
  assert.equal(offNote(refused), 'Вимкнено. Сайт відмовляє кожному клієнту.');
  const page = { id: 'refused', policy: { shown: false, off: 'refused', reason: { uk: 'Причина.', en: 'Reason.' } } };
  assert.equal(offNote(page), 'Вимкнено. Причина.');
  const masked = { id: 'tenders', policy: { shown: true, off: null, reason: { uk: 'Приховано.', en: 'Hidden.' } } };
  assert.equal(offNote(masked), null);
  assert.equal(offReason({ id: 'old-copy', state: {} }), null); // a list without the column
  assert.equal(neverChecked(page), '—'); // never pulled, so never "not yet"
  assert.equal(neverChecked(masked), 'ще ні');
});
