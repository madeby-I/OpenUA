// The one place raw data is allowed: SQL, tables, REST and MCP. Linked from the footer only.
import { aiCard, bindAiCard } from './ai.js';
import { get, post } from './api.js';
import { esc } from './format.js';
import { lang, t } from './i18n.js';
import { $, crumbs, emptyState } from './ui.js';

const MAX_ROWS = 500;
const EXAMPLE = '/api/views/economy-inflation';

const WORDS = {
  uk: {
    try: 'Спробуйте', answer: 'Відповідь (скорочено):', key: 'Ключ не потрібен: читати може будь-хто.',
    local: 'Обмеження: 600 запитів на хвилину з однієї адреси.', owner: 'SQL і MCP відкриті лише власнику сервера.',
    online: 'Дані змінюються кожні кілька хвилин, тож зберігайте відповіді в себе. SQL і MCP працюють у власній копії OpenUA.',
    all: 'Усі маршрути',
  },
  en: {
    try: 'Try it', answer: 'Answer (shortened):', key: 'No key needed: anyone may read.',
    local: 'The limit is 600 requests a minute per address.', owner: 'SQL and MCP are open to the server owner only.',
    online: 'The data changes every few minutes, so please cache the answers. SQL and MCP work in your own copy of OpenUA.',
    all: 'All routes',
  },
};

/** The example's real answer, cut to what shows its shape: title, headline, the date it is for. */
function shortAnswer(view) {
  const h = view.headline || {};
  const short = {
    id: view.id,
    title: view.title,
    headline: { value: h.value, caption: h.caption, as_of: h.as_of, source: h.source ? { name: h.source.name } : undefined },
    blocks: `… ${(view.blocks || []).length} blocks`,
  };
  return JSON.stringify(short, null, 2);
}

/** SQL and MCP answer only on a full install, and there only to its owner: show them where they work. */
function access(stats) {
  if (stats.live || stats.snapshot_at) return 'online';
  return stats.copilot && stats.copilot.allowed === false ? 'guest' : 'owner';
}

async function tryIt(origin, who) {
  const w = WORDS[lang()] || WORDS.en;
  const view = await get(EXAMPLE).catch(() => null);
  const limits = { online: w.online, guest: `${w.local} ${w.owner}`, owner: w.local }[who];
  return `<section class="section dev" aria-labelledby="dev-try">
      <h2 class="section__title" id="dev-try">${esc(w.try)}</h2>
      <pre class="dev-code">curl -s "${esc(origin)}${EXAMPLE}"</pre>
      ${view ? `<p class="dev-hint">${esc(w.answer)}</p><pre class="dev-code">${esc(shortAnswer(view))}</pre>` : ''}
      <ul class="dev-facts"><li>${esc(w.key)}</li><li>${esc(limits)}</li>
        <li><a class="link" href="/api/docs">${esc(w.all)}</a></li></ul>
    </section>`;
}

function cell(value) {
  if (value == null) return '<span class="dev-null">null</span>';
  const text = typeof value === 'object' ? JSON.stringify(value) : String(value);
  return esc(text.slice(0, 400)); // cut before escaping so an entity is never split
}

function resultTable(result) {
  if (!result.rows.length) return emptyState(t('nothing'));
  return `<p class="dev-meta">${result.rows.length} rows${result.truncated ? ' · truncated' : ''}</p>
    <div class="table-wrap dev-table" tabindex="0" role="region" aria-label="SQL result"><table class="table table--mono">
      <thead><tr>${result.columns.map((c) => `<th scope="col">${esc(c)}</th>`).join('')}</tr></thead>
      <tbody>${result.rows.map((r) => `<tr>${r.map((v) => `<td>${cell(v)}</td>`).join('')}</tr>`).join('')}</tbody>
    </table></div>`;
}

export async function developers(view, params) {
  const sourceId = params.get('source');
  let initial = 'SELECT source_id, count(*) AS records\nFROM records\nGROUP BY 1\nORDER BY 2 DESC\nLIMIT 20';
  if (sourceId) {
    try {
      const d = await get(`/api/sources/${encodeURIComponent(sourceId)}`);
      if (d.typed_table) initial = `SELECT *\nFROM ${d.typed_table}\nLIMIT 20`;
    } catch (_) { /* unknown source: keep the default query */ }
  }
  const origin = location.origin;
  const who = access(await get('/api/stats').catch(() => ({})));
  const intro = await tryIt(origin, who);
  view.innerHTML = `
    ${crumbs([{ href: '#/', label: t('back_topics') }, { label: t('dev_title') }])}
    <header class="page-head"><h1 class="page-head__title">${esc(t('dev_title'))}</h1></header>
    ${aiCard()}
    ${intro}
    ${who === 'owner' ? `<section class="section dev">
      <h2 class="section__title">SQL</h2>
      <form class="dev-form" data-sql>
        <label class="sr-only" for="dev-sql">SQL</label>
        <textarea id="dev-sql" class="dev-sql" rows="6" spellcheck="false">${esc(initial)}</textarea>
        <div class="dev-actions"><button class="btn btn--primary" type="submit">Run</button><span class="dev-hint">⌘↵ · read-only DuckDB · ${MAX_ROWS} rows max</span></div>
      </form>
      <div data-result></div>
    </section>` : ''}
    <section class="section dev">
      <h2 class="section__title">REST</h2>
      <ul class="dev-list">
        <li><a class="link" href="/api/docs">${esc(origin)}/api/docs</a> <a class="link" href="/api/openapi.json">OpenAPI</a></li>
        <li><code>GET /api/sources</code> · <code>GET /api/sources/{id}/records</code>${who === 'owner' ? ' · <code>POST /api/query</code>' : ''}</li>
        <li><code>GET /api/hubs</code> · <code>GET /api/views/{id}</code> · <code>GET /api/sources/{id}/preview</code></li>
      </ul>
      ${who === 'owner' ? `<h2 class="section__title">MCP</h2>
      <pre class="dev-code">{ "mcpServers": { "openua": { "type": "http", "url": "${esc(origin)}/mcp" } } }</pre>
      <p class="dev-hint">stdio: <code>openua mcp</code></p>` : ''}
    </section>`;
  bindAiCard(view);
  if (who !== 'owner') return;
  const form = $('[data-sql]', view);
  const area = $('#dev-sql', view);
  const out = $('[data-result]', view);
  const run = async () => {
    out.innerHTML = '<p class="dev-meta">…</p>';
    try {
      out.innerHTML = resultTable(await post('/api/query', { sql: area.value, limit: MAX_ROWS }));
    } catch (error) {
      out.innerHTML = `<p class="msg__error" role="alert">${esc(error.message)}</p>`;
    }
  };
  form.addEventListener('submit', (e) => { e.preventDefault(); run(); });
  area.addEventListener('keydown', (e) => { if (e.key === 'Enter' && (e.metaKey || e.ctrlKey)) { e.preventDefault(); run(); } });
  if (sourceId) run();
}
