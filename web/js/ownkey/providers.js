// The four services a visitor's own key can belong to, spoken to straight from the browser. Each one
// offers the same two things: listModels(key) and conversation(...), whose turns stream text and tool calls.
//
// Formats, from the services' own documentation (December 2026):
//   Claude       POST /v1/messages            (anthropic-version 2026-10-21, thinking blocks sent back unchanged)
//   OpenAI       POST /v1/responses           (its newest models refuse tools on /chat/completions)
//   Gemini       POST /chat/completions       (the OpenAI-compatible address; tool calls carry a signature back)
//   OpenRouter   POST /chat/completions       (reasoning_details sent back in order)
//
// Safety: the key goes only into a request header, to the service it belongs to. What a service writes in an
// error can repeat part of the key, so its words never leave this file: every failure becomes a ServiceError
// with one of our own codes, and the page shows its own text for it.

const RETRY_MS = 1_500;
const LONGEST_WAIT_MS = 8_000;
const MAX_TOKENS = 8_000; // as the site's own copilot: thinking and answer together

/** A failure by our own code (words.js has the text for each): key, credit, rate, model, none, denied, browser, … */
export class ServiceError extends Error {
  constructor(code) {
    super(code);
    this.name = 'ServiceError';
    this.code = code;
  }
}

// ------------------------------------------------------------------ requests
const parseJson = (text) => { try { return JSON.parse(text); } catch (_) { return null; } };

const OUT_OF_CREDIT = new Set(['insufficient_quota', 'credit_balance_exhausted', 'organization_spend_limit_exceeded',
  'project_spend_limit_exceeded', 'api_key_spend_limit_exceeded', 'organization_usage_limit_exceeded', 'enforced_spend_limit_reached',
  'billing_error', 'billing_hard_limit_reached']);

const TOO_LONG = /context.?(length|window|limit)|(prompt|input|request) (is )?too (long|large)|input token count/i;
const ANSWER_LIMIT = /max_?((output|completion)_?)?tokens|maxOutputTokens/i; // our MAX_TOKENS is more than the model can write

/** Our code for a refused request. The service's text is read here to tell cases apart, and goes no further. */
export function refusalCode(status, body) {
  const error = (Array.isArray(body) ? body[0] : body)?.error || {};
  const codes = [error.code, error.type, error.details?.error_code].map((c) => String(c ?? ''));
  const text = [error.message, error.metadata?.raw].filter(Boolean).map(String).join(' '); // raw: what OpenRouter's own source said
  if (/CORS requests are not allowed/.test(text)) return 'browser'; // Claude: the organization blocks browsers
  if (status === 402 || codes.some((c) => OUT_OF_CREDIT.has(c)) || /credit balance|usage limits/i.test(text)) return 'credit';
  if (status === 401 || (status === 400 && /API key|Auth key/i.test(text))) return 'key'; // Gemini answers a wrong key with 400
  if (status === 404 || codes.includes('model_not_found')) return 'model';
  if (status === 403 || /location is not supported/i.test(text)) return 'denied';
  if (status === 429 && !/request too large/i.test(text)) return 'rate'; // too large for the key's limit: waiting does not help
  if (status === 413 || codes.includes('context_length_exceeded') || TOO_LONG.test(text)) return 'context';
  if (ANSWER_LIMIT.test(text)) return 'small';
  return 'down';
}

const isStop = (error, signal) => Boolean(signal?.aborted) || error?.name === 'AbortError';

function pause(ms, signal) {
  return new Promise((resolve, reject) => {
    const stop = () => { clearTimeout(timer); reject(new DOMException('stopped', 'AbortError')); };
    const timer = setTimeout(() => { signal?.removeEventListener('abort', stop); resolve(); }, ms);
    signal?.addEventListener('abort', stop, { once: true });
  });
}

/** One more try for a service that is briefly busy. Nothing was generated yet, so nothing is paid twice. */
function waitBeforeRetry(response) {
  if (![429, 500, 502, 503, 529].includes(response.status)) return 0;
  const asked = Number(response.headers.get('retry-after')) * 1000;
  if (response.status === 429 && !asked) return 0; // no hint: a used-up limit, waiting will not help
  const wait = asked || RETRY_MS;
  return wait <= LONGEST_WAIT_MS ? wait : 0;
}

