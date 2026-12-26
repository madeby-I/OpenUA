// The big button that hands the whole setup to the reader's own AI: it copies two lines, the AI does the rest.
import { copyText } from './export.js';
import { esc } from './format.js';
import { lang } from './i18n.js';

/** Also printed in both READMEs; tests/test_install.py keeps the three the same. */
export const PROMPT = `Install OpenUA (Ukraine's public data) on this computer and connect it to yourself.
Follow these steps: https://raw.githubusercontent.com/madeby-I/openua/main/docs/AI_SETUP.md`;

const RESET_MS = 6000;
const WORDS = {
  uk: {
    title: 'Дайте OpenUA своєму ШІ', button: 'Скопіювати для свого ШІ', copied: 'Скопійовано. Вставте в Claude Code або Codex',
    failed: 'Не вдалося скопіювати. Виділіть текст нижче',
  },
  en: {
    title: 'Give OpenUA to your AI', button: 'Copy for your AI', copied: 'Copied. Paste it into Claude Code or Codex',
    failed: 'Copying did not work. Select the text below',
  },
};

const words = () => WORDS[lang()] || WORDS.en;

export function aiCard() {
  const w = words();
  return `<section class="section ai" aria-labelledby="ai-title">
      <h2 class="section__title" id="ai-title">${esc(w.title)}</h2>
      <button class="btn btn--primary ai__button" type="button" data-copy-ai aria-describedby="ai-prompt">${esc(w.button)}</button>
      <p class="sr-only" role="status" data-ai-status></p>
      <p class="ai__prompt" id="ai-prompt" lang="en">${esc(PROMPT)}</p>
    </section>`;
}

/** The button itself says what happened, so nothing on the page moves. */
export function bindAiCard(view, copy = copyText) {
  const button = view.querySelector('[data-copy-ai]');
  const status = view.querySelector('[data-ai-status]');
  let timer;
  button.addEventListener('click', async () => {
    const w = words();
    const said = (await copy(PROMPT)) ? w.copied : w.failed;
    button.textContent = said;
    status.textContent = said;
    clearTimeout(timer);
    timer = setTimeout(() => { button.textContent = w.button; status.textContent = ''; }, RESET_MS);
  });
}
