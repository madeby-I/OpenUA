// What the own-key copilot says to its reader, in both languages. A service's own error text is never
// shown (it can repeat part of the key): each case has our words, with what to do next.

import { lang } from '../i18n.js';
import { SERVICES } from '../ownkey.js';

export const STATUS = {
  list_sources: { uk: 'Шукаю потрібні дані…', en: 'Finding the right data…' },
  describe_source: { uk: 'Відкриваю: {names}…', en: 'Opening {names}…' },
  get_records: { uk: 'Дивлюся: {names}…', en: 'Reading {names}…' },
  lake_stats: { uk: 'Перевіряю, наскільки свіжі дані…', en: 'Checking how fresh the data is…' },
  list_views: { uk: 'Шукаю потрібну сторінку порталу…', en: 'Finding the right portal page…' },
  read_view: { uk: 'Відкриваю сторінку «{view}»…', en: 'Opening the “{view}” page…' },
};

export const ERRORS = {
  key: { uk: '{company} не приймає цей ключ. Перевірте його або створіть новий.', en: '{company} does not accept this key. Check it, or make a new one.' },
  credit: { uk: 'На цьому ключі закінчилися кошти. Поповніть рахунок у {company}.', en: 'This key has no credit left. Top up your {company} account.' },
  rate: { uk: '{company} обмежує цей ключ. Спробуйте за хвилину.', en: '{company} is limiting this key. Try again in a minute.' },
  model: { uk: 'Ця модель недоступна для вашого ключа. Оберіть іншу.', en: 'This model is not available for your key. Choose another one.' },
  none: { uk: 'У цього ключа немає моделей, які вміють шукати в даних.', en: 'This key has no models that can look things up in the data.' },
  denied: { uk: '{company} не дозволяє цей запит: перевірте права ключа й чи працює сервіс у вашій країні.', en: "{company} refused this request: check the key's permissions, and that the service works in your country." },
  browser: { uk: 'Організація цього ключа не дозволяє запити з браузера. Візьміть ключ іншої організації.', en: "This key's organization does not allow requests from a browser. Use a key from another organization." },
  network: { uk: 'Немає звʼязку з {company}. Перевірте інтернет.', en: "Can't reach {company}. Check your connection." },
  down: { uk: '{company} зараз не відповідає. Спробуйте ще раз.', en: '{company} is not answering right now. Please try again.' },
  site: { uk: 'Дані OpenUA не завантажились. Спробуйте ще раз.', en: "OpenUA's data did not load. Please try again." },
  cut: { uk: 'Відповідь обірвалася. Запитайте ще раз.', en: 'The answer broke off. Please ask again.' },
  empty: { uk: 'Модель не дала відповіді. Запитайте ще раз або оберіть іншу модель.', en: 'The model gave no answer. Ask again, or choose another model.' },
  refused: { uk: 'На це питання модель не відповідає.', en: "The model can't answer that." },
  long: { uk: 'Питання вийшло задовгим. Спробуйте запитати вужче.', en: 'That took too long. Try a narrower question.' },
  context: { uk: 'Розмова задовга для цієї моделі. Почніть нову або оберіть іншу модель.', en: 'This chat is too long for this model. Start a new chat, or choose another model.' },
  small: { uk: 'Ця модель уміє писати лише короткі відповіді. Оберіть іншу.', en: 'This model can only write short answers. Choose another one.' },
  shape: { uk: 'Це не схоже на ключ {company}. Скопіюйте його повністю або змініть сервіс.', en: 'This does not look like a key from {company}. Copy all of it, or change the service.' },
};

export const FORM = {
  uk: {
    service: 'Сервіс', key: 'Ключ API', get: 'Отримати ключ', where: 'Ключ лишається в цьому браузері й надсилається лише до {company}.',
    remember: 'Запамʼятати на цьому пристрої', go: 'Продовжити', checking: 'Перевіряю…', cancel: 'Скасувати', title: 'Запитуйте зі своїм ключем',
    model: 'Модель', yours: 'Ваш ключ', other: 'Інший ключ', remove: 'Видалити ключ', names: 'дані',
  },
  en: {
    service: 'Service', key: 'API key', get: 'Get a key', where: 'The key stays in this browser and goes only to {company}.',
    remember: 'Remember on this device', go: 'Continue', checking: 'Checking…', cancel: 'Cancel', title: 'Ask with your own key',
    model: 'Model', yours: 'Your key', other: 'Use another key', remove: 'Remove key', names: 'the data',
  },
};

/** Our sentence for a failure of a visitor's service. Anything unknown reads as "not answering". */
export const errorText = (code, service) => (ERRORS[code] || ERRORS.down)[lang()].replaceAll('{company}', SERVICES[service].company);
