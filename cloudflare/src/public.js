// Public demo mode: one switch (wrangler.jsonc vars.PUBLIC_DEMO = "1") opens the portal to anybody.
//   - guests get the portal without a link; owner and invited testers keep their cookies (theirs win)
//   - guests are never tracked: no /t.js, no cookie, no notice (only anonymous daily totals: counts.js)
//   - /admin stays owner-only (404 for everyone else), the copilot has guest limits (guest.js)
//   - search engines may index the portal: robots.txt, sitemap.xml, canonical and Open Graph tags
// Off (anything but "1"), everything behaves as the private copy always did.

import { guestCopilotOpen } from './guest.js';

export const GUEST = Object.freeze({ kind: 'guest', id: 'guest', name: 'Guest' });

export function isPublic(env) {
  return String(env.PUBLIC_DEMO ?? '').trim() === '1';
}

/** The one address the public should use (vars.PUBLIC_URL), when the Worker answers at more than one. */
export function publicOrigin(env, origin) {
  try { return new URL(env.PUBLIC_URL).origin; } catch (_) { return origin; }
}

// Never indexed, even in public mode. The portal's data (/api/) stays crawlable so the page renders,
// but is marked noindex by its response header.
const PRIVATE_PATHS = ['/admin/', '/open/', '/t/', '/t.js', '/mcp', '/ingest/'];

export function robotsTxt(env, origin) {
  if (!isPublic(env)) return 'User-agent: *\nDisallow: /\n';
  return ['User-agent: *', 'Allow: /', ...PRIVATE_PATHS.map((p) => `Disallow: ${p}`), '', `Sitemap: ${origin}/sitemap.xml`, ''].join('\n');
}

/** The portal routes pages with #fragments, which search engines ignore: the home page in both languages. */
export function sitemapXml(rawOrigin) {
  const origin = escapeHtml(rawOrigin);
  const alternates = `<xhtml:link rel="alternate" hreflang="uk" href="${origin}/"/>`
    + `<xhtml:link rel="alternate" hreflang="en" href="${origin}/?lang=en"/>`
    + `<xhtml:link rel="alternate" hreflang="x-default" href="${origin}/"/>`;
  const url = (loc) => `<url><loc>${loc}</loc>${alternates}<changefreq>hourly</changefreq></url>`;
  return '<?xml version="1.0" encoding="UTF-8"?>\n'
    + '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9" xmlns:xhtml="http://www.w3.org/1999/xhtml">'
    + `${url(`${origin}/`)}${url(`${origin}/?lang=en`)}</urlset>\n`;
}

/** X-Robots-Tag for a path: null means "may be indexed" (public mode, portal pages only). */
export function robotsTag(env, pathname) {
  if (!isPublic(env)) return 'noindex, nofollow';
  const path = pathname.toLowerCase();
  if (path.startsWith('/api/') || path === '/admin' || PRIVATE_PATHS.some((p) => path.startsWith(p))) return 'noindex, nofollow';
  return null;
}

export function pageLang(url) {
  return url.searchParams.get('lang') === 'en' ? 'en' : 'uk';
}

const SEO = {
  uk: {
    title: 'OpenUA — відкриті дані України простими словами',
    description: 'Курси валют, ціни, тендери, компанії, енергетика й тривоги з понад тисячі відкритих джерел. '
      + 'Перевіряємо кожні 15 хвилин. Українською та англійською.',
    imageAlt: 'Головна сторінка OpenUA: теми й свіжі цифри з відкритих джерел',
    locale: 'uk_UA',
  },
  en: {
    title: 'OpenUA — Ukraine’s public data, in plain words',
    description: 'Exchange rates, prices, tenders, companies, energy and alerts from over a thousand public '
      + 'Ukrainian sources, checked every 15 minutes. In English and Ukrainian.',
    imageAlt: 'The OpenUA home page: topics and fresh numbers from public sources',
    locale: 'en_GB',
  },
};

export function escapeHtml(text) {
  return String(text).replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' })[c]);
}

