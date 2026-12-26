// Fixtures for /admin/?mock=1 — answers every /admin/api/* call in memory, shapes exactly as in ANALYTICS.md.
// Everything is generated relative to "now" from a fixed seed, so the screens always look the same and fresh.

const MIN = 60000;
const DAY = 86400000;
const NOW = Date.now();

let seed = 20261022;
const rnd = () => { seed = (seed * 1664525 + 1013904223) >>> 0; return seed / 4294967296; };
const between = (a, b) => a + Math.floor(rnd() * (b - a + 1));
const pick = (list) => list[Math.floor(rnd() * list.length)];
const iso = (ms) => new Date(ms).toISOString();
const clone = (v) => JSON.parse(JSON.stringify(v));

// ------------------------------------------------------------------ testers
const invites = [
  { id: 'u_olena', name: 'Олена (бухгалтерка)', note: 'ФОП, Львів. Перевіряє курси й ціни для звітів.', created_at: iso(NOW - 15 * DAY), revoked_at: null },
  { id: 'u_taras', name: 'Тарас (журналіст-розслідувач)', note: 'Тендери й компанії, пише для місцевого видання.', created_at: iso(NOW - 15 * DAY), revoked_at: null },
  { id: 'u_marta', name: 'Марта (студентка-економістка)', note: 'КНУ, курсова про інфляцію. Користується англійською.', created_at: iso(NOW - 12 * DAY), revoked_at: null },
  { id: 'u_andrii', name: 'Андрій (закупівлі, міськрада)', note: 'Одна сесія, більше не заходив.', created_at: iso(NOW - 14 * DAY), revoked_at: iso(NOW - 6 * DAY) },
];

// ------------------------------------------------------------------ pages and sessions
const PAGES = {
  '/': 'OpenUA — дані України',
  '/v/exchange-rates': 'Курси валют',
  '/v/prices': 'Ціни на продукти',
  '/v/tenders': 'Тендери Prozorro',
  '/v/companies': 'Компанії та власники',
  '/data': 'Усі дані',
  '/ask': 'Запитати копілота',
  '/s/nbu-rates': 'Джерело: офіційні курси НБУ',
};
const ROUTES = Object.keys(PAGES);
const CLICKS = [
  ['Курси валют', 'a.tile', '#/v/exchange-rates'],
  ['Ціни на продукти', 'a.tile', '#/v/prices'],
  ['Тендери Prozorro', 'a.tile', '#/v/tenders'],
  ['Показати всі', 'a.tile', '#/data'],
  ['Усі дані', 'a', '#/data'],
  ['Запитати', 'a.btn', '#/ask'],
  ['Експорт CSV', 'button.btn', null],
  ['EN', 'button.lang', null],
  ['Джерело: НБУ', 'a.chip', '#/s/nbu-rates'],
];
const SEARCHES = [['долар', 5], ['гречка', 3], ['Prozorro дороги', 7], ['інфляція', 4], ['ФОП', 0], ['курс євро', 5]];

const sessions = [];
const eventsBySession = new Map();
const copilot = [];

const PLAN = [
  // [user, daysAgo, hour, minutes, device, vw, vh, lang, country, city, events]
  ['u_olena', 0.2, 9, 24, 'desktop', 1440, 900, 'uk', 'UA', 'Львів', 62],
  ['u_olena', 1.1, 14, 11, 'desktop', 1440, 900, 'uk', 'UA', 'Львів', 34],
  ['u_olena', 2.3, 10, 6, 'mobile', 390, 844, 'uk', 'UA', 'Львів', 22],
  ['u_olena', 4.1, 16, 40, 'desktop', 1440, 900, 'uk', 'UA', 'Львів', 28],
  ['u_olena', 7.2, 9, 3, 'desktop', 1440, 900, 'uk', 'UA', 'Львів', 18],
  ['u_olena', 9.0, 11, 50, 'desktop', 1440, 900, 'uk', 'UA', 'Львів', 40],
  ['u_taras', 0.6, 12, 15, 'desktop', 1680, 1050, 'uk', 'UA', 'Київ', 48],
  ['u_taras', 2.8, 20, 30, 'tablet', 820, 1180, 'uk', 'UA', 'Київ', 30],
  ['u_taras', 5.4, 8, 45, 'desktop', 1680, 1050, 'uk', 'UA', 'Київ', 36],
  ['u_taras', 8.6, 13, 20, 'desktop', 1680, 1050, 'uk', 'UA', 'Київ', 20],
  ['u_marta', 1.7, 18, 5, 'mobile', 390, 844, 'en', 'PL', 'Warsaw', 26],
  ['u_marta', 3.9, 19, 22, 'mobile', 390, 844, 'en', 'PL', 'Warsaw', 24],
  ['u_marta', 6.3, 17, 48, 'desktop', 1280, 800, 'en', 'PL', 'Warsaw', 32],
  ['u_andrii', 11.0, 10, 30, 'desktop', 1366, 768, 'uk', 'UA', 'Дніпро', 16],
];

