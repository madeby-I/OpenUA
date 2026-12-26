// The copilot for public guests (public demo mode). Every guest question costs real money, so:
//   - per guest COPILOT_GUEST_DAILY (5) and for all guests COPILOT_SITE_DAILY (60) questions per Kyiv day,
//     and a cost breaker: none once the guests' logged cost today passes COPILOT_SITE_DAILY_USD ($3)
//   - all three are checked in ONE D1 statement before the model runs (D1 serialises writes, so
//     parallel questions cannot slip past a limit); a question counts at a pessimistic estimate until
//     its real usage is logged, so answers still streaming (or never logged) weigh on the breaker
//   - a guest is a keyed hash of the IP address (IPv6: its /64) with a daily salt, kept in guest_quota
//     for the day only (the cron deletes older days); the address itself is never stored
//   - only from the portal's own pages: a cross-site POST is refused (worker.js guestChat)
//   - the copilot log keeps only what the cost needs: no question, answer, tools, sources or ids
//   - questions up to 1,000 characters, only the last few turns of a chat are sent
// Owner and testers never pass through here: their limits are reserveQuestion's, as before.

import { priceFor } from './cost.js';
import { hex } from './gate.js';
import { kyivDay, kyivDayStart } from './kyiv.js';

export const GUEST_MAX_MESSAGE = 1000;
const GUEST_HISTORY_TURNS = 6;
const GUEST_HISTORY_CHARS = 6000;
const DEFAULTS = { guest: 5, site: 60, usd: 3 };
// A reserved question counts at this many tokens until its real usage is logged (~$0.15 on Opus 5.5),
// so an answer whose log never arrives (isolate gone, stream cut) still weighs on the cost breaker.
const RESERVED_INPUT_TOKENS = 25_000;
const RESERVED_OUTPUT_TOKENS = 2_500;
const encoder = new TextEncoder();
let isolateSalt = null; // used only when no OPENUA_ACCESS_KEY is set (limits then hold per isolate)

function limit(value, fallback) {
  const n = Number(value);
  return value !== undefined && value !== '' && Number.isFinite(n) && n >= 0 ? n : fallback;
}

export function guestLimits(env) {
  return {
    guest: limit(env.COPILOT_GUEST_DAILY, DEFAULTS.guest),
    site: limit(env.COPILOT_SITE_DAILY, DEFAULTS.site),
    usd: limit(env.COPILOT_SITE_DAILY_USD, DEFAULTS.usd),
  };
}

/** Any limit at 0 closes the copilot to guests: the portal then offers search wherever it says "ask". */
export function guestCopilotOpen(env) {
  const { guest, site, usd } = guestLimits(env);
  return Math.min(guest, site, usd) > 0;
}

async function hmac(keyBytes, text) {
  const key = await crypto.subtle.importKey('raw', keyBytes, { name: 'HMAC', hash: 'SHA-256' }, false, ['sign']);
  return new Uint8Array(await crypto.subtle.sign('HMAC', key, encoder.encode(text)));
}

function secret(env) {
  if (env.OPENUA_ACCESS_KEY) return encoder.encode(`openua-guest:${env.OPENUA_ACCESS_KEY}`);
  isolateSalt ||= crypto.getRandomValues(new Uint8Array(32));
  return isolateSalt;
}

/**
 * The part of an address that names one visitor: an IPv4 address, or an IPv6 /64 network (one home or
 * phone gets a whole /64, so the rest of the address can be changed at will).
 */
export function addressBlock(ip) {
  const address = String(ip || '').trim().toLowerCase();
  const mapped = address.match(/^::ffff:(\d+\.\d+\.\d+\.\d+)$/);
  if (mapped) return mapped[1];
  if (!address.includes(':')) return address || 'unknown';
  const [head, tail = ''] = address.split('::');
  const left = head ? head.split(':') : [];
  const right = address.includes('::') ? (tail ? tail.split(':') : []) : [];
  const groups = address.includes('::') ? [...left, ...Array(Math.max(0, 8 - left.length - right.length)).fill('0'), ...right] : left;
  return groups.slice(0, 4).map((g) => (g.replace(/^0+(?=.)/, '') || '0')).join(':');
}

/** This guest today: HMAC(daily salt, address block). The salt is derived from a Worker secret and the date. */
export async function guestKey(env, request, now = Date.now()) {
  const salt = await hmac(secret(env), `salt:${kyivDay(now)}`);
  return hex(await hmac(salt, `ip:${addressBlock(request.headers.get('CF-Connecting-IP'))}`)).slice(0, 32);
}

/** Guest rules on top of validateChat: 1,000 characters, the last few turns (starting with a question). */
export function prepareGuestChat(body) {
  if (body.message.length > GUEST_MAX_MESSAGE) throw Object.assign(new Error('question too long'), { code: 'long' });
  const history = [];
  let chars = 0;
  for (const turn of [...body.history].reverse()) {
    if (history.length >= GUEST_HISTORY_TURNS || chars + turn.content.length > GUEST_HISTORY_CHARS) break;
    history.unshift(turn);
    chars += turn.content.length;
  }
  while (history.length && history[0].role !== 'user') history.shift();
  return { ...body, history };
}

// One statement: a new guest row only while the site is under its count and cost, an existing one
// only while the guest is under theirs. Cost = the guests' logged tokens today at the model's price.
const RESERVE = `INSERT INTO guest_quota (day, guest, questions)
  SELECT ?, ?, 1
  WHERE ? > 0
    AND (SELECT coalesce(sum(questions), 0) FROM guest_quota WHERE day = ?) < ?
    AND (SELECT coalesce(sum(coalesce(input_tokens, 0) * ? + coalesce(output_tokens, 0) * ? + coalesce(cache_read, 0) * ?
          + coalesce(cache_write, 0) * ?), 0) / 1e6 FROM copilot WHERE user_id = 'guest' AND ts >= ?) < ?
  ON CONFLICT(day, guest) DO UPDATE SET questions = questions + 1 WHERE guest_quota.questions < ?`;

