// When OpenUA's own lists do not load, the visitor is told so and their service is not asked (nothing is spent).
import assert from 'node:assert/strict';
import { test } from 'node:test';

import { KEYS, SITE, fakeNetwork } from './helpers/fake_services.mjs';

globalThis.document = { documentElement: { dataset: {} } };
const { setLang } = await import('../../web/js/i18n.js');
const { answer } = await import('../../web/js/ownkey/agent.js');
const { ERRORS } = await import('../../web/js/ownkey/words.js');

test('our own pages do not load', async () => {
  setLang('en');
  delete SITE['/api/hubs'];
  const requests = fakeNetwork();
  const seen = [];
  await answer({ record: { service: 'openai', key: KEYS.openai, model: 'm', models: [{ id: 'm', name: 'M' }] }, message: 'x', history: [], signal: new AbortController().signal, emit: (e) => seen.push(e) });
  assert.deepEqual(seen, [{ type: 'error', error: ERRORS.site.en }, { type: 'done' }]);
  assert.ok(requests.every((r) => r.url.startsWith('/api/')));
});