/** fetch() to a service. Never follows a redirect (the key would go along) and sends no cookies or address. */
async function call(url, { headers, body, signal } = {}) {
  for (let attempt = 0; ; attempt += 1) {
    let response;
    try {
      response = await fetch(url, {
        method: body ? 'POST' : 'GET',
        headers: { ...headers, ...(body ? { 'content-type': 'application/json' } : {}) },
        body: body ? JSON.stringify(body) : undefined,
        signal, mode: 'cors', credentials: 'omit', cache: 'no-store', redirect: 'error', referrerPolicy: 'no-referrer',
      });
    } catch (error) {
      if (isStop(error, signal)) throw error;
      throw new ServiceError('network');
    }
    if (response.ok) return response;
    const refused = refusalCode(response.status, parseJson(await response.text().catch(() => '')));
    const wait = attempt === 0 && refused !== 'credit' && refused !== 'context' ? waitBeforeRetry(response) : 0;
    if (!wait) throw new ServiceError(refused);
    await pause(wait, signal);
  }
}

async function getJson(url, headers, signal) {
  const response = await call(url, { headers, signal });
  const data = parseJson(await response.text().catch(() => ''));
  if (!data) throw new ServiceError('down');
  return data;
}

/** The JSON of each server-sent event. Comments, pings and "[DONE]" are skipped; a line that is not JSON ends it. */
export async function* events(response, signal) {
  const reader = response.body.getReader();
  const decoder = new TextDecoder();
  let rest = '';
  try {
    for (;;) {
      let part;
      try {
        part = await reader.read();
      } catch (error) {
        if (isStop(error, signal)) throw error;
        throw new ServiceError('cut');
      }
      rest += part.done ? `${decoder.decode()}\n\n` : decoder.decode(part.value, { stream: true });
      const blocks = rest.split(/\r?\n\r?\n/);
      rest = blocks.pop();
      for (const block of blocks) {
        const data = block.split(/\r?\n/).filter((line) => line.startsWith('data:')).map((line) => line.slice(5).trim()).join('\n');
        if (!data || data === '[DONE]') continue;
        const event = parseJson(data);
        if (!event) throw new ServiceError('cut');
        yield event;
      }
      if (part.done) return;
    }
  } finally {
    reader.cancel().catch(() => {}); // stopped or failed half-way: tell the service nobody is reading
  }
}

/** A tool call's input: the object, or null when the model wrote something that is not a JSON object. */
function toolInput(text) {
  if (!text) return {};
  const input = parseJson(text);
  return input && typeof input === 'object' && !Array.isArray(input) ? input : null;
}

// A turn gives {text, calls: [{id, name, input}], end: 'answer' | 'tools' | 'length' | 'refused'}, and reports
// its tokens as soon as they are known, so a stopped or broken answer still shows what it cost. With
// `tools: false` the model must answer: the tools stay listed (the conversation refers to them), but are off.
const usageOf = (input, output, cached) => ({ input: input || 0, output: output || 0, cached: cached || 0 });

// ------------------------------------------------------------------ Claude
const CLAUDE = 'https://api.anthropic.com/v1';
const claudeHeaders = (key) => ({ 'x-api-key': key, 'anthropic-version': '2026-10-21', 'anthropic-dangerous-direct-browser-access': 'true' });

function claudeConversation({ key, model, system, tools, turns }) {
  const messages = [...turns];
  const request = {
    model: model.id, max_tokens: MAX_TOKENS, stream: true, tools,
    system: [
      { type: 'text', text: system.fixed, cache_control: { type: 'ephemeral' } }, // rules and map: the same for every question
      { type: 'text', text: system.now },
    ],
    cache_control: { type: 'ephemeral' }, // and what this question has read so far, between its rounds
    ...(model.effort ? { output_config: { effort: 'medium' } } : {}),
  };
  return {
    async turn({ onText, onUsage, signal, tools: mayUse = true }) {
      const body = { ...request, messages, ...(mayUse ? {} : { tool_choice: { type: 'none' } }) };
      const response = await call(`${CLAUDE}/messages`, { headers: claudeHeaders(key), body, signal });
      const content = [];
      const inputs = [];
      let usage = {};
      let stop = '';
      const spent = (more) => {
        usage = { ...usage, ...more };
        onUsage(usageOf((usage.input_tokens || 0) + (usage.cache_creation_input_tokens || 0) + (usage.cache_read_input_tokens || 0),
          usage.output_tokens, usage.cache_read_input_tokens));
      };
      for await (const event of events(response, signal)) {
        const block = content[event.index];
        const { delta } = event;
        if (event.type === 'message_start') spent(event.message?.usage);
        else if (event.type === 'content_block_start') { content[event.index] = { ...event.content_block }; inputs[event.index] = ''; }
        else if (event.type === 'content_block_delta' && block) {
          if (delta.type === 'text_delta') { block.text += delta.text; onText(delta.text); }
          else if (delta.type === 'input_json_delta') inputs[event.index] += delta.partial_json;
          else if (delta.type === 'thinking_delta') block.thinking = (block.thinking || '') + delta.thinking;
          else if (delta.type === 'signature_delta') block.signature = (block.signature || '') + delta.signature;
        } else if (event.type === 'message_delta') { stop = delta?.stop_reason || stop; spent(event.usage); }
        else if (event.type === 'error') throw new ServiceError(refusalCode(0, event));
        else if (event.type === 'message_stop') break;
      }
      if (!stop) throw new ServiceError('cut');
      const calls = [];
      content.forEach((block, i) => {
        if (block.type !== 'tool_use') return;
        const input = toolInput(inputs[i]);
        block.input = input || {};
        calls.push({ id: block.id, name: block.name, input });
      });
      messages.push({ role: 'assistant', content: content.filter(Boolean) });
      const end = { refusal: 'refused', max_tokens: 'length', model_context_window_exceeded: 'length' }[stop] || (calls.length ? 'tools' : 'answer');
      return { text: content.filter((b) => b?.type === 'text').map((b) => b.text).join(''), calls, end };
    },
    results(list) {
      messages.push({ role: 'user', content: list.map((r) => ({ type: 'tool_result', tool_use_id: r.id, content: r.content, ...(r.error ? { is_error: true } : {}) })) });
    },
  };
}