function addCopilot(sess, offsetMs, row) {
  copilot.push({
    id: copilot.length + 1,
    ts: iso(Date.parse(sess.started_at) + offsetMs),
    user_id: sess.user_id,
    session_id: sess.id,
    lang: sess.lang,
    error: null,
    cache_read: 0,
    cache_write: 0,
    rounds: 1,
    history_turns: 0,
    ...row,
  });
}

function makeEvents(sess, target, withCopilot) {
  const events = [];
  let t = Date.parse(sess.started_at);
  let route = '/';
  const push = (dt, type, o = {}) => {
    t += dt;
    events.push({ ts: iso(t), type, route, label: null, target: null, href: null, x: null, y: null, value: null, data: null, ...o });
  };
  const click = (c, extra = {}) => push(between(2500, 9000), 'click', {
    label: c[0], target: c[1], href: c[2], x: +(rnd() * 90 + 4).toFixed(1), y: between(120, 1400),
    data: { interactive: true, fixed: false, external: false, ...extra },
  });

  push(0, 'session_start', { data: { dpr: sess.device === 'desktop' ? 2 : 3, touch: sess.device !== 'desktop' } });
  if (withCopilot) push(900, 'notice', { label: 'shown' }), push(4200, 'notice', { label: 'accepted' });

  let page = 0;
  while (events.length < target) {
    push(between(300, 900), 'pageview', { label: PAGES[route], data: { query: '' } });
    push(between(400, 1200), 'perf', { value: between(380, 1900), data: { ttfb: between(60, 260), dcl: between(300, 900) } });
    const clicks = between(1, 3);
    for (let i = 0; i < clicks; i += 1) click(pick(CLICKS));

    if (withCopilot && page === 1) {
      push(between(2500, 4000), 'click', { label: 'Курс долара', target: 'div.figure__value', href: null, x: 52.5, y: 214, data: { interactive: false, fixed: false, external: false } });
      push(between(300, 700), 'click', { label: 'Курс долара', target: 'div.figure__value', href: null, x: 52.5, y: 214, data: { interactive: false, fixed: false, external: false } });
    }
    if (withCopilot && page === 2) {
      for (let i = 0; i < 4; i += 1) push(between(120, 220), 'click', { label: 'Експорт CSV', target: 'button.btn', x: 81.2, y: 388, data: { interactive: true, fixed: false, external: false } });
      push(50, 'rage', { label: 'Експорт CSV', value: 4, x: 81.2, y: 388 });
      push(between(900, 1400), 'error', { label: "TypeError: Cannot read properties of undefined (reading 'map')", data: { source: '/js/views.js', line: 214 } });
    }
    if (withCopilot && page === 3) {
      push(between(3000, 6000), 'copy', { label: 'Офіційний курс НБУ: 41,52 грн за 1 USD', value: 39 });
      push(between(8000, 14000), 'hidden');
      push(between(20000, 50000), 'visible');
    }
    if (rnd() < (withCopilot ? 1 : 0.45)) {
      const [q, n] = pick(SEARCHES);
      push(between(3000, 8000), 'search', { label: q, value: n });
    }
    const dwell = between(6000, 70000);
    push(dwell, 'leave', { label: PAGES[route], value: dwell, data: { scroll: between(8, 100) } });
    route = pick(ROUTES.filter((r) => r !== route));
    page += 1;
  }
  return events;
}

