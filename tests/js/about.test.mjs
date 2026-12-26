// About: "Why I built OpenUA" stands right after "Who made it", in both languages, with the READMEs' own words.
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { test } from 'node:test';

globalThis.document = { documentElement: {}, addEventListener() {} };
const { setLang } = await import('../../web/js/i18n.js');
const { about } = await import('../../web/js/about.js');
const { esc } = await import('../../web/js/format.js');

async function page(lang, stats = {}) {
  setLang(lang);
  globalThis.fetch = async () => new Response(JSON.stringify(stats), { headers: { 'Content-Type': 'application/json' } });
  const view = { innerHTML: '' };
  await about(view, {});
  return view.innerHTML;
}

/** The title and the paragraphs of a README section, each on one line. */
function section(file, title) {
  const text = readFileSync(new URL(`../../${file}`, import.meta.url), 'utf8');
  const body = text.split(`\n## ${title}\n`)[1].split('\n## ')[0];
  return body.trim().split('\n\n').map((p) => p.replaceAll('\n', ' '));
}

for (const [lang, file, title] of [['en', 'README.md', 'Why I built OpenUA'], ['uk', 'README.uk.md', 'Навіщо я роблю OpenUA']]) {
  test(`${lang}: the reason has three paragraphs, the same ones as in ${file}`, async () => {
    const html = await page(lang);
    const ids = [...html.matchAll(/<h2 id="([^"]+)"/g)].map((m) => m[1]);
    assert.equal(ids[ids.indexOf('about-built') + 1], 'about-why');
    const part = html.split('aria-labelledby="about-why">')[1].split('</section>')[0];
    assert.ok(part.includes(`>${title}</h2>`));
    const shown = [...part.matchAll(/<p>(.*?)<\/p>/g)].map((m) => m[1]);
    assert.equal(shown.length, 3);
    assert.deepEqual(shown, section(file, title).map(esc));
  });
}