async function claudeModels(key, signal) {
  const { data } = await getJson(`${CLAUDE}/models?limit=1000`, claudeHeaders(key), signal);
  return (data || []).filter((m) => String(m.id).startsWith('claude-') && m.lifecycle !== 'retired')
    .map((m) => ({ id: m.id, name: m.display_name || m.id, line: m.line || '', effort: Boolean(m.capabilities?.effort?.supported) }));
}

// ------------------------------------------------------------------ OpenAI
const OPENAI = 'https://api.openai.com/v1';
const bearer = (key) => ({ authorization: `Bearer ${key}` });

function openaiConversation({ key, model, system, tools, turns }) {
  const input = [...turns];
  const request = {
    model: model.id, max_output_tokens: MAX_TOKENS, stream: true,
    store: false, // the conversation is not kept at OpenAI; its reasoning then travels with the items below
    instructions: `${system.fixed}\n\n${system.now}`,
    tools: tools.map((t) => ({ type: 'function', name: t.name, description: t.description, parameters: t.input_schema, strict: false })),
  };
  return {
    async turn({ onText, onUsage, signal, tools: mayUse = true }) {
      const body = { ...request, input, ...(mayUse ? {} : { tool_choice: 'none' }) };
      const response = await call(`${OPENAI}/responses`, { headers: bearer(key), body, signal });
      const items = [];
      let text = '';
      let refused = false;
      let last = null;
      for await (const event of events(response, signal)) {
        if (event.type === 'response.output_text.delta') { text += event.delta; onText(event.delta); }
        else if (event.type === 'response.refusal.delta') refused = true;
        else if (event.type === 'response.output_item.done') items.push(event.item);
        else if (event.type === 'error') throw new ServiceError(refusalCode(0, { error: event }));
        else if (event.type === 'response.failed') throw new ServiceError(refusalCode(0, event.response));
        else if (event.type === 'response.completed' || event.type === 'response.incomplete') { last = event.response || {}; break; }
      }
      if (!last) throw new ServiceError('cut');
      const { usage, incomplete_details: why } = last;
      onUsage(usageOf(usage?.input_tokens, usage?.output_tokens, usage?.input_tokens_details?.cached_tokens));
      const calls = items.filter((i) => i.type === 'function_call').map((i) => ({ id: i.call_id, name: i.name, input: toolInput(i.arguments) }));
      input.push(...items); // reasoning, text and calls, in the order they came
      const end = refused || why?.reason === 'content_filter' ? 'refused' : why ? 'length' : calls.length ? 'tools' : 'answer';
      return { text, calls, end };
    },
    results(list) {
      input.push(...list.map((r) => ({ type: 'function_call_output', call_id: r.id, output: r.content })));
    },
  };
}

// The list names models only, so the name decides: GPT chat models from GPT-5 on. Voice, picture, search, code
// and dated copies are left out, and so is "pro", which can think for minutes at many times the price.
const NOT_CHAT = /audio|realtime|live|image|tts|transcribe|translate|whisper|search|instruct|codex|cyber|chat|oss|daybreak|preview|-pro\b|-\d{4}-\d{2}-\d{2}$/;