PLAN.forEach(([user, daysAgo, , minute, device, vw, vh, lang, country, city, count], i) => {
  const start = NOW - daysAgo * DAY - minute * MIN;
  const sess = {
    id: `s_${user.slice(2)}_${i + 1}${(1000 + i * 37).toString(36)}`,
    user_id: user,
    name: invites.find((u) => u.id === user).name,
    started_at: iso(start),
    last_at: iso(start),
    duration_s: 0,
    device,
    viewport_w: vw,
    viewport_h: vh,
    lang,
    country,
    city,
    events: 0,
    pageviews: 0,
    questions: 0,
    ua: device === 'desktop' ? 'Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/141.0.0.0 Safari/537.36' : 'Mozilla/5.0 (iPhone; CPU iPhone OS 18_5 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) CriOS/141.0.0.0 Mobile/15E148 Safari/604.1',
    tz: country === 'PL' ? 'Europe/Warsaw' : 'Europe/Kyiv',
    browser_lang: lang === 'en' ? 'en-US' : 'uk-UA',
    referrer: i === 0 ? '' : (i % 4 === 0 ? 'https://t.me/' : ''),
  };
  const events = makeEvents(sess, count, i === 0);
  sess.last_at = events[events.length - 1].ts;
  sess.duration_s = Math.round((Date.parse(sess.last_at) - start) / 1000);
  sess.events = events.length;
  sess.pageviews = events.filter((e) => e.type === 'pageview').length;
  eventsBySession.set(sess.id, events);
  sessions.push(sess);
});
sessions.sort((a, b) => b.started_at.localeCompare(a.started_at));

const bySession = (userId, nth) => sessions.filter((s) => s.user_id === userId).sort((a, b) => b.started_at.localeCompare(a.started_at))[nth];

addCopilot(bySession('u_olena', 0), 95000, {
  question: 'Який курс долара НБУ на сьогодні і як він змінився за тиждень?',
  answer: 'Офіційний курс НБУ на сьогодні: 41,52 грн за 1 USD.\nЗа останні 7 днів курс зріс на 0,31 грн (+0,75%).\n\nДжерело: НБУ, офіційний курс гривні до іноземних валют.',
  tools: [{ name: 'query_data', input: { source: 'nbu-rates', pair: 'USD' } }],
  sources: [{ id: 'nbu-rates', name: 'Офіційні курси НБУ' }],
  model: 'claude-sonnet-5', input_tokens: 2140, output_tokens: 186, ms: 3420, cost_usd: 0.0089,
});
addCopilot(bySession('u_olena', 0), 205000, {
  question: 'Покажи, де найдешевша гречка по областях',
  answer: 'Найнижча середня ціна гречки за останній тиждень:\n1. Житомирська область — 52,4 грн/кг\n2. Вінницька область — 53,1 грн/кг\n3. Львівська область — 54,8 грн/кг\n\nНайвища — у Києві: 61,0 грн/кг.',
  tools: [{ name: 'query_data', input: { source: 'prices-food', product: 'гречка' } }, { name: 'rank', input: { by: 'price' } }],
  sources: [{ id: 'prices-food', name: 'Ціни на продукти (Мінекономіки)' }],
  model: 'claude-sonnet-5', input_tokens: 3380, output_tokens: 241, ms: 5180, cost_usd: 0.0142, rounds: 2,
});
addCopilot(bySession('u_taras', 0), 140000, {
  question: 'Хто виграв найбільші тендери на будівництво доріг у Львівській області за останній рік? Дай топ-3 з сумами.',
  answer: 'Топ-3 за сумою договорів (будівництво та ремонт доріг, Львівська область, 12 місяців):\n\n1. ТОВ «Дорожній сервіс Захід» — 412 млн грн, 9 договорів\n2. ПрАТ «Шляхрембуд» — 318 млн грн, 6 договорів\n3. ТОВ «Карпатбуд» — 187 млн грн, 11 договорів\n\nСуми — за укладеними договорами в Prozorro, без додаткових угод.',
  tools: [{ name: 'sql_query', input: { source: 'prozorro-contracts' } }, { name: 'query_data', input: { source: 'companies' } }],
  sources: [{ id: 'prozorro-contracts', name: 'Prozorro · договори' }, { id: 'companies', name: 'ЄДР · компанії' }],
  model: 'claude-sonnet-5', input_tokens: 6120, output_tokens: 402, ms: 9640, cost_usd: 0.0287, rounds: 3,
});
addCopilot(bySession('u_taras', 1), 90000, {
  question: 'Знайди компанії з одним засновником, які виграли понад 10 тендерів і зареєстровані менше ніж рік тому',
  answer: null,
  error: 'Upstream timeout after 30 s (sql_query)',
  tools: [{ name: 'sql_query', input: { source: 'prozorro-contracts' } }],
  sources: [],
  model: 'claude-sonnet-5', input_tokens: 5240, output_tokens: 0, ms: 30010, cost_usd: 0.0157, rounds: 2,
});
addCopilot(bySession('u_marta', 0), 120000, {
  question: 'What was Ukraine’s annual CPI inflation over the last 12 months, and which category drove it most?',
  answer: 'Annual consumer price inflation was 12.9% in the latest month, down from 14.2% a year earlier.\nFood and non-alcoholic beverages contributed the most (about 5.1 percentage points), followed by housing and utilities.\n\nSource: State Statistics Service of Ukraine, consumer price index.',
  tools: [{ name: 'query_data', input: { source: 'cpi' } }],
  sources: [{ id: 'cpi', name: 'Індекс споживчих цін (Держстат)' }],
  model: 'claude-sonnet-5', input_tokens: 2890, output_tokens: 214, ms: 4310, cost_usd: 0.0118,
});
copilot.sort((a, b) => b.ts.localeCompare(a.ts)).forEach((c, i) => { c.id = copilot.length - i; });
copilot.forEach((c) => {
  const s = sessions.find((x) => x.id === c.session_id);
  c.name = s.name;
  s.questions += 1;
});
const userName = (id) => invites.find((u) => u.id === id)?.name || id;

