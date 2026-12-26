// A wrong or cut address: a heading that says so, then the ways on: search, all data and the topics.
import { get } from './api.js';
import { esc } from './format.js';
import { pick, t } from './i18n.js';
import { icon } from './icons.js';
import { crumbs } from './ui.js';

/** The page itself; `hubs` (the topics) may be empty when they cannot be loaded either. */
export function notFoundHtml(hubs = []) {
  const topics = hubs.map((h) => `<a class="chip" href="#/t/${encodeURIComponent(h.id)}">${esc(pick(h.title))}</a>`).join('');
  return `${crumbs([{ href: '#/', label: t('back_topics') }, { label: t('not_found') }])}
    <header class="page-head"><h1 class="page-head__title">${esc(t('not_found'))}</h1></header>
    <div class="askrow">
      <button class="btn btn--primary" type="button" data-open-search>${icon('search')}${esc(t('find'))}</button>
      <a class="btn" href="#/data">${esc(t('all_data'))}</a>
    </div>
    ${topics ? `<nav class="sourcerow" aria-label="${esc(t('topics'))}"><span class="sourcerow__label">${esc(t('topics'))}</span>${topics}</nav>` : ''}`;
}

export async function notFound(view) {
  const hubs = await get('/api/hubs').catch(() => []);
  view.innerHTML = notFoundHtml(Array.isArray(hubs) ? hubs : []);
}
