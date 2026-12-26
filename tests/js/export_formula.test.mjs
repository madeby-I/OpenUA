// A title from a publisher must reach a spreadsheet as text, never as a formula (web/js/export.js).
import assert from 'node:assert/strict';
import { test } from 'node:test';

import { csvCell } from '../../web/js/export.js';

test('text that starts like a formula is quoted off; numbers stay numbers', () => {
  for (const bad of ['=HYPERLINK("x")', '+cmd', '-2+3', '@SUM(1)', '\t=1', '\r=1']) {
    assert.match(csvCell(bad), /^"?'/, JSON.stringify(bad));
  }
  assert.equal(csvCell(-5), '-5');
  assert.equal(csvCell('-12.5'), '-12.5');
  assert.equal(csvCell('Київ'), 'Київ');
});