// ------------------------------------------------------------------ users view
function usersView(owner) {
  const rows = invites.map((inv) => {
    const mine = sessions.filter((s) => s.user_id === inv.id).sort((a, b) => a.started_at.localeCompare(b.started_at));
    const last = mine[mine.length - 1];
    return {
      ...inv,
      first_seen_at: mine[0]?.started_at || null,
      last_seen_at: last?.last_at || null,
      sessions: mine.length,
      pageviews: mine.reduce((a, s) => a + s.pageviews, 0),
      clicks: mine.reduce((a, s) => a + eventsBySession.get(s.id).filter((e) => e.type === 'click').length, 0),
      questions: mine.reduce((a, s) => a + s.questions, 0),
      last_device: last?.device || null,
    };
  });
  if (owner) {
    rows.push({ id: 'owner', name: 'Owner (you)', note: 'Master link', created_at: iso(NOW - 20 * DAY), revoked_at: null, first_seen_at: iso(NOW - 3 * DAY), last_seen_at: iso(NOW - 3600000), sessions: 0, pageviews: 0, clicks: 0, questions: 0, last_device: 'desktop' });
  }
  return rows;
}

// ------------------------------------------------------------------ overview
const DAILY = [];
for (let i = 89; i >= 0; i -= 1) {
  const day = new Date(NOW - i * DAY);
  const wd = day.getUTCDay();
  const ramp = i < 16 ? 1 : 0;
  const weight = (wd === 0 || wd === 6 ? 0.5 : 1) * ramp;
  const s = Math.round((1 + rnd() * 3.4) * weight * (i < 6 ? 1.3 : 1));
  DAILY.push({
    day: day.toISOString().slice(0, 10),
    users: Math.min(4, s ? between(1, Math.min(4, s)) : 0),
    sessions: s,
    pageviews: s * between(7, 13),
    questions: Math.round(s * rnd() * 0.9),
  });
}

