// A question that needs an answer before anything is deleted: a modal dialog the browser draws (<dialog>), so
// focus stays inside it, Escape closes it, and focus goes back where it was. Its text may name a chat: private.
import { esc } from './format.js';

let count = 0;

/**
 * Ask, and resolve with 'yes', 'no', or null when the dialog was closed some other way (Escape, a click beside it).
 * Focus starts on the second button: the one that keeps things as they are. When it closes, focus goes to `back` when
 * given: an element, or a function that finds it then (the list may have been drawn again meanwhile). Asked from a
 * menu, where it was is gone or useless: the menu went, and Safari never focuses a clicked button. Without `back`,
 * focus goes back where it was.
 */
export function choose({ title, text = '', yes, no, danger = false, back = null }) {
  const before = document.activeElement;
  count += 1;
  const id = `choose-${count}`;
  const box = document.createElement('dialog');
  box.className = 'choose';
  box.setAttribute('data-private', '');
  box.setAttribute('aria-labelledby', `${id}-title`);
  if (text) box.setAttribute('aria-describedby', `${id}-text`);
  box.innerHTML = `<form method="dialog" class="choose__form">
    <h2 class="choose__title" id="${id}-title">${esc(title)}</h2>
    ${text ? `<p class="choose__text" id="${id}-text">${esc(text)}</p>` : ''}
    <div class="choose__row"><button class="btn ${danger ? 'btn--danger' : 'btn--primary'}" value="yes">${esc(yes)}</button><button class="btn btn--quiet" value="no" autofocus>${esc(no)}</button></div>
  </form>`;
  return new Promise((resolve) => {
    box.addEventListener('click', (e) => { if (e.target === box) box.close(''); }); // beside the form
    box.addEventListener('close', () => {
      resolve(['yes', 'no'].includes(box.returnValue) ? box.returnValue : null);
      box.remove();
      const given = typeof back === 'function' ? back() : back;
      (given?.isConnected ? given : before?.isConnected ? before : null)?.focus({ preventScroll: true });
    });
    document.body.append(box);
    box.returnValue = '';
    box.showModal();
  });
}

/** True while such a question is open: Escape belongs to it, not to the panel under it. */
export const choosing = () => Boolean(document.querySelector?.('dialog.choose[open]'));
