// The own-key copilot's loop, in the reader's browser: the model reads the site's public pages with tools
// until it can answer. It reports with the events of the site's own copilot (text, reset, status, sources,
// usage, error, done), so web/js/copilot.js shows both the same way, and one of its own: links, the addresses an
// answer may link to. A model can write any address, also one that carries the question: only the data's are links.
import { lang } from '../i18n.js';
import { contextLine } from './copilot_lang.js';
import { ServiceError, conversation } from './providers.js';
import { SYSTEM_PROMPT, TOOLS, wrongInput } from './rules.js';
import { RESULT_CHARS, addressesIn, chips, linksIn, loadMap, pageTitle, runTool, sourcesOf } from './tools.js';
import { FORM, STATUS, errorText } from './words.js';

const MAX_TOOL_ROUNDS = 8;
const MAX_TOOLS_PER_TURN = 6;
// All that one question may read: six results of the longest kind. Each round sends them again, at the visitor's cost.
const READ_LIMIT = 6 * RESULT_CHARS;
const ANSWER_NOW = 'Nothing more can be read for this question. Answer it now with the results you have, and say what is missing.';

/** Let `work` go on, but stop waiting for it as soon as the reader presses Stop. */
function untilStopped(work, signal) {
  if (signal.aborted) return Promise.reject(signal.reason);
  return new Promise((resolve, reject) => {
    const stop = () => reject(signal.reason);
    signal.addEventListener('abort', stop, { once: true });
    work.then(resolve, reject).finally(() => signal.removeEventListener('abort', stop));
  });
}

async function statusLine(name, input) {
  const ids = await sourcesOf(name, input);
  const names = (await chips(ids)).slice(0, 3).map((c) => c.name).join(', ') || FORM[lang()].names;
  const view = name === 'read_view' ? await pageTitle(input.view_id) : '';
  return { ids, text: STATUS[name][lang()].replace('{names}', () => names).replace('{view}', () => view || names) };
}

/** One tool call: a status line for the reader, a result for the model. */
async function useTool({ id, name, input }, used, emit) {
  const wrong = wrongInput(name, input);
  if (wrong) return { id, error: true, content: JSON.stringify({ error: wrong }) };
  const status = await statusLine(name, input).catch(() => ({ ids: [], text: '' }));
  if (status.text) emit({ type: 'status', text: status.text });
  try {
    const content = await runTool(name, input);
    status.ids.forEach((source) => used.add(source));
    return { id, content };
  } catch (error) {
    return { id, error: true, content: error.message }; // our own words (tools.js), never a service's
  }
}

/**
 * Answer one question. `record` is the saved key (web/js/ownkey.js); `history` holds plain earlier turns;
 * `links` the addresses earlier answers linked to; `signal` is the Stop button. Every failure ends as an `error` event in our words, so nothing is thrown.
 */
export async function answer({ record, message, history, links = [], signal, emit }) {
  const used = new Set();
  const seen = new Set(links);
  let written = '';
  const total = { input: 0, output: 0, cached: 0 };
  let turn = total;
  if (seen.size) emit({ type: 'links', items: links });
  const add = () => { for (const k of Object.keys(total)) total[k] += turn[k]; };
  try {
    const map = await untilStopped(loadMap(), signal).catch((error) => { throw signal.aborted ? error : new ServiceError('site'); });
    const talk = conversation(record.service, {
      key: record.key,
      model: record.models.find((m) => m.id === record.model),
      system: { fixed: `${SYSTEM_PROMPT}\n${map}`, now: contextLine(lang()) },
      tools: TOOLS,
      turns: [...history, { role: 'user', content: message }],
    });
    let read = 0;
    let last = false; // the round without tools: whatever was read, the visitor gets an answer for the money
    for (let round = 1; ; round += 1) {
      turn = { input: 0, output: 0, cached: 0 };
      let reply;
      try {
        reply = await talk.turn({ signal, tools: !last, onText: (text) => { written += text; emit({ type: 'text', text }); }, onUsage: (spent) => { turn = spent; } });
      } finally {
        add();
      }
      if (reply.end === 'refused') throw new ServiceError('refused');
      if (reply.end === 'length' && (reply.calls.length || !reply.text)) throw new ServiceError('long');
      if (last || reply.end !== 'tools') {
        if (!reply.text.trim()) throw new ServiceError('empty');
        break;
      }
      if (reply.text) emit({ type: 'reset' }); // text before a tool call is a working note, not the answer
      written = '';
      const results = [];
      for (const [i, call] of reply.calls.entries()) {
        let result;
        if (i >= MAX_TOOLS_PER_TURN) result = { id: call.id, error: true, content: `Too many tool calls in one turn (limit ${MAX_TOOLS_PER_TURN}); use the results you have.` };
        else if (read + RESULT_CHARS > READ_LIMIT) result = { id: call.id, error: true, content: 'Not read.' };
        else result = await untilStopped(useTool(call, used, emit), signal);
        read += result.content.length;
        if (!result.error) addressesIn(result.content).forEach((address) => seen.add(address));
        results.push(result);
      }
      last = round >= MAX_TOOL_ROUNDS || read + RESULT_CHARS > READ_LIMIT;
      if (last) results.at(-1).content += `\n${ANSWER_NOW}`;
      talk.results(results);
      emit({ type: 'links', items: [...seen] });
    }
  } catch (error) {
    if (!signal.aborted) emit({ type: 'error', error: errorText(error instanceof ServiceError ? error.code : 'down', record.service) });
  }
  const linked = await linksIn(written, seen).catch(() => []); // only those it uses, and our own pages
  if (seen.size || linked.length) emit({ type: 'links', items: linked });
  const items = used.size ? await chips([...used]).catch(() => []) : [];
  if (items.length) emit({ type: 'sources', items });
  if (total.input || total.output) emit({ type: 'usage', input_tokens: total.input, output_tokens: total.output, cache_read: total.cached, model: record.model });
  emit({ type: 'done' });
}
