// The browser tab names the open page first, then OpenUA: bookmarks, history and search results tell pages apart.
// The copilot's pages keep a neutral title, never a chat's: a question can be private and a tab title is not.
import { t } from './i18n.js';

/** The home page's title, which is also the site's own line. */
export const homeTitle = (pulse) => `OpenUA — ${t(pulse ? 'home_title' : 'home_title_plain')}`;

/** The tab title for a route (`page` as in #/page/…) whose main heading reads `heading`; null for the home page. */
export function pageTitle(page, heading = '') {
  if (!page) return null;
  if (page === 'ask') return `${t('copilot')} — OpenUA`;
  const name = String(heading || '').replace(/\s+/g, ' ').trim();
  if (!name) return 'OpenUA';
  return /\bOpenUA\b/.test(name) ? name : `${name} — OpenUA`;
}
