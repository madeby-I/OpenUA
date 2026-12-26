// The Worker copilot's language helpers give the same results as openua/copilot_lang.py (tests/test_copilot_lang.py).
import assert from 'node:assert/strict';
import test from 'node:test';

import { chipName, contextLine, localize, localizeText } from '../src/copilot_lang.js';

const VIEW = {
  title: { uk: 'Ціни на пальне', en: 'Fuel prices' },
  machine_translated: true,
  blocks: [{ rows: [{ region: 'Черкаська', region__en: 'Cherkasy region', price: 56.4, chain: 'Фактор' }] }],
};

test('an English reader gets the English twin and label, a Ukrainian one the original', () => {
  assert.deepEqual(localize(VIEW, 'en'), { title: 'Fuel prices', blocks: [{ rows: [{ region: 'Cherkasy region', price: 56.4, chain: 'Фактор' }] }] });
  assert.deepEqual(localize(VIEW, 'uk'), { title: 'Ціни на пальне', blocks: [{ rows: [{ region: 'Черкаська', price: 56.4, chain: 'Фактор' }] }] });
  assert.equal(VIEW.blocks[0].rows[0].region, 'Черкаська');
  assert.equal(localizeText('not json', 'en'), 'not json');
});

test('the context line has Kyiv time and the page language', () => {
  const winter = new Date(Date.UTC(2026, 11, 25, 2, 5));
  assert.equal(contextLine('en', winter), 'Now: 25 December 2026, 04:05 Kyiv time. The page the person is on is in English.');
  assert.match(contextLine('xx', winter), /is in Ukrainian\.$/);
});

test('chips put the publisher first once', () => {
  assert.equal(chipName('Official exchange rates', 'National Bank of Ukraine'), 'National Bank of Ukraine · Official exchange rates');
  assert.equal(chipName('NBU official exchange rates', 'National Bank of Ukraine'), 'NBU official exchange rates');
  assert.equal(chipName('Офіційний курс гривні НБУ', 'Національний банк України'), 'Офіційний курс гривні НБУ');
  assert.equal(chipName('Minfin fuel prices', 'Minfin.com.ua'), 'Minfin fuel prices');
  assert.equal(chipName('Курс НБУ', ''), 'Курс НБУ');
});
