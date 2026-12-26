// Bilingual UI strings. Ukrainian is the first language; English second.

const STRINGS = {
  uk: {
    skip: 'До змісту', topic: 'Тема', search: 'Пошук: курси, тендери, компанії…', topics: 'Теми', all_data: 'Усі дані', ask: 'Запитати',
    ask_placeholder: 'Запитайте будь-що: «Скільки коштує долар у банках?»', ask_send: 'Надіслати',
    home_title: 'Дані України. Кожні 15 хвилин.', home_title_plain: 'Дані України в одному місці.',
    pulse: 'Наступний пульс', pulse_now: 'оновлюємо', pulse_note: 'дані оновлюються кожні {n} хвилин', pulse_late: 'Дані запізнюються, перевірено',
    now: 'Зараз', sample_of: 'Демодані за', topics_title: 'Теми', updated_ago: 'Перевірено', data_as_of: 'Дані на', as_of: 'станом на', developers: 'Для розробників',
    back_topics: 'Усі теми', open: 'Відкрити', updated: 'Перевірено', item: 'Показник', refreshes: 'Перевіряємо', license: 'Ліцензія', website: 'Сайт',
    publisher: 'Джерело', latest: 'Останні дані', data_from: 'Дані', ask_about: 'Запитайте копілота',
    all_in_topic: 'Усі джерела в темі', also_title: 'Тут також шукають', show_all: 'Показати всі', show_less: 'Згорнути',
    unavailable: 'Дані тимчасово недоступні.', not_in_demo: 'Немає в демоданих.', nothing: 'Поки що порожньо.',
    off: 'Вимкнено', not_loaded: 'Ще не завантажено. Перше оновлення вже в черзі.', needs_key: 'Потрібен ключ доступу — адміністратор може його додати.',
    geo: 'Сайт джерела зараз не відповідає нашому серверу. Спробуємо ще раз автоматично.', docs_only: 'У джерела поки немає машинного доступу.',
    all_title: 'Усі дані',
    filter_placeholder: 'Знайти джерело…', only_available: 'Лише з даними', any_topic: 'Усі теми', results: 'джерел',
    copilot: 'Копілот', new_chat: 'Нова розмова', close: 'Закрити',
    own_key: 'Запитати зі своїм ключем', stop: 'Зупинити', stopped: 'Зупинено.', tokens: 'Токени: {in} прочитано, {out} написано',
    thinking: 'Думаю…', sources_used: 'Дані', find: 'Знайти', copilot_guest: 'Гості можуть поставити до {n} запитань на день. Решта сайту — без обмежень.', copilot_owner: 'Копілот доступний лише власнику — увійдіть у Tailscale своїм акаунтом.',
    try_asking: 'Спробуйте запитати', try_searching: 'Спробуйте знайти', search_for: 'Пошукати', every: 'кожні', min: 'хв', h: 'год', d: 'дн', hourly: 'щогодини', daily: 'щодня', weekly: 'щотижня',
    ago: 'тому', just_now: 'щойно', never: 'ще ні', more: 'Детальніше', no_results: 'Нічого не знайдено.', not_found: 'Такої сторінки немає',
    dev_title: 'Для розробників',
    switch_lang: 'English', switch_lang_aria: 'Switch to English', mt_note: '',
    latest_published: 'останні опубліковані', rate_for: 'офіційний курс на', from_day: 'з', checked_at: 'перевірено', since: 'без змін з',
    csv: 'CSV', csv_saved: 'Збережено', csv_aria: 'Завантажити таблицю CSV', copy_link: 'Копіювати посилання', copied: 'Скопійовано', cite: 'Цитувати', cite_title: 'Як послатися',
    accessed: 'дата звернення', csv_source: 'Джерело', csv_date: 'Дата даних', csv_link: 'Посилання',
    filter_rows: 'Фільтр рядків…', sort_by: 'Сортувати за', rows_of: 'з',
    about: 'Про проєкт', data_policy: 'Політика даних',
    home_line: 'Понад 1 000 відкритих джерел України в одному місці, з датами й перекладом англійською.',
  },
  en: {
    skip: 'Skip to content', topic: 'Topic', search: 'Search: rates, tenders, companies…', topics: 'Topics', all_data: 'All data', ask: 'Ask',
    ask_placeholder: 'Ask anything: “How much is the dollar at banks today?”', ask_send: 'Send',
    home_title: "Ukraine's data. Every 15 minutes.", home_title_plain: "Ukraine's data in one place.",
    pulse: 'Next pulse', pulse_now: 'arriving', pulse_note: 'data updates every {n} minutes', pulse_late: 'Numbers are late, last checked',
    now: 'Right now', sample_of: 'Demo data of', topics_title: 'Topics', updated_ago: 'Checked', data_as_of: 'Data as of', as_of: 'as of', developers: 'For developers',
    back_topics: 'All topics', open: 'Open', updated: 'Checked', item: 'Item', refreshes: 'We check', license: 'License', website: 'Website',
    publisher: 'Source', latest: 'Latest', data_from: 'Data', ask_about: 'Ask the copilot',
    all_in_topic: 'All sources in this topic', also_title: 'People here also look for', show_all: 'Show all', show_less: 'Show less',
    unavailable: 'This data is temporarily unavailable.', not_in_demo: 'Not in the demo data.', nothing: 'Nothing here yet.',
    off: 'Switched off', not_loaded: 'Not loaded yet. The first update is already queued.', needs_key: 'This source needs an access key. An administrator can add one.',
    geo: 'The source website is not answering our server right now. We will keep trying automatically.', docs_only: 'This source does not publish its data in a form we can read yet.',
    all_title: 'All data',
    filter_placeholder: 'Find a source…', only_available: 'With data only', any_topic: 'All topics', results: 'sources',
    copilot: 'Copilot', new_chat: 'New chat', close: 'Close',
    own_key: 'Ask with your own key', stop: 'Stop', stopped: 'Stopped.', tokens: 'Tokens: {in} read, {out} written',
    thinking: 'Thinking…', sources_used: 'Data', find: 'Find', copilot_guest: 'Guests can ask up to {n} questions a day. The rest of the site has no limits.', copilot_owner: 'The copilot is for the owner only — sign in to Tailscale with your account.',
    try_asking: 'Try asking', try_searching: 'Try searching', search_for: 'Search for', every: 'every', min: 'min', h: 'h', d: 'd', hourly: 'hourly', daily: 'daily', weekly: 'weekly',
    ago: 'ago', just_now: 'just now', never: 'not yet', more: 'Details', no_results: 'Nothing found.', not_found: 'There is no such page',
    dev_title: 'For developers',
    switch_lang: 'Українська', switch_lang_aria: 'Перейти на українську', mt_note: 'Titles translated automatically from Ukrainian.',
    latest_published: 'latest published', rate_for: 'official rate for', from_day: 'from', checked_at: 'checked', since: 'unchanged since',
    csv: 'CSV', csv_saved: 'Saved', csv_aria: 'Download this table as CSV', copy_link: 'Copy link', copied: 'Copied', cite: 'Cite', cite_title: 'How to cite',
    accessed: 'accessed', csv_source: 'Source', csv_date: 'Data date', csv_link: 'Link',
    filter_rows: 'Filter rows…', sort_by: 'Sort by', rows_of: 'of',
    about: 'About', data_policy: 'Data policy',
    home_line: 'Over 1,000 public Ukrainian sources in one place, dated and translated into English.',
  },
};

