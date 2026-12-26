// The list of models each service offers, and what the visitor reads when a service refuses: always our own
// words, because a service's text can repeat part of the key.
import assert from 'node:assert/strict';
import { afterEach, test } from 'node:test';

import { HOSTS, KEYS, fakeNetwork, json, stream, turns } from './helpers/fake_services.mjs';

globalThis.document = { documentElement: { dataset: {} } };
const { setLang } = await import('../../web/js/i18n.js');
const { SERVICES } = await import('../../web/js/ownkey.js');
const { answer } = await import('../../web/js/ownkey/agent.js');
const { ServiceError, listModels, refusalCode, spelled } = await import('../../web/js/ownkey/providers.js');
const { ERRORS, FORM, STATUS } = await import('../../web/js/ownkey/words.js');
const realFetch = globalThis.fetch;
afterEach(() => { globalThis.fetch = realFetch; });
setLang('en');

const LISTS = {
  anthropic: { data: [
    { id: 'claude-opus-5-6', display_name: 'Claude Opus 5.6', line: 'opus', lifecycle: 'active', capabilities: { effort: { supported: true } } },
    { id: 'claude-sonnet-5-6', display_name: 'Claude Sonnet 5.6', line: 'sonnet', lifecycle: 'active', capabilities: { effort: { supported: true } } },
    { id: 'claude-opus-5-5', display_name: 'Claude Opus 5.5', line: 'opus', lifecycle: 'deprecated', capabilities: {} },
    { id: 'claude-old-1', display_name: 'Claude Old', line: 'opus', lifecycle: 'retired', capabilities: {} }] },
  openai: { data: ['gpt-4o', 'gpt-6.2-sol', 'gpt-6-sol', 'gpt-6.3-astra', 'gpt-5.5-pro', 'gpt-6-luna-2026-07-01', 'gpt-realtime-2', 'gpt-image-2', 'gpt-audio', 'gpt-5-codex', 'gpt-5-chat-latest',
    'gpt-oss-120b', 'text-embedding-3-large', 'whisper-1', 'o3', 'ft:gpt-6-luna:x'].map((id, i) => ({ id, created: id === 'gpt-6.2-sol' ? 900 : 100 + i })) },
  google: { data: ['gemini-3.8-flash', 'gemini-helium', 'gemini-4-neon', 'gemini-4-live', 'gemini-3-image', 'gemini-embedding-2', 'gemini-tts-1', 'gemini-robotics-er', 'nano-banana-pro', 'lyria-3', 'gemini-1.5-pro']
    .map((id) => ({ id: `models/${id}` })) },
  openrouter: { data: [
    { id: 'z/zeta', name: 'Zeta', created: 5, supported_parameters: ['tools'], architecture: { output_modalities: ['text'] } },
    { id: 'anthropic/claude-opus-5.6', name: 'Anthropic: Claude Opus 5.6', created: 9, supported_parameters: ['tools', 'reasoning'], architecture: { output_modalities: ['text'] } },
    { id: 'anthropic/claude-opus-5.5', name: 'Anthropic: Claude Opus 5.5', created: 7, supported_parameters: ['tools', 'reasoning'], architecture: { output_modalities: ['text'] } },
    { id: 'anthropic/claude-opus-5.6:batch', name: 'Batch', created: 99, supported_parameters: ['tools'], architecture: { output_modalities: ['text'] } },
    { id: 'a/draws', name: 'Draws', created: 5, supported_parameters: ['tools'], architecture: { output_modalities: ['text', 'image'] } },
    { id: 'a/no-tools', name: 'No tools', created: 5, supported_parameters: ['temperature'], architecture: { output_modalities: ['text'] } }] },
};

test('only models that chat and use tools are offered, and one of them is chosen', async () => {
  const wanted = {
    anthropic: ['claude-opus-5-6', ['claude-opus-5-6', 'claude-sonnet-5-6', 'claude-opus-5-5']],
    openai: ['gpt-6.2-sol', ['gpt-6.2-sol', 'gpt-6.3-astra', 'gpt-6-sol']],
    google: ['gemini-helium', ['gemini-3.8-flash', 'gemini-helium', 'gemini-4-neon']],
    openrouter: ['anthropic/claude-opus-5.6', ['anthropic/claude-opus-5.5', 'anthropic/claude-opus-5.6', 'z/zeta']],
  };
  for (const [service, [model, ids]] of Object.entries(wanted)) {
    fakeNetwork(() => json(LISTS[service]));
    const list = await listModels(service, KEYS[service]);
    assert.equal(list.model, model);
    assert.deepEqual(list.models.map((m) => m.id), ids);
    assert.ok(list.models.every((m) => m.name && !m.name.startsWith('models/')));
  }
  assert.deepEqual([spelled('gpt-6.2-sol'), spelled('gemini-3.8-flash')], ['GPT-6.2 Sol', 'Gemini 3.8 Flash']);
});

