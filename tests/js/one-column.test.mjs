// Up to 1024 px the page is one column. A block that still spans two there makes a second column and squeezes the
// others to a strip (the crime page, 26 December): every two-column rule needs a one-column rule at least as strong.
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { test } from 'node:test';

const css = readFileSync(new URL('../../web/styles.css', import.meta.url), 'utf8').replace(/\/\*[\s\S]*?\*\//g, '');
const start = css.indexOf('@media (max-width: 1024px) {', css.indexOf('.blocks {'));
const narrow = css.slice(start, css.indexOf('\n}', start));
const rules = (text, span) => [...text.matchAll(/([^{}]+)\{\s*grid-column: span (\d);\s*\}/g)]
  .filter((m) => m[2] === span).flatMap((m) => m[1].split(',').map((s) => s.trim())).filter((s) => s.includes('.block'));
const strength = (selector) => (selector.match(/[.:][a-z]/g) || []).length;
const bare = (selector) => selector.replace(/:nth-child\([^)]*\)/g, '');

test('one column: every block that takes two columns on a wide screen takes one on a narrow one', () => {
  const wide = rules(css.slice(0, start), '2').filter((s) => s.startsWith('.blocks >'));
  const one = rules(narrow, '1');
  assert.ok(wide.length >= 4 && one.length >= 4, `${wide.length} wide, ${one.length} narrow rules found`);
  for (const selector of wide) {
    const answer = one.filter((s) => bare(s) === bare(selector)).map(strength);
    assert.ok(answer.some((n) => n >= strength(selector)), `nothing on a narrow screen is as strong as "${selector}"`);
  }
});
