// The form for a visitor's own key, and the small bar over a chat that uses one. The key is typed into a
// password field, checked by asking its service for models, and handed to ownkey.js. It is never shown again.
import { esc } from '../format.js';
import { lang, t } from '../i18n.js';
import { icon } from '../icons.js';
import { SERVICES, belongsTo, isRemembered, looksLikeKey, readKey, removeKey, saveKey, serviceOf, setRemembered, tidyKey, updateKey } from '../ownkey.js';
import { $ } from '../ui.js';
import { ServiceError, listModels } from './providers.js';
import { FORM, errorText } from './words.js';

const LIST_AGE_MS = 24 * 3600 * 1000; // a remembered key asks for the list of models again after a day

const options = (items, chosen) => items.map(([value, name]) => `<option value="${esc(value)}"${value === chosen ? ' selected' : ''}>${esc(name)}</option>`).join('');
const rememberToggle = (checked) => `<label class="toggle"><input type="checkbox" data-remember${checked ? ' checked' : ''}><span>${esc(FORM[lang()].remember)}</span></label>`;

// "one-time-code" is the one value that keeps browsers from filling in, and from offering to save, a password here;
// the data- attributes say the same to password managers.
const KEY_FIELD = 'type="password" autocomplete="one-time-code" autocapitalize="none" autocorrect="off" spellcheck="false" maxlength="400"'
  + ' data-1p-ignore data-bwignore data-lpignore="true" data-form-type="other"';

/**
 * Draw the form into `box`. A good key is saved, and the chat redraws itself (ownkey.js onKeyChange).
 * `signal` ends the form with the chat: a check still running is dropped, and what was typed is wiped.
 */
export function keyForm(box, { note = '', onCancel = null, signal } = {}) {
  const words = FORM[lang()];
  const saved = readKey();
  box.innerHTML = `<form class="ownkey" novalidate>
      <h2 class="ownkey__title">${esc(t('own_key'))}</h2>
      ${note ? `<p class="chat__note">${esc(note)}</p>` : ''}
      <div class="ownkey__row"><label for="own-key-service">${esc(words.service)}</label></div>
      <select id="own-key-service" class="ownkey__input">${options(Object.entries(SERVICES).map(([id, s]) => [id, s.name]), saved?.service)}</select>
      <div class="ownkey__row"><label for="own-key">${esc(words.key)}</label><a class="link" data-get target="_blank" rel="noopener noreferrer">${esc(words.get)} ↗</a></div>
      <input id="own-key" class="ownkey__input" ${KEY_FIELD} aria-describedby="own-key-where own-key-error">
      <p class="chat__note" id="own-key-where"></p>
      ${rememberToggle(isRemembered())}
      <p class="msg__error" id="own-key-error" role="alert" hidden></p>
      <div class="ownkey__actions"><button class="btn btn--primary" type="submit">${esc(words.go)}</button>${onCancel ? `<button class="btn btn--quiet" type="button" data-cancel>${esc(words.cancel)}</button>` : ''}</div>
    </form>`;
  const form = $('form', box);
  const service = $('select', form);
  const field = $('#own-key', form);
  const button = $('[type="submit"]', form);
  const error = $('#own-key-error', form);

  const drawService = () => {
    const { company, page } = SERVICES[service.value];
    $('[data-get]', form).href = page;
    $('#own-key-where', form).textContent = words.where.replace('{company}', company);
  };
  const fail = (code) => {
    error.textContent = code ? errorText(code, service.value) : '';
    error.hidden = !code;
    field.setAttribute('aria-invalid', String(Boolean(code)));
  };
  // A key's first letters name its service: the choice follows, so a key never goes to another company.
  // `chosen` is the service the visitor picked themselves: a key that names none goes nowhere else.
  let chosen = saved?.service || '';
  const followKey = () => {
    const named = serviceOf(tidyKey(field.value));
    if (named && named !== service.value) { service.value = named; chosen = ''; drawService(); }
  };
  const working = (on) => {
    for (const el of [service, field, button]) el.disabled = on;
    button.setAttribute('aria-busy', String(on));
    button.textContent = on ? words.checking : words.go;
  };

  service.addEventListener('change', () => { chosen = service.value; followKey(); drawService(); fail(''); });
  field.addEventListener('input', () => { followKey(); fail(''); });
  $('[data-cancel]', form)?.addEventListener('click', onCancel);
  form.addEventListener('submit', async (event) => {
    event.preventDefault();
    if (button.disabled) return;
    followKey();
    const key = tidyKey(field.value);
    if (!looksLikeKey(key) || !belongsTo(key, service.value, chosen)) { fail('shape'); field.focus(); return; }
    fail('');
    working(true);
    try {
      const list = await listModels(service.value, key, signal);
      if (signal?.aborted) return;
      field.value = '';
      saveKey({ service: service.value, key, ...list }, $('[data-remember]', form).checked);
    } catch (problem) {
      if (signal?.aborted) return;
      working(false);
      fail(problem instanceof ServiceError ? problem.code : 'down');
      field.focus();
    }
  });
  signal?.addEventListener('abort', () => { field.value = ''; });
  drawService();
  field.focus({ preventScroll: true });
}

/**
 * In the chat's box: the key's settings and the model. `onChange` opens the form for another key; `onRemove` and
 * `onRemember` let the chat take its saved chats along (without them the key is simply removed or moved).
 */
export function ownBar(box, { onChange, onRemove = removeKey, onRemember = () => {} }) {
  import('./agent.js').catch(() => {}); // ready before the first question
  const record = readKey();
  if (!record) return;
  const words = FORM[lang()];
  const list = (r) => options(r.models.map((m) => [m.id, m.name]), r.model);
  box.innerHTML = `<details class="chat__key"><summary class="btn btn--quiet btn--small" title="${esc(words.yours)}">${icon('key')}<span class="sr-only">${esc(words.yours)}</span></summary>
      <div class="chat__keybox"><p class="chat__note">${esc(words.where.replace('{company}', SERVICES[record.service].company))}</p>${rememberToggle(isRemembered())}
        <button class="btn btn--small" type="button" data-other>${esc(words.other)}</button><button class="btn btn--small" type="button" data-remove>${esc(words.remove)}</button></div>
    </details>
    <label class="chat__model"><span class="sr-only">${esc(words.model)}</span><select class="ownkey__input">${list(record)}</select>${icon('open', 'icon chat__model-open')}</label>`;
  box.closest('.chat').addEventListener('click', (event) => { if (!event.target.closest('.chat__key')) $('details', box).open = false; });
  $('details', box).addEventListener('keydown', (event) => { // Escape closes this menu first, then the chat
    if (event.key !== 'Escape' || !event.currentTarget.open) return;
    event.stopPropagation();
    event.currentTarget.open = false;
    $('summary', box).focus();
  });
  const model = $('select', box);
  model.addEventListener('change', () => updateKey({ model: model.value }));
  $('[data-remember]', box).addEventListener('change', (event) => { setRemembered(event.target.checked); onRemember(event.target.checked); });
  $('[data-other]', box).addEventListener('click', onChange);
  $('[data-remove]', box).addEventListener('click', () => { $('details', box).open = false; onRemove(); });
  if (Date.now() - record.at < LIST_AGE_MS) return;
  listModels(record.service, record.key).then((fresh) => {
    const now = readKey();
    if (now?.key !== record.key) return;
    updateKey({ models: fresh.models, model: fresh.models.some((m) => m.id === now.model) ? now.model : fresh.model, at: Date.now() });
    model.innerHTML = list(readKey());
  }).catch(() => {}); // the old list still works; a refused key says so when it is used
}