test('a key is checked at its own service; the public list of OpenRouter is asked without it', async () => {
  for (const service of Object.keys(KEYS)) {
    const requests = fakeNetwork(() => json(LISTS[service]));
    await listModels(service, KEYS[service]);
    assert.ok(requests.every((r) => r.url.startsWith(`${HOSTS[service]}/`) && !r.url.includes(KEYS[service])));
    const withKey = requests.filter((r) => JSON.stringify(r.headers).includes(KEYS[service])).map((r) => new URL(r.url).pathname);
    assert.deepEqual(withKey, [{ anthropic: '/v1/models', openai: '/v1/models', google: '/v1beta/openai/models', openrouter: '/api/v1/key' }[service]]);
  }
});

test('a key with no usable model is refused in our words', async () => {
  fakeNetwork(() => json({ data: [{ id: 'whisper-1' }] }));
  await assert.rejects(listModels('openai', KEYS.openai), (e) => e instanceof ServiceError && e.code === 'none');
});

// Real refusals of the four services (their documentation, and calls with a made-up key).
const REFUSALS = [
  ['anthropic', 401, { error: { type: 'authentication_error', message: 'invalid x-api-key' } }, 'key'],
  ['anthropic', 401, { error: { type: 'authentication_error', message: 'CORS requests are not allowed for this Organization' } }, 'browser'],
  ['anthropic', 402, { error: { type: 'billing_error', message: '…' } }, 'credit'],
  ['anthropic', 400, { error: { type: 'invalid_request_error', message: 'Your credit balance is too low to access the Anthropic API.' } }, 'credit'],
  ['anthropic', 429, { error: { type: 'rate_limit_error', details: { error_code: 'enforced_spend_limit_reached' } } }, 'credit'],
  ['anthropic', 429, { error: { type: 'rate_limit_error', message: '…' } }, 'rate'],
  ['anthropic', 404, { error: { type: 'not_found_error' } }, 'model'],
  ['anthropic', 403, { error: { type: 'permission_error' } }, 'denied'],
  ['openai', 401, { error: { code: 'invalid_api_key', message: `Incorrect API key provided: ${KEYS.openai}.` } }, 'key'],
  ['openai', 429, { error: { code: 'credit_balance_exhausted', type: 'insufficient_quota' } }, 'credit'],
  ['openai', 429, { error: { code: 'slow_down' } }, 'rate'],
  ['openai', 404, { error: { code: 'model_not_found' } }, 'model'],
  ['openai', 403, { error: { code: 'unsupported_country_region_territory' } }, 'denied'],
  ['google', 400, [{ error: { code: 400, status: 'INVALID_ARGUMENT', message: 'Please pass a valid API key' } }], 'key'],
  ['google', 429, [{ error: { code: 429, status: 'RESOURCE_EXHAUSTED' } }], 'rate'],
  ['google', 400, [{ error: { code: 400, message: 'User location is not supported for the API use.' } }], 'denied'],
  ['openrouter', 401, { error: { code: 401, message: 'No auth credentials found' } }, 'key'],
  ['openrouter', 402, { error: { code: 402, message: 'Insufficient credits' } }, 'credit'],
  ['google', 400, [{ error: { code: 400, status: 'INVALID_ARGUMENT', message: 'Invalid Auth key.' } }], 'key'],
  // Too long for the model, and a model whose own limit is below what we ask for: "try again" would not help.
  ['anthropic', 400, { error: { type: 'invalid_request_error', message: 'prompt is too long: 215000 tokens > 200000 maximum' } }, 'context'],
  ['anthropic', 400, { error: { type: 'invalid_request_error', message: 'input length and `max_tokens` exceed context limit: 196000 + 8000 > 200000, decrease input length or `max_tokens` and try again' } }, 'context'],
  ['anthropic', 413, { error: { type: 'request_too_large', message: 'Request exceeds the maximum size' } }, 'context'],
  ['anthropic', 400, { error: { type: 'invalid_request_error', message: 'max_tokens: 8000 > 4096, which is the maximum allowed number of output tokens for this model' } }, 'small'],
  ['openai', 400, { error: { code: 'context_length_exceeded', message: 'Your input exceeds the context window of this model. Please adjust your input and try again.' } }, 'context'],
  ['openai', 429, { error: { code: 'rate_limit_exceeded', type: 'tokens', message: 'Request too large for gpt-6.2-sol on tokens per min (TPM): Limit 30000, Requested 45000.' } }, 'context'],
  ['openai', 400, { error: { code: 'integer_above_max_value', param: 'max_output_tokens', message: "Invalid 'max_output_tokens': integer above maximum value. Expected a value <= 4096, but got 8000 instead." } }, 'small'],
  ['google', 400, [{ error: { code: 400, status: 'INVALID_ARGUMENT', message: 'The input token count (1200000) exceeds the maximum number of tokens allowed (1048576).' } }], 'context'],
  ['google', 400, [{ error: { code: 400, status: 'INVALID_ARGUMENT', message: 'Unable to submit request because it has a maxOutputTokens value of 8000 but the supported range is from 1 (inclusive) to 4097 (exclusive).' } }], 'small'],
  ['openrouter', 400, { error: { code: 400, message: "This endpoint's maximum context length is 8192 tokens. However, you requested about 12000 tokens (4000 of text input, 8000 in the output)." } }, 'context'],
  ['openrouter', 400, { error: { code: 400, message: 'Provider returned error', metadata: { raw: '{"error":{"message":"max_tokens is too large: 8000. This model supports at most 4096 completion tokens"}}' } } }, 'small'],
  ['openrouter', 402, { error: { code: 402, message: 'This request requires more credits, or fewer max_tokens. You requested up to 8000 tokens, but can only afford 1200.' } }, 'credit'],
  ['openrouter', 500, 'not json at all', 'down'],
];

