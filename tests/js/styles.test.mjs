// What the style sheets promise everywhere on the site.
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { test } from 'node:test';

const css = (name) => readFileSync(new URL(`../../web/${name}`, import.meta.url), 'utf8');

test('an element marked hidden is hidden, whatever its class shows it as (a button, a flex row)', () => {
  assert.match(css('styles.css'), /^\[hidden\] \{ display: none !important; \}$/m);
  for (const name of ['styles.css', 'copilot.css', 'tokens.css']) {
    assert.doesNotMatch(css(name).replace(/^\[hidden\] \{ display: none !important; \}$/m, ''), /\[hidden\]\s*\{[^}]*!important/, `${name}: one rule says it`);
  }
});