/**
 * Reserve a guest question before any tokens are spent. Returns {id} (the cost-log row) or
 * {limited: 'guest' | 'site'}; throws if D1 fails (the caller answers 503).
 */
export async function reserveGuestQuestion(env, key, body, now = Date.now()) {
  const db = env.DB;
  const limits = guestLimits(env);
  const day = kyivDay(now);
  const [inp, out, read, write] = priceFor(env.OPENUA_MODEL);
  const { meta } = await db.prepare(RESERVE)
    .bind(day, key, limits.guest, day, limits.site, inp, out, read, write, kyivDayStart(now), limits.usd, limits.guest)
    .run();
  if (!meta?.changes) {
    const mine = await db.prepare('SELECT questions FROM guest_quota WHERE day = ? AND guest = ?').bind(day, key).first('questions');
    return { limited: limits.guest === 0 || (mine || 0) >= limits.guest ? 'guest' : 'site' };
  }
  try {
    const row = await db.prepare(`INSERT INTO copilot (ts, user_id, session_id, lang, question, history_turns, tools, sources,
        input_tokens, output_tokens) VALUES (?, 'guest', NULL, ?, '', ?, '[]', '[]', ?, ?)`)
      .bind(new Date(now).toISOString(), body.lang, body.history.length, RESERVED_INPUT_TOKENS, RESERVED_OUTPUT_TOKENS).run();
    return { id: row.meta.last_row_id };
  } catch (error) {
    // No log row means no answer: give the question back (best effort), then let the caller say 503.
    await db.prepare('UPDATE guest_quota SET questions = questions - 1 WHERE day = ? AND guest = ? AND questions > 0')
      .bind(day, key).run().catch(() => {});
    throw error;
  }
}

/** After the answer: tokens, rounds and time only (what the cost breaker and the bill need). */
export function guestLogger(env, id) {
  if (!env.DB || !id) return null;
  return async ({ error, totals = {}, ms }) => {
    // A cut or failed answer leaves a model call whose usage never arrived: the reservation stands in for it,
    // so walking away cannot make a question free and slip past the daily cost cap.
    const unfinished = Boolean(totals.gone || error || !totals.rounds);
    const input = (totals.input_tokens || 0) + (unfinished ? RESERVED_INPUT_TOKENS : 0);
    const output = (totals.output_tokens || 0) + (unfinished ? RESERVED_OUTPUT_TOKENS : 0);
    await env.DB.prepare(`UPDATE copilot SET error = ?, model = ?, input_tokens = ?, output_tokens = ?, cache_read = ?,
        cache_write = ?, rounds = ?, ms = ? WHERE id = ? AND user_id = 'guest'`)
      .bind(error ? String(error).slice(0, 200) : null, totals.model || null, input, output,
        totals.cache_read || 0, totals.cache_write || 0, totals.rounds || 0, ms ?? null, id)
      .run();
  };
}

const KEEPS_WORKING = {
  uk: 'Решта сайту працює як завжди: усі сторінки, курси й ціни оновлюються.',
  en: 'The rest of the site works as usual: every page, rate and price stays fresh.',
};

const questionsUk = (n) => `${n} ${new Intl.PluralRules('uk').select(n) === 'many' ? 'запитань' : 'запитання'}`;
const questionsEn = (n) => `${n} ${n === 1 ? 'question' : 'questions'}`;

export function guestMessage(kind, limits = DEFAULTS) {
  switch (kind) {
    case 'guest': return limits.guest === 0 ? {
      uk: `Для гостей копілот сьогодні вимкнений. ${KEEPS_WORKING.uk}`,
      en: `The copilot is switched off for guests today. ${KEEPS_WORKING.en}`,
    } : {
      uk: `Сьогодні ви вже поставили ${questionsUk(limits.guest)} — це денний ліміт для гостей. ${KEEPS_WORKING.uk} Копілот знову відповідатиме завтра.`,
      en: `You have asked ${questionsEn(limits.guest)} today, the daily limit for guests. ${KEEPS_WORKING.en} The copilot will answer again tomorrow.`,
    };
    case 'site': return {
      uk: `Сьогодні копілот уже відповів на всі запитання, які має на день. ${KEEPS_WORKING.uk} Спробуйте завтра.`,
      en: `The copilot has answered all the questions it can today. ${KEEPS_WORKING.en} Please try again tomorrow.`,
    };
    case 'long': return {
      uk: 'Запитання задовге: гості можуть писати до 1 000 символів. Спробуйте коротше.',
      en: 'That question is too long: guests can ask up to 1,000 characters. Please try a shorter one.',
    };
    case 'busy': return {
      uk: 'Забагато запитань поспіль. Спробуйте за хвилину.',
      en: 'Too many questions in a row. Please try again in a minute.',
    };
    default: return {
      uk: `Копілот зараз недоступний. ${KEEPS_WORKING.uk}`,
      en: `The copilot is unavailable right now. ${KEEPS_WORKING.en}`,
    };
  }
}

/** A refusal the portal shows as is: {detail, message: {uk, en}}. */
export function guestRefusal(kind, status, env = {}) {
  const message = guestMessage(kind, guestLimits(env));
  return new Response(JSON.stringify({ detail: message.en, message }), { status, headers: { 'Content-Type': 'application/json; charset=utf-8' } });
}
