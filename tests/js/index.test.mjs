// The portal page preloads every module it will import, and fetches nothing from other origins.
import assert from 'node:assert/strict';
import { readFileSync, readdirSync } from 'node:fs';
import { test } from 'node:test';

const web = new URL('../../web/', import.meta.url);
const html = readFileSync(new URL('index.html', web), 'utf8');

test('every module in web/js is preloaded, and only those', () => {
  const modules = readdirSync(new URL('js/', web)).filter((f) => f.endsWith('.js')).sort();
  const preloaded = [...html.matchAll(/<link rel="modulepreload" href="js\/([^"]+)">/g)].map((m) => m[1]).sort();
  assert.deepEqual(preloaded, modules);
});

test('no third-party origins: fonts are self-hosted', () => {
  assert.doesNotMatch(html, /(?:href|src)="https?:\/\//, "no stylesheet, script or font from another site");
  const css = readFileSync(new URL('tokens.css', web), 'utf8');
  for (const [, file] of css.matchAll(/url\("fonts\/([^"]+)"\)/g)) {
    assert.ok(readdirSync(new URL('fonts/', web)).includes(file), file);
  }
  assert.match(css, /font-display: swap/);
  assert.match(css, /"Inter Fallback"; src: local\("Arial"\); size-adjust/);
});