async function openaiModels(key, signal) {
  const { data } = await getJson(`${OPENAI}/models`, bearer(key), signal);
  return (data || []).filter((m) => Number(/^gpt-(\d+)/.exec(m.id)?.[1]) >= 5 && !NOT_CHAT.test(m.id))
    .sort((a, b) => (b.created || 0) - (a.created || 0)).map((m) => ({ id: m.id, name: spelled(m.id) }));
}

/** "gpt-6.2-sol" -> "GPT-6.2 Sol", "gemini-3.8-flash" -> "Gemini 3.8 Flash". */
export function spelled(id) {
  const words = id.split('-').map((w) => w.charAt(0).toUpperCase() + w.slice(1));
  return words[0] === 'Gpt' ? `GPT-${words.slice(1).join(' ')}` : words.join(' ');
}

// ------------------------------------------------------------------ Gemini and OpenRouter (chat completions)
const GEMINI = 'https://generativelanguage.googleapis.com/v1beta/openai';
const OPENROUTER = 'https://openrouter.ai/api/v1';

/** Add a streamed piece of a tool call. Fields we do not know (Gemini's signature) are kept: they must go back. */
function addCall(calls, { index, id, function: fn = {}, ...rest }) {
  let known = calls.at(-1);
  if (Number.isInteger(index)) known = calls.findLast((c) => c.index === index);
  else if (id) known = calls.find((c) => c.id === id);
  // Some services number every call 0: a different id is another call.
  if (!known || (id && known.id && id !== known.id)) {
    known = { index, function: { name: '', arguments: '' } };
    calls.push(known);
  }
  const { name, arguments: args, ...more } = fn;
  Object.assign(known, id ? { id } : {}, rest);
  Object.assign(known.function, more);
  known.function.name ||= name || '';
  known.function.arguments += args || '';
}

/**
 * Gemini 3 and later refuse the next round (400) when the first call of a reply comes back without its signature.
 * It normally arrives with the call and is kept by addCall. If a reply had none, Google's documented stand-in
 * goes back instead (ai.google.dev, "Thought signatures"): the visitor has already paid for that reply.
 */
function signFirstCall(calls) {
  const [first] = calls;
  if (first && !first.extra_content?.google?.thought_signature) {
    first.extra_content = { ...first.extra_content, google: { ...first.extra_content?.google, thought_signature: 'skip_thought_signature_validator' } };
  }
}

/** Join OpenRouter's reasoning pieces back into whole blocks, in the order they came. */
function addReasoning(list, pieces) {
  for (const piece of pieces) {
    const last = list.at(-1);
    if (last && last.type === piece.type && last.index === piece.index && piece.type !== 'reasoning.encrypted') {
      for (const [name, value] of Object.entries(piece)) {
        if (typeof value === 'string' && (name === 'text' || name === 'summary')) last[name] = (last[name] || '') + value;
        else if (value !== null && value !== undefined) last[name] = value;
      }
    } else list.push({ ...piece });
  }
}

function chatConversation(base, { key, model, system, tools, turns }) {
  // Claude and Alibaba models cache a prompt only where it is marked; the others do it by themselves.
  const marked = /^(anthropic|qwen)\//.test(model.id);
  const messages = [
    marked
      ? { role: 'system', content: [{ type: 'text', text: system.fixed, cache_control: { type: 'ephemeral' } }, { type: 'text', text: system.now }] }
      : { role: 'system', content: `${system.fixed}\n\n${system.now}` },
    ...turns,
  ];
  const request = {
    model: model.id, max_tokens: MAX_TOKENS, stream: true, stream_options: { include_usage: true },
    tools: tools.map((t) => ({ type: 'function', function: { name: t.name, description: t.description, parameters: t.input_schema } })),
    ...(model.effort ? { reasoning: { effort: 'medium' } } : {}),
  };
  return {
    async turn({ onText, onUsage, signal, tools: mayUse = true }) {
      const body = { ...request, messages, ...(mayUse ? {} : { tool_choice: 'none' }) };
      const response = await call(`${base}/chat/completions`, { headers: bearer(key), body, signal });
      const pieces = [];
      const reasoning = [];
      let text = '';
      let finish = '';
      for await (const event of events(response, signal)) {
        if (event.usage) onUsage(usageOf(event.usage.prompt_tokens, event.usage.completion_tokens, event.usage.prompt_tokens_details?.cached_tokens));
        if (event.error) throw new ServiceError(refusalCode(Number(event.error.code) || 0, event));
        const choice = event.choices?.[0];
        if (!choice) continue;
        const { delta = {} } = choice;
        if (delta.content) { text += delta.content; onText(delta.content); }
        for (const piece of delta.tool_calls || []) addCall(pieces, piece);
        if (Array.isArray(delta.reasoning_details)) addReasoning(reasoning, delta.reasoning_details);
        finish = choice.finish_reason || finish;
      }
      if (!finish) throw new ServiceError('cut');
      if (finish === 'error') throw new ServiceError('down');
      if (/^gemini-(?!2\.)/.test(model.id)) signFirstCall(pieces);
      const asked = pieces.map(({ index: _index, ...c }, i) => ({ ...c, id: c.id || `call_${messages.length}_${i}`, type: 'function' }));
      const calls = asked.map((c) => ({ id: c.id, name: c.function.name, input: toolInput(c.function.arguments) }));
      messages.push({
        role: 'assistant', content: text || null,
        ...(asked.length ? { tool_calls: asked } : {}), ...(reasoning.length ? { reasoning_details: reasoning } : {}),
      });
      const end = { content_filter: 'refused', length: 'length' }[finish] || (calls.length ? 'tools' : 'answer');
      return { text, calls, end };
    },
    results(list) {
      messages.push(...list.map((r) => ({ role: 'tool', tool_call_id: r.id, content: r.content })));
    },
  };
}