/** Canonical, description, hreflang and Open Graph / Twitter tags for the home page in one language. */
export function seoHead(origin, lang) {
  const seo = SEO[lang];
  const href = lang === 'en' ? `${origin}/?lang=en` : `${origin}/`;
  const image = `${origin}/og/openua-${lang}.png`;
  const other = lang === 'en' ? SEO.uk.locale : SEO.en.locale;
  const tag = (name, value, attr = 'property') => `<meta ${attr}="${name}" content="${escapeHtml(value)}">`;
  const link = (rel, url, extra = '') => `<link rel="${rel}"${extra} href="${escapeHtml(url)}">`;
  return [
    `<title>${escapeHtml(seo.title)}</title>`,
    tag('description', seo.description, 'name'),
    link('canonical', href),
    link('alternate', `${origin}/`, ' hreflang="uk"'),
    link('alternate', `${origin}/?lang=en`, ' hreflang="en"'),
    link('alternate', `${origin}/`, ' hreflang="x-default"'),
    tag('og:type', 'website'),
    tag('og:site_name', 'OpenUA'),
    tag('og:title', seo.title),
    tag('og:description', seo.description),
    tag('og:url', href),
    tag('og:locale', seo.locale),
    tag('og:locale:alternate', other),
    tag('og:image', image),
    tag('og:image:width', '1200'),
    tag('og:image:height', '630'),
    tag('og:image:type', 'image/png'),
    tag('og:image:alt', seo.imageAlt),
    tag('twitter:card', 'summary_large_image', 'name'),
    tag('twitter:title', seo.title, 'name'),
    tag('twitter:description', seo.description, 'name'),
    tag('twitter:image', image, 'name'),
  ].join('\n  ');
}

const ROLE = { owner: 'owner', tester: 'tester', guest: 'guest' };

/** The portal's own stylesheets, inlined into the page (saves three render-blocking round trips). */
export const INLINE_STYLES = ['tokens.css', 'styles.css', 'copilot.css'];

/** Replace `<link rel="stylesheet" href="name">` with the sheet's text; sheets not given stay links. */
export function inlineStyles(html, sheets) {
  return html.replace(/<link rel="stylesheet" href="([^"]+)">/g, (link, href) => {
    const css = sheets[href];
    // "</style" inside the text would end the element early: CSS never needs it, so break it.
    return typeof css === 'string' ? `<style data-href="${escapeHtml(href)}">${css.replace(/<\/(style)/gi, '<\\/$1')}</style>` : link;
  });
}

/**
 * The portal page for one visitor: their role on <html>, the analytics script for owner and testers
 * (never for guests), and in public mode the search and sharing tags. The page is a few KB, so plain
 * string edits (they also run under Node in the tests, unlike HTMLRewriter).
 */
export function renderPage(html, who, env, url, sheets = {}) {
  const role = ROLE[who.kind] || 'tester';
  const closed = who.kind === 'guest' && !guestCopilotOpen(env) ? ' data-ou-copilot="closed"' : '';
  let page = html.replace(/<html\b([^>]*)>/i, (_, attrs) => {
    const rest = attrs.replace(/\s(?:data-ou-role|data-ou-copilot|lang)="[^"]*"/gi, '');
    const lang = isPublic(env) ? pageLang(url) : (attrs.match(/\slang="([^"]*)"/i)?.[1] || 'uk');
    return `<html lang="${escapeHtml(lang)}" data-ou-role="${role}"${closed}${rest}>`;
  });
  if (isPublic(env)) {
    page = page.replace(/<title>[\s\S]*?<\/title>\s*/i, '').replace(/<meta\s+name="description"[^>]*>\s*/i, '');
    const head = seoHead(url.origin, pageLang(url));
    page = page.replace(/<\/head>/i, () => `  ${head}\n</head>`); // a function: "$" in the text stays literal
  }
  if (who.kind !== 'guest') page = page.replace(/<\/body>/i, '<script src="/t.js" defer></script></body>');
  return inlineStyles(page, sheets);
}

// Files that never change under the same name: the browser may keep them for a week.
const LONG_LIVED = /^\/(?:fonts|og)\/[a-z0-9._-]+$/;

export function cacheControl(pathname) {
  return LONG_LIVED.test(pathname) ? 'public, max-age=604800' : null;
}
