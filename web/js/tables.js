// Long tables: a filter box past 12 rows (Odesa was at the bottom of a city list) and sort by any column.
// Works on the drawn table in place: rows carry data-i (their place in the data, for the CSV) and each cell a
// data-v (its raw value), so sorting never re-reads formatted text like "41,50 ₴".
import { esc } from './format.js';
import { lang, t } from './i18n.js';

const FILTER_FROM = 12;
export const ROWS_SHOWN = 10;

/** The filter box and (for phones, where headers are hidden) a sort menu, for a table with many rows. */
export function tableTools(labels, count, title) {
  if (count <= FILTER_FROM) return '';
  const options = labels.flatMap((label, i) => [
    `<option value="${i}:ascending">${esc(label)} ↑</option>`,
    `<option value="${i}:descending">${esc(label)} ↓</option>`,
  ]).join('');
  return `<div class="tabletools">
    <label class="tabletools__filter"><span class="sr-only">${esc(`${t('filter_rows')} ${title}`)}</span><input type="search" data-filter placeholder="${esc(t('filter_rows'))}" autocomplete="off"></label>
    <label class="tabletools__sort"><span class="sr-only">${esc(t('sort_by'))}</span><select data-sort-select><option value="">${esc(t('sort_by'))}…</option>${options}</select></label>
    <span class="tabletools__count" data-filter-count aria-live="polite"></span>
  </div>`;
}

/** A sortable column header. */
export function sortHeader(label, numeric) {
  return `<button class="th-sort${numeric ? ' th-sort--num' : ''}" type="button" data-sort>${label}<span class="th-sort__mark" aria-hidden="true"></span></button>`;
}

function compare(a, b, dir) {
  const x = Number(a);
  const y = Number(b);
  const both = a !== '' && b !== '' && Number.isFinite(x) && Number.isFinite(y);
  const order = both ? x - y : String(a).localeCompare(String(b), lang() === 'uk' ? 'uk' : 'en', { numeric: true });
  return dir === 'ascending' ? order : -order;
}

function sortTable(box, col, dir) {
  const table = box.querySelector('table');
  const body = table && table.tBodies[0];
  if (!body) return;
  table.querySelectorAll('thead th').forEach((th, i) => {
    if (i === col) th.setAttribute('aria-sort', dir); else th.removeAttribute('aria-sort');
  });
  const value = (tr) => tr.children[col]?.dataset.v ?? '';
  const rows = [...body.rows].sort((a, b) => compare(value(a), value(b), dir));
  rows.forEach((tr, i) => { tr.classList.toggle('is-extra', i >= ROWS_SHOWN); body.append(tr); });
  const menu = box.querySelector('[data-sort-select]');
  if (menu) menu.value = `${col}:${dir}`;
}

function filterTable(box, query) {
  const q = query.trim().toLowerCase();
  const rows = [...box.querySelectorAll('tbody tr')];
  let shown = 0;
  rows.forEach((tr) => {
    const hit = !q || tr.textContent.toLowerCase().includes(q);
    tr.hidden = !hit;
    if (hit) shown += 1;
  });
  box.classList.toggle('is-filtering', Boolean(q));
  const count = box.querySelector('[data-filter-count]');
  if (count) count.textContent = q ? `${shown} ${t('rows_of')} ${rows.length}` : '';
}

/** Delegated listeners, set once for the whole portal. */
export function initTables(root = document) {
  root.addEventListener('input', (e) => {
    const input = e.target.closest('[data-filter]');
    if (input) filterTable(input.closest('.block'), input.value);
  });
  root.addEventListener('change', (e) => {
    const menu = e.target.closest('[data-sort-select]');
    if (!menu || !menu.value) return;
    const [col, dir] = menu.value.split(':');
    sortTable(menu.closest('.block'), Number(col), dir);
  });
  root.addEventListener('click', (e) => {
    const button = e.target.closest('[data-sort]');
    if (!button) return;
    const th = button.closest('th');
    const col = [...th.parentElement.children].indexOf(th);
    sortTable(button.closest('.block'), col, th.getAttribute('aria-sort') === 'ascending' ? 'descending' : 'ascending');
  });
}
