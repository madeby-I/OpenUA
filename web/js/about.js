// About (#/about): what this is, who made it and why, how it works, how fresh, what it leaves out. Under 280 words.
import { get } from './api.js';
import { esc } from './format.js';
import { lang, t } from './i18n.js';
import { roundOf } from './pulse.js';
import { crumbs } from './ui.js';

const TEXT = {
  uk: {
    title: 'Про OpenUA',
    built: 'Хто це зробив',
    builtText: 'Іван Середюк. Це незалежний проєкт, не державний сайт.',
    why: 'Навіщо я роблю OpenUA',
    whyText: [
      'Мені потрібна була одна зрозуміла панель, де кожне число має надійне джерело.',
      'OpenUA — для українських підприємців і бізнесу та для міжнародних інвесторів, які придивляються до українського ринку й потребують економічних даних, які можна перевірити.',
      'Найважче було вирішити, як бути з копілотом. Кожна відповідь коштує грошей, тож дати всім свій ключ неможливо. Закривати копілот теж не хотілося. Тому запитувати можна зі своїм ключем: він іде напряму до обраного сервісу ШІ й ніколи не проходить через OpenUA.',
    ],
    how: 'Як це працює',
    steps: [
      'Ми читаємо понад тисячу відкритих джерел за розкладом.',
      'Очищаємо дані й зберігаємо їхню власну дату.',
      'Перекладаємо тексти англійською.',
    ],
    fresh: 'Наскільки свіжі',
    freshText: 'Під кожним числом стоїть період, за який воно, і хто його опублікував. Якщо джерело відстає, біля дати з’являється жовта крапка.',
    every: 'Кожні {n} хвилин питаємо джерела, чи щось змінилося. Місячна цифра може мати кілька тижнів і бути найновішою. Дуже великі файли й сайти з лімітом запитів перевіряємо рідше, як саме, видно на сторінці джерела.',
    policy: 'Що ми свідомо не показуємо',
    policyText: 'Приватних людей: імена, адреси, телефони, дати народження. Джерела переважно про людей вимкнені. Сайти, які просять їх не читати, ми не читаємо.',
    license: 'Ліцензія даних і код',
    licenseText: 'Найчастіша ліцензія даних: CC BY 4.0. Точна вказана на сторінці кожного джерела.',
    code: 'Код буде відкритим.',
    codeOpen: 'Код відкритий.',
    codeLink: 'Код',
  },
  en: {
    title: 'About OpenUA',
    built: 'Who made it',
    builtText: 'Ivan Serediuk. It is an independent project, not a government site.',
    why: 'Why I built OpenUA',
    whyText: [
      'I wanted one clear dashboard where every number comes from a legitimate source.',
      'It is for Ukrainian entrepreneurs and business people, and for international investors who are looking at the Ukrainian market and need economic information they can check.',
      'The hardest decision was the copilot. Every answer costs money, so I couldn’t let everyone use my key. I didn’t want to close it either. So visitors can ask with their own key, which goes straight to the AI service they choose and never through OpenUA.',
    ],
    how: 'How it works',
    steps: [
      'We read over a thousand public sources on a schedule.',
      'We clean the data and keep its own date.',
      'We translate the text into English.',
    ],
    fresh: 'How fresh',
    freshText: 'Under every number you see the period it is for and who published it. A yellow dot by the date means the source is late.',
    every: 'Every {n} minutes we ask the sources what changed. A monthly figure can be weeks old and still the newest there is. Very large files and sites that limit requests are checked less often: each source’s page says how often.',
    policy: 'What we leave out on purpose',
    policyText: 'Private people: names, addresses, phones, dates of birth. Sources mostly about people are switched off. Sites that ask not to be read are not read.',
    license: 'Data licence and code',
    licenseText: 'The most common data licence is CC BY 4.0. Each source’s page states its own.',
    code: 'The code will be open source.',
    codeOpen: 'The code is open source.',
    codeLink: 'Code',
  },
};

const safeUrl = (url) => (/^https:\/\//i.test(String(url || '')) ? String(url) : '');

export async function about(view, params, parts = []) {
  const x = TEXT[lang()] || TEXT.en;
  const stats = await get('/api/stats').catch(() => ({}));
  const repo = safeUrl(stats.repo_url);
  const round = roundOf(stats);
  view.innerHTML = `
    ${crumbs([{ href: '#/', label: t('back_topics') }, { label: t('about') }])}
    <article class="about">
      <header class="page-head"><h1 class="page-head__title">${esc(x.title)}</h1></header>
      <p class="about__lead">${esc(t('home_line'))}</p>
      <section class="about__part" aria-labelledby="about-built"><h2 id="about-built">${esc(x.built)}</h2><p>${esc(x.builtText)}</p></section>
      <section class="about__part" aria-labelledby="about-why"><h2 id="about-why">${esc(x.why)}</h2>${x.whyText.map((p) => `<p>${esc(p)}</p>`).join('')}</section>
      <section class="about__part" aria-labelledby="about-how"><h2 id="about-how">${esc(x.how)}</h2>
        <ol class="about__steps">${x.steps.map((s) => `<li>${esc(s)}</li>`).join('')}</ol></section>
      <section class="about__part" aria-labelledby="about-fresh"><h2 id="about-fresh">${esc(x.fresh)}</h2>${round ? `<p>${esc(x.every.replace('{n}', Math.round(round / 60)))}</p>` : ''}<p>${esc(x.freshText)}</p></section>
      <section class="about__part" id="policy" aria-labelledby="about-policy"><h2 id="about-policy">${esc(x.policy)}</h2><p>${esc(x.policyText)}</p></section>
      <section class="about__part" aria-labelledby="about-license"><h2 id="about-license">${esc(x.license)}</h2><p>${esc(x.licenseText)}
        ${esc(repo ? x.codeOpen : x.code)}${repo ? ` <a class="link" href="${esc(repo)}" rel="noopener">${esc(x.codeLink)} ↗</a>` : ''}</p></section>
    </article>`;
  if (parts[1] === 'policy') requestAnimationFrame(() => view.ownerDocument.getElementById('policy')?.scrollIntoView({ block: 'start' }));
}
