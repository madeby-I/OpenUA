// Take it with you: a CSV of exactly the rows a block shows, the page's link, and a one-line citation.
import { dateLine, publisherName } from './dates.js';
import { dataText, formatDate, isNumeric, toNumber, unitText } from './format.js';
import { pick, t } from './i18n.js';

let current = null; // {title, blocks, id} of the page on screen

export function setPage(meta) {
  current = meta;
}

// A spreadsheet runs a cell that starts like a formula; upstream titles are not ours to trust.
const FORMULA_START = /^[=+\-@\t\r]/;
const PLAIN_NUMBER = /^[+-]?\d+(\.\d+)?$/;

export function csvCell(value) {
  let text = String(value ?? '');
  if (FORMULA_START.test(text) && !PLAIN_NUMBER.test(text)) text = `'${text}`;
  return /[",;\r\n]/.test(text) ? `"${text.replace(/"/g, '""')}"` : text;
}

function header(field) {
  const label = pick(field.label) || t('item');
  if (field.format === 'percent') return `${label} (%)`;
  return field.unit ? `${label} (${unitText(field.unit)})` : label;
}

/** Numbers stay plain numbers (a spreadsheet can sum them); text is in the page language. */
function cell(row, field) {
  const raw = row[field.key];
  if (isNumeric(field) && !field.map) return toNumber(raw) ?? '';
  if (field.format === 'link') return raw ?? '';
  const text = dataText(row, field.key, field);
  return text === '—' ? '' : text;
}

function columns(block) {
  if (block.type !== 'cards' || !block.card) return block.fields;
  const spec = block.card;
  const text = (key, label) => ({ key, label, format: 'text' });
  return [
    text(spec.title, { uk: 'Назва', en: 'Title' }),
    ...(spec.subtitle ? [text(spec.subtitle, { uk: 'Опис', en: 'Details' })] : []),
    ...[spec.value, spec.date, spec.badge, ...(spec.meta || [])].filter(Boolean),
    ...(spec.link ? [{ key: spec.link, label: { uk: 'Посилання', en: 'Link' }, format: 'link' }] : []),
  ];
}

/** The CSV text of a block: human column names, the given rows, then source, date and link. */
export function blockCsv(block, order, { url = '' } = {}) {
  const fields = columns(block);
  const rows = (order || block.rows.map((_, i) => i)).map((i) => block.rows[i]).filter(Boolean);
  const when = dateLine(block); // with its source: tomorrow's NBU rate is "official rate for", as on the page
  const lines = [
    fields.map(header),
    ...rows.map((row) => fields.map((f) => cell(row, f))),
    [],
    [t('csv_source'), publisherName(block.source)],
    [t('csv_date'), when ? when.date : ''],
    [t('csv_link'), url],
  ];
  return `\ufeff${lines.map((line) => line.map(csvCell).join(',')).join('\r\n')}\r\n`;
}

/** "Title". Publisher, period. OpenUA, URL (accessed 25 Dec 2026). */
export function citation({ title, items = [], url, now = new Date() }) {
  const dated = items.filter(Boolean);
  const publishers = [...new Set(dated.map((item) => publisherName(item.source)).filter(Boolean))].join('; ');
  const period = dated.map((item) => dateLine(item)?.date).find(Boolean);
  const quoted = t('cite') === 'Cite' ? `“${title}”` : `«${title}»`;
  const lead = [publishers, period || ''].filter(Boolean).join(', ');
  return `${quoted}. ${lead ? `${lead}. ` : ''}OpenUA, ${url} (${t('accessed')} ${formatDate(now)}).`;
}

// ------------------------------------------------------------------ in the browser
export async function copyText(text) {
  try {
    await navigator.clipboard.writeText(text);
    return true;
  } catch (_) { // plain http on a tailnet address has no clipboard API
    const area = Object.assign(document.createElement('textarea'), { value: text, readOnly: true });
    area.style.cssText = 'position:fixed;opacity:0';
    document.body.append(area);
    area.select();
    const ok = document.execCommand('copy');
    area.remove();
    return ok;
  }
}

function say(root, text) {
  const status = root.querySelector('[data-action-status]');
  if (!status) return;
  status.textContent = text;
  clearTimeout(status.timer);
  status.timer = setTimeout(() => { status.textContent = ''; }, 2500);
}

/** Put a word on a button for a moment, so a click that changes nothing on the page still answers. */
function flash(label, text) {
  if (!label) return;
  label.dataset.label = label.dataset.label || label.textContent;
  label.textContent = text;
  clearTimeout(label.timer);
  label.timer = setTimeout(() => { label.textContent = label.dataset.label; }, 2500);
}

function download(name, text) {
  const link = document.createElement('a');
  link.href = URL.createObjectURL(new Blob([text], { type: 'text/csv;charset=utf-8' }));
  link.download = name;
  document.body.append(link);
  link.click();
  link.remove();
  setTimeout(() => URL.revokeObjectURL(link.href), 1000);
}

function shownOrder(box) {
  const marked = [...box.querySelectorAll('[data-i]')];
  if (!marked.length) return null;
  return marked.filter((el) => !el.hidden).map((el) => Number(el.dataset.i));
}

function onCsv(button) {
  const box = button.closest('[data-block]');
  const block = current && current.blocks[Number(box.dataset.block)];
  if (!block) return;
  const name = `openua-${current.id || 'page'}-${Number(box.dataset.block) + 1}.csv`;
  flash(button.querySelector('span'), t('csv_saved'));
  download(name, blockCsv(block, shownOrder(box), { url: location.href }));
}

function onCite(button) {
  const box = document.getElementById(button.getAttribute('aria-controls'));
  if (!box || !current) return;
  const open = box.hidden;
  box.hidden = !open;
  button.setAttribute('aria-expanded', String(open));
  if (!open) return;
  const text = citation({ title: current.title, items: [current.headline, ...(current.blocks || [])], url: location.href });
  box.querySelector('[data-cite-text]').textContent = text;
}

export function initExport(root = document) {
  root.addEventListener('click', async (e) => {
    const csv = e.target.closest('[data-csv]');
    if (csv) { onCsv(csv); return; }
    const cite = e.target.closest('[data-cite]');
    if (cite) { onCite(cite); return; }
    const link = e.target.closest('[data-copy-link]');
    const quote = e.target.closest('[data-copy-cite]');
    if (!link && !quote) return;
    const text = link ? location.href : quote.closest('.cite').querySelector('[data-cite-text]').textContent;
    if (await copyText(text)) say((link || quote).closest('.page-tools') || document, t('copied'));
  });
}
