// How a chat looks: questions, answers with their actions, the answer being written, the box. HTML only;
// copilot.js owns the conversation and what the buttons do.
import { w } from './chatwords.js';
import { esc } from './format.js';
import { locale, sourceName, t } from './i18n.js';
import { icon } from './icons.js';
import { markdown, settled } from './ui.js';

export function sourcesHtml(items) {
  if (!items || !items.length) return '';
  return `<p class="msg__sources"><span>${esc(t('sources_used'))}:</span> ${items.map((s) => `<a class="chip chip--small" href="#/s/${encodeURIComponent(s.id)}">${esc(sourceName(s))}</a>`).join('')}</p>`;
}

/** With the visitor's own key: what the answer cost them, in tokens. */
function usageHtml(usage) {
  if (!usage) return '';
  const n = (value) => new Intl.NumberFormat(locale()).format(Number(value) || 0);
  const text = t('tokens').replace('{in}', n(usage.input)).replace('{out}', n(usage.output));
  return `<p class="msg__usage">${esc(`${text} · ${usage.model}`)}</p>`;
}

/** An answer written with an own key links only to addresses the data gave (ownkey/agent.js); our copilot's as before. */
export const linksOf = (m) => (m.own ? m.links || [] : null);
export const unfinished = (reply) => markdown(settled(reply.content), linksOf(reply));

const act = (name, label, id, extra = '') => `<button class="iconbtn iconbtn--sm" type="button" data-act="${name}" data-id="${esc(id)}" aria-label="${esc(label)}" title="${esc(label)}"${extra}>${icon(name)}</button>`;

function questionHtml(m, { busy, editing }) {
  if (editing) {
    return `<form class="turn-edit" data-private data-edit="${esc(m.id)}">
      <label class="sr-only" for="edit-${esc(m.id)}">${esc(w('edit'))}</label>
      <textarea class="chat__input turn-edit__input" id="edit-${esc(m.id)}" rows="2">${esc(m.content)}</textarea>
      <div class="turn-edit__row"><button class="btn btn--quiet btn--small" type="button" data-act="cancel-edit">${esc(w('cancel'))}</button><button class="btn btn--primary btn--small" type="submit">${esc(t('ask'))}</button></div>
    </form>`;
  }
  const acts = `${act('copy', w('copy'), m.id)}${busy ? '' : act('edit', w('edit'), m.id)}`;
  return `<div class="turn-q" data-private data-msg="${esc(m.id)}"><div class="acts acts--q">${acts}</div><div class="msg msg--user"><p>${esc(m.content)}</p></div></div>`;
}

/** An answer that another tab is writing now. */
function elsewhereHtml(m) {
  return `<div class="msg msg--bot is-working" data-msg="${esc(m.id)}"><p class="msg__status"><span class="pulse" aria-hidden="true"></span><span>${esc(w('elsewhere'))}</span></p><div class="msg__body" data-private>${unfinished(m)}</div></div>`;
}

function answerHtml(m, { busy }) {
  const stopped = m.stopped || m.pending; // still marked as being written, and nobody writes it: it was cut off (a reload)
  const text = stopped || m.error ? settled(m.content) : m.content;
  const acts = m.content || m.error || stopped ? `<div class="acts">${m.content ? act('copy', w('copy'), m.id) : ''}${busy ? '' : act('again', w('again'), m.id)}</div>` : '';
  return `<div class="msg msg--bot" data-msg="${esc(m.id)}"><div class="msg__body" data-private>${markdown(text, linksOf(m))}</div>${stopped ? `<p class="msg__note">${esc(t('stopped'))}</p>` : ''}${m.error ? `<p class="msg__error" role="alert">${esc(m.error)}</p>` : ''}${sourcesHtml(m.sources)}${stopped ? '' : usageHtml(m.usage)}${acts}</div>`;
}

/**
 * One message. `busy`: an answer is being written here, so nothing can be asked again. `editing`: the id of the
 * question being changed. `elsewhere`: another tab is writing this chat's unfinished answer now.
 */
export function messageHtml(m, { busy = false, editing = '', elsewhere = false } = {}) {
  if (m.role === 'user') return questionHtml(m, { busy, editing: editing && editing === m.id });
  if (m.pending && elsewhere) return elsewhereHtml(m);
  return answerHtml(m, { busy });
}

export const workingHtml = (working) => `<div class="msg msg--bot is-working"><p class="msg__status"><span class="pulse" aria-hidden="true"></span><span data-status>${esc(working.status || t('thinking'))}</span></p><div class="msg__body" data-private>${unfinished(working.reply)}</div></div>`;

/** The box: the question, the model or the way to bring a key, Ask or Stop. */
export function boxHtml({ id, placeholder, max, keyButton, temporary }) {
  return `<form class="chat__form cwbox${temporary ? ' cwbox--temp' : ''}" data-form>
    <label class="sr-only" for="${id}">${esc(t('ask'))}</label>
    <textarea id="${id}" class="chat__input" rows="1" placeholder="${esc(placeholder)}" maxlength="${max}"></textarea>
    <div class="cwbox__row"><div class="cwbox__own" data-own>${keyButton ? `<button class="btn btn--quiet btn--small cwbox__key" type="button" data-act="key">${icon('key')}<span>${esc(t('own_key'))}</span></button>` : ''}</div><button class="btn chat__send" type="submit"></button></div>
  </form>`;
}

/** One line over the box: a chat deleted elsewhere, a browser that keeps nothing, old chats gone to make room. */
export const noticeHtml = (text) => (text ? `<p class="chat__notice" role="status">${esc(text)}</p>` : '<p class="chat__notice" role="status" hidden></p>');

export const latestHtml = () => `<button class="cwlatest" type="button" data-act="latest" aria-label="${esc(w('latest'))}" title="${esc(w('latest'))}" hidden>${icon('down')}</button>`;