function overview(days) {
  const daily = DAILY.slice(-days);
  const sum = (k) => daily.reduce((a, r) => a + r[k], 0);
  const sessionsN = sum('sessions');
  const k = Math.max(0.05, sessionsN / 40);
  const scale = (n) => Math.max(1, Math.round(n * k));
  const last = daily[daily.length - 1];
  return {
    from: daily[0].day,
    to: last.day,
    users: days >= 30 ? 4 : 3,
    sessions: sessionsN,
    pageviews: sum('pageviews'),
    clicks: scale(410),
    questions: sum('questions'),
    errors: days >= 30 ? 3 : 1,
    avg_session_s: 288,
    daily,
    top_pages: [
      { route: '/', views: scale(96), users: 4, avg_ms: 41000 },
      { route: '/v/exchange-rates', views: scale(71), users: 4, avg_ms: 63000 },
      { route: '/v/tenders', views: scale(52), users: 2, avg_ms: 118000 },
      { route: '/v/prices', views: scale(44), users: 3, avg_ms: 57000 },
      { route: '/ask', views: scale(31), users: 3, avg_ms: 144000 },
      { route: '/data', views: scale(27), users: 4, avg_ms: 29000 },
      { route: '/s/nbu-rates', views: scale(12), users: 2, avg_ms: 22000 },
    ],
    top_clicks: [
      { label: 'Курси валют', target: 'a.tile', route: '/', clicks: scale(38), users: 4 },
      { label: 'Запитати', target: 'a.btn', route: '/', clicks: scale(29), users: 3 },
      { label: 'Тендери Prozorro', target: 'a.tile', route: '/', clicks: scale(24), users: 2 },
      { label: 'Показати всі', target: 'a.tile', route: '/v/prices', clicks: scale(19), users: 3 },
      { label: 'Експорт CSV', target: 'button.btn', route: '/v/tenders', clicks: scale(17), users: 2 },
      { label: 'EN', target: 'button.lang', route: '/', clicks: scale(9), users: 1 },
    ],
    dead_clicks: [
      { label: 'Курс долара', target: 'div.figure__value', route: '/v/exchange-rates', clicks: scale(14) },
      { label: 'Графік за 30 днів', target: 'svg.chart', route: '/v/exchange-rates', clicks: scale(8) },
      { label: 'Переможець: ТОВ «Карпатбуд»', target: 'td', route: '/v/tenders', clicks: scale(6) },
    ],
    rage: [
      { label: 'Експорт CSV', route: '/v/tenders', count: scale(3) },
      { label: 'Нова розмова', route: '/ask', count: 1 },
    ],
    searches: [
      { query: 'долар', count: scale(11), results: 5 },
      { query: 'Prozorro дороги', count: scale(6), results: 7 },
      { query: 'гречка', count: scale(5), results: 3 },
      { query: 'ФОП', count: scale(3), results: 0 },
    ],
    devices: [
      { device: 'desktop', sessions: Math.round(sessionsN * 0.64) },
      { device: 'mobile', sessions: Math.round(sessionsN * 0.28) },
      { device: 'tablet', sessions: Math.round(sessionsN * 0.08) },
    ],
    countries: [
      { country: 'UA', sessions: Math.round(sessionsN * 0.78) },
      { country: 'PL', sessions: Math.round(sessionsN * 0.18) },
      { country: 'DE', sessions: Math.round(sessionsN * 0.04) },
    ],
  };
}

// ------------------------------------------------------------------ heat
function genCells(blobs, rows, sparse = 1) {
  const map = new Map();
  for (const [cx, cy, sx, sy, amp] of blobs) {
    for (let x = Math.max(0, Math.floor(cx - 3 * sx)); x <= Math.min(99, Math.ceil(cx + 3 * sx)); x += 1) {
      for (let y = Math.max(0, Math.floor(cy - 3 * sy)); y <= Math.min(rows - 1, Math.ceil(cy + 3 * sy)); y += 1) {
        const v = amp * Math.exp(-(((x - cx) / sx) ** 2 + ((y - cy) / sy) ** 2) / 2) * (0.6 + rnd() * 0.8);
        if (v >= 1 && rnd() < sparse) map.set(`${x},${y}`, (map.get(`${x},${y}`) || 0) + Math.round(v));
      }
    }
  }
  return [...map].map(([key, v]) => [...key.split(',').map(Number), v]);
}

const HEAT = {
  '/|desktop|move': { page_h: 2380, sessions: 9, blobs: [[30, 36, 9, 5, 70], [76, 40, 6, 7, 38], [22, 118, 7, 7, 48], [50, 118, 7, 7, 40], [78, 120, 6, 7, 28], [50, 190, 22, 6, 12]] },
  '/|desktop|click': { page_h: 2380, sessions: 9, blobs: [[30, 36, 3, 2, 22], [22, 118, 3, 3, 16], [50, 118, 3, 3, 12], [90, 8, 2, 2, 9]] },
  '/v/exchange-rates|desktop|move': { page_h: 3120, sessions: 11, blobs: [[40, 30, 10, 5, 60], [50, 92, 20, 8, 34], [46, 152, 22, 18, 26], [88, 20, 4, 4, 22]] },
  '/v/exchange-rates|desktop|click': { page_h: 3120, sessions: 11, blobs: [[40, 30, 4, 3, 24], [50, 92, 8, 4, 10], [88, 20, 2, 2, 14]] },
  '/v/exchange-rates|mobile|move': { page_h: 2860, sessions: 6, blobs: [[50, 28, 24, 6, 40], [50, 100, 30, 12, 26], [50, 200, 30, 20, 14]] },
};
const heatCache = new Map();
function heatEntry(key) {
  if (!heatCache.has(key)) {
    const h = HEAT[key];
    const cells = genCells(h.blobs, Math.ceil(h.page_h / 10), key.endsWith('|click') ? 0.16 : 1);
    heatCache.set(key, { ...h, cells, max: Math.max(...cells.map((c) => c[2])), samples: cells.reduce((a, c) => a + c[2], 0) });
  }
  return heatCache.get(key);
}