const record = (service) => ({ service, key: KEYS[service], model: 'm', models: [{ id: 'm', name: 'M' }] });
async function ask(service, reply) {
  const requests = fakeNetwork(reply);
  const seen = [];
  await answer({ record: record(service), message: 'x', history: [], signal: new AbortController().signal, emit: (e) => seen.push(e) });
  return { seen, asked: requests.filter((r) => r.url.startsWith('https:')).length, errors: seen.filter((e) => e.type === 'error').map((e) => e.error) };
}

test('every refusal becomes one of our own sentences, and never repeats the service or the key', async () => {
  for (const [service, status, body, code] of REFUSALS) {
    if (status !== 500) assert.equal(refusalCode(status, body), code, `${service} ${status} ${code}`);
    const headers = status === 500 ? { 'retry-after': '0.01' } : {};
    const { seen, errors } = await ask(service, () => json(body, status, headers));
    assert.deepEqual(errors, [ERRORS[code].en.replaceAll('{company}', SERVICES[service].company)]);
    assert.ok(!JSON.stringify(seen).includes(KEYS[service].slice(0, 12)));
  }
});

test('a service that is briefly busy is asked once more; a refused key or an empty account is not', async () => {
  const busy = await ask('anthropic', (r, n) => (n === 1 ? json({ error: { type: 'overloaded_error' } }, 529, { 'retry-after': '0.01' }) : stream(turns.anthropic({ text: 'Hi' }))));
  assert.deepEqual([busy.asked, busy.errors], [2, []]);
  assert.equal((await ask('openai', () => json({ error: { code: 'invalid_api_key' } }, 401))).asked, 1);
  assert.equal((await ask('openai', () => json({ error: { code: 'insufficient_quota' } }, 429, { 'retry-after': '0.01' }))).asked, 1);
  assert.equal((await ask('openai', () => json({ error: { code: 'rate_limit_exceeded', message: 'Request too large' } }, 429, { 'retry-after': '0.01' }))).asked, 1);
  assert.equal((await ask('openai', () => json({ error: { code: 'slow_down' } }, 429, { 'retry-after': '600' }))).asked, 1, 'nobody waits ten minutes');
});

test('errors that come inside a stream are ours too', async () => {
  const events = {
    anthropic: 'data: {"type":"error","error":{"type":"overloaded_error","message":"SECRET"}}\n\n',
    openai: 'data: {"type":"response.failed","response":{"error":{"code":"server_error","message":"SECRET"}}}\n\n',
    google: 'data: {"error":{"code":503,"message":"SECRET"}}\n\n',
    openrouter: 'data: {"error":{"code":502,"message":"SECRET"},"choices":[{"delta":{},"finish_reason":"error"}]}\n\n',
  };
  for (const [service, event] of Object.entries(events)) {
    const { seen, errors } = await ask(service, () => stream([event]));
    assert.deepEqual(errors, [ERRORS.down.en.replace('{company}', SERVICES[service].company)]);
    assert.ok(!JSON.stringify(seen).includes('SECRET'));
  }
  const long = await ask('openai', () => stream(['data: {"type":"response.failed","response":{"error":{"code":"context_length_exceeded","message":"SECRET"}}}\n\n']));
  assert.deepEqual(long.errors, [ERRORS.context.en]);
  const garbage = await ask('openai', () => stream([`data: Incorrect key ${KEYS.openai}\n\n`]));
  assert.deepEqual(garbage.errors, [ERRORS.cut.en]);
});

test('no connection says so', async () => {
  const { errors } = await ask('google', () => { throw new TypeError(`Failed to fetch ${KEYS.google}`); });
  assert.deepEqual(errors, ["Can't reach Google. Check your connection."]);
});

test('every sentence and label is written in Ukrainian and in English', () => {
  for (const [name, text] of [...Object.entries(ERRORS), ...Object.entries(STATUS)]) {
    assert.ok(text.uk && text.en, name);
    assert.match(text.uk, /[а-яіїєґ]/i, name);
    assert.doesNotMatch(text.en, /[а-яіїєґ]/i, name);
    assert.deepEqual([...text.uk.matchAll(/\{\w+\}/g)].map(String), [...text.en.matchAll(/\{\w+\}/g)].map(String), name);
  }
  assert.deepEqual(Object.keys(FORM.uk), Object.keys(FORM.en));
});