// Catalog categories in human words (a category can belong to a topic hub).
const CATEGORIES = {
  agriculture: ['Агро', 'Agriculture'], business: ['Бізнес', 'Business'], cities: ['Міста', 'Cities'],
  demographics: ['Населення', 'Population'], education: ['Освіта і наука', 'Education & science'], energy: ['Енергетика', 'Energy'],
  environment: ['Довкілля', 'Environment'], finance: ['Фінанси', 'Finance'], government: ['Держава', 'Government'],
  health: ['Здоровʼя', 'Health'], labor: ['Робота', 'Jobs'], legal: ['Право і суди', 'Law & courts'], logistics: ['Логістика', 'Logistics'],
  macro: ['Економіка', 'Economy'], media: ['Новини', 'News'], mobility: ['Транспорт', 'Transport'], 'open-data': ['Відкриті дані', 'Open data'],
  procurement: ['Тендери', 'Tenders'], 'real-estate': ['Нерухомість', 'Real estate'], recovery: ['Відбудова', 'Recovery'],
  retail: ['Ціни і торгівля', 'Prices & retail'], security: ['Безпека', 'Security'], startups: ['Стартапи', 'Startups'],
  telecom: ['Звʼязок', 'Telecom'], trade: ['Зовнішня торгівля', 'Foreign trade'], vehicles: ['Авто', 'Vehicles'],
};