// ------------------------------------------------------------------ errors
function errorsView() {
  const rows = [];
  for (const s of sessions) {
    for (const e of eventsBySession.get(s.id)) {
      if (e.type === 'error') rows.push({ ts: e.ts, user_id: s.user_id, name: s.name, session_id: s.id, route: e.route, label: e.label, data: e.data });
    }
  }
  rows.push(
    { ts: iso(NOW - 2.2 * DAY), user_id: 'u_taras', name: userName('u_taras'), session_id: bySession('u_taras', 1).id, route: '/v/tenders', label: 'Unhandled rejection: Failed to fetch', data: { source: '/js/api.js', line: 88 } },
    { ts: iso(NOW - 5.1 * DAY), user_id: 'u_marta', name: userName('u_marta'), session_id: bySession('u_marta', 2).id, route: '/v/prices', label: 'ReferenceError: formatUnit is not defined', data: { source: '/js/views.js', line: 391 } },
  );
  return rows.sort((a, b) => b.ts.localeCompare(a.ts));
}

// ------------------------------------------------------------------ routing
const delay = (ms = 140) => new Promise((resolve) => { setTimeout(resolve, ms); });
const fail = (status, message) => Object.assign(new Error(message), { status });

export function snapshot(days) {
  return clone({
    days,
    overview: overview(days),
    users: usersView(false),
    sessions: sessions.map((s) => ({ ...s, events: s.events })),
    copilot,
    errors: errorsView(),
    heat_routes: heatRoutes(),
  });
}

function heatRoutes() {
  return Object.keys(HEAT).map((key) => {
    const [route, device, kind] = key.split('|');
    const e = heatEntry(key);
    return { route, device, kind, samples: e.samples, sessions: e.sessions };
  });
}

export async function handle(method, path, params = {}, body = null) {
  await delay();
  const parts = path.replace(/^\/+/, '').split('/');
  const days = Math.min(90, Math.max(1, Number(params.days) || 30));
  const owner = params.owner === '1';
  const [head, arg, action] = parts;

  if (method === 'POST') {
    if (head === 'invites' && !arg) {
      const name = String(body?.name || '').trim();
      if (!name) throw fail(400, 'Name is required');
      const id = `u_${Math.random().toString(36).slice(2, 8)}`;
      invites.push({ id, name, note: String(body?.note || ''), created_at: iso(Date.now()), revoked_at: null });
      return { id, name, note: String(body?.note || ''), link: `${location.origin}/open/mock_${Math.random().toString(36).slice(2, 14)}${Math.random().toString(36).slice(2, 14)}` };
    }
    if (head === 'invites' && arg && action === 'revoke') {
      const inv = invites.find((u) => u.id === arg);
      if (!inv) throw fail(404, 'No such invite');
      inv.revoked_at = iso(Date.now());
      return { ok: true };
    }
    throw fail(404, 'Not found');
  }

  switch (head) {
    case 'overview': return clone(overview(days));
    case 'users': return clone(usersView(owner));
    case 'sessions': {
      if (arg) {
        const session = sessions.find((s) => s.id === arg);
        if (!session) throw fail(404, 'No such session');
        const cp = copilot.filter((c) => c.session_id === arg).map((c) => ({ ts: c.ts, question: c.question, answer: c.answer, error: c.error, tools: c.tools, sources: c.sources, model: c.model, ms: c.ms, input_tokens: c.input_tokens, output_tokens: c.output_tokens })).sort((a, b) => a.ts.localeCompare(b.ts));
        return clone({ session, events: eventsBySession.get(arg), copilot: cp });
      }
      const limit = Number(params.limit) || 50;
      return clone(sessions.filter((s) => !params.user || s.user_id === params.user).slice(0, limit));
    }
    case 'heat-routes': return clone(heatRoutes());
    case 'heatmap': {
      const key = `${params.route}|${params.device}|${params.kind}`;
      if (!HEAT[key]) return { route: params.route, device: params.device, kind: params.kind, page_h: 0, sessions: 0, max: 0, cells: [] };
      const e = heatEntry(key);
      return clone({ route: params.route, device: params.device, kind: params.kind, page_h: e.page_h, sessions: e.sessions, max: e.max, cells: e.cells });
    }
    case 'copilot': return clone(copilot.filter((c) => !params.user || c.user_id === params.user).slice(0, Number(params.limit) || 100));
    case 'errors': return clone(errorsView().slice(0, Number(params.limit) || 100));
    case 'export': return snapshot(days);
    default: throw fail(404, 'Not found');
  }
}