// Gemini's list has names only, too: the talking models, without pictures, voice, robots and old versions.
const NOT_GEMINI_CHAT = /image|banana|tts|live|audio|embedding|transcribe|robotics|omni|decision|computer|search|research|latest|customtools|-\d{3}$|^gemini-[12]\.0/;

async function geminiModels(key, signal) {
  const { data } = await getJson(`${GEMINI}/models`, bearer(key), signal);
  return (data || []).map((m) => String(m.id).replace(/^models\//, ''))
    .filter((id) => /^gemini-/.test(id) && !/^gemini-1/.test(id) && !NOT_GEMINI_CHAT.test(id))
    .map((id) => ({ id, name: spelled(id) }));
}

async function openrouterModels(key, signal) {
  // OpenRouter's list is public and says nothing about the key, so the key is checked at its own address
  // and the list is asked for without it.
  const [, { data }] = await Promise.all([
    getJson(`${OPENROUTER}/key`, bearer(key), signal),
    getJson(`${OPENROUTER}/models?supported_parameters=tools`, {}, signal),
  ]);
  return (data || []).filter((m) => (m.supported_parameters || []).includes('tools') && !/:batch$/.test(m.id)
      && (m.architecture?.output_modalities || ['text']).join() === 'text')
    .map((m) => ({ id: m.id, name: m.name || m.id, effort: m.supported_parameters.includes('reasoning'), created: m.created || 0 }));
}

// ------------------------------------------------------------------ one face for all four
const newest = (models, pattern) => models.filter((m) => pattern.test(m.id)).sort((a, b) => (b.created || 0) - (a.created || 0))[0];

// The model a new key starts with. Claude: the newest Opus, the family the site's own copilot uses.
// OpenAI: the newest Sol, its middle model. Gemini: one that also works on Google's free keys.
const FIRST_CHOICE = {
  anthropic: (models) => models.find((m) => m.line === 'opus'),
  openai: (models) => models.find((m) => /-sol$/.test(m.id)),
  google: (models) => ['gemini-helium', 'gemini-4-hydrogen', 'gemini-3.8-flash'].map((id) => models.find((m) => m.id === id)).find(Boolean),
  openrouter: (models) => newest(models, /^anthropic\/claude-opus-/),
};

const LISTS = { anthropic: claudeModels, openai: openaiModels, google: geminiModels, openrouter: openrouterModels };
const byName = (a, b) => a.name.localeCompare(b.name, 'en', { numeric: true });

/** Check a key by asking its service for models: {models: [{id, name, effort?}], model}. Throws a ServiceError. */
export async function listModels(service, key, signal) {
  const found = await LISTS[service](key, signal);
  if (!found.length) throw new ServiceError('none');
  const model = (FIRST_CHOICE[service](found) || found[0]).id;
  const ordered = service === 'openrouter' ? [...found].sort(byName) : found;
  return { model, models: ordered.map(({ id, name, effort }) => ({ id, name, ...(effort ? { effort } : {}) })) };
}

/**
 * Start a question. `system` is {fixed, now}: the rules and map, then the line that changes; `turns` are
 * plain {role, content} messages. Each turn({onText, onUsage, signal}) is one request; results([{id, content, error}])
 * answers its tool calls.
 */
export function conversation(service, options) {
  if (service === 'anthropic') return claudeConversation(options);
  if (service === 'openai') return openaiConversation(options);
  return chatConversation(service === 'google' ? GEMINI : OPENROUTER, options);
}