/** Ukrainian for readers whose browser asks for it (or Russian first), English for everybody else. */
export function preferredLang(languages, saved = null) {
  if (saved === 'uk' || saved === 'en') return saved;
  const codes = (languages || []).map((l) => String(l).toLowerCase().split('-')[0]);
  return codes.includes('uk') || codes[0] === 'ru' ? 'uk' : 'en';
}

function initialLang() {
  // A shared link may name the language (/?lang=en): it wins over the saved choice.
  const asked = typeof location === 'undefined' ? null : new URLSearchParams(location.search).get('lang');
  if (asked === 'uk' || asked === 'en') return asked;
  let saved = null;
  try { saved = localStorage.getItem('openua.lang'); } catch (_) { /* storage blocked */ }
  const nav = typeof navigator === 'undefined' ? {} : navigator;
  return preferredLang(nav.languages && nav.languages.length ? nav.languages : [nav.language || ''], saved);
}

let current = initialLang();

export const lang = () => current;
export const locale = () => (current === 'uk' ? 'uk-UA' : 'en-US');
export const t = (key) => STRINGS[current][key] ?? STRINGS.en[key] ?? key;
export const pick = (text) => (text && typeof text === 'object' ? (text[current] || text.en || text.uk || '') : (text || ''));
export const categoryName = (cat) => (CATEGORIES[cat] ? CATEGORIES[cat][current === 'uk' ? 0 : 1] : cat);
// Publishers' file formats and feeds in a name help a developer, not a reader: "Kyiv shelters (city ArcGIS, GeoJSON)".
const TECH = String.raw`(?:Geo)?JSON|ArcGIS|CSV|XLSX?|XML|RSS|API|SDMX|GTFS|HDX|gzip|DF_[A-Z_]+|mirror`;
const TECH_NOTE = new RegExp(String.raw`\s*\((?=[^)]*(?:${TECH})(?![\p{L}\p{N}]))[^)]*\)`, 'gu');
const TECH_WORD = new RegExp(String.raw`\s+(?:via HDX|(?:SDMX|API)(?: v?\d+(?:\.\d+)?)?(?: API)?)(?=\s|$)`, 'g');
export const plainName = (name) => String(name || '').replace(TECH_NOTE, '').replace(TECH_WORD, '').trim() || String(name || '');
export const sourceName = (s) => (current === 'uk' && s.name_uk ? s.name_uk : plainName(s.name));

const SOURCE_WORDS = { uk: { one: 'джерело', few: 'джерела', many: 'джерел', other: 'джерела' }, en: { one: 'source', other: 'sources' } };

/** "1 джерело", "3 джерела", "5 джерел" / "1 source", "5 sources". */
export function sourcesCount(n) {
  const rule = new Intl.PluralRules(locale()).select(n);
  const words = SOURCE_WORDS[current] || SOURCE_WORDS.en;
  return `${new Intl.NumberFormat(locale()).format(n)} ${words[rule] || words.other}`;
}

export function setLang(next) {
  current = next === 'en' ? 'en' : 'uk';
  try { localStorage.setItem('openua.lang', current); } catch (_) { /* storage blocked */ }
  document.documentElement.lang = current;
}
