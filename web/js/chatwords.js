// What the copilot's full window, its list of chats and the side panel say, in both languages.
import { lang } from './i18n.js';

const WORDS = {
  uk: {
    chats: 'Розмови', today: 'Сьогодні', yesterday: 'Учора', week: 'Останні 7 днів', older: 'Раніше',
    fold: 'Сховати панель', unfold: 'Показати панель', more: 'Ще', none: 'Поки що немає розмов',
    copy: 'Копіювати', copied: 'Скопійовано', copy_failed: 'Не вдалося скопіювати', edit: 'Змінити й запитати ще раз', again: 'Запитати ще раз',
    temp: 'Тимчасова розмова', temp_note: 'Не зберігається. Зникне, щойно ви її закриєте.', hello: 'Що хочете дізнатися?',
    find: 'Пошук у розмовах', clear: 'Очистити', found: 'Знайдено: {n}', kept: 'Зберігаються лише в цьому браузері.', remove_all: 'Видалити всі',
    rename: 'Перейменувати', remove: 'Видалити', name: 'Назва розмови', save: 'Зберегти', cancel: 'Скасувати',
    latest: 'До останнього повідомлення', full: 'На весь екран', back: 'Назад до розмови', chat_menu: 'Дії з розмовою',
    no_saved: 'Поки що немає збережених розмов.', no_found: 'Нічого не знайдено.',
    missing: 'Цієї розмови немає в цьому браузері: її видалили, або її збережено в іншому браузері чи вкладці.',
    deleted_elsewhere: 'Цю розмову видалили в іншій вкладці.', changed_elsewhere: 'Цю розмову змінили в іншій вкладці.',
    blocked: 'Цей браузер не дозволяє сайту зберігати розмови: ця зникне, щойно ви закриєте сторінку.',
    full_store: 'У браузері забракло місця: ця розмова зникне, щойно ви закриєте сторінку.',
    made_room: 'У браузері забракло місця, тож найстаріші розмови видалено.',
    elsewhere: 'Відповідь пишеться в іншій вкладці…',
    other_way: 'Цю розмову почато з іншим способом відповіді. Нове запитання почне нову розмову.',
    other_key: 'Цю розмову почато з іншим ключем. Нове запитання почне нову розмову.',
    delete_one: 'Видалити цю розмову?', delete_one_text: 'Її буде видалено в цьому браузері, також в інших відкритих вкладках.',
    delete_all: 'Видалити всі розмови ({n})?', delete_all_text: 'Їх буде видалено в цьому браузері, також в інших відкритих вкладках. Цього не можна скасувати.',
    remove_key: 'Видалити ключ?', remove_key_text: 'Розмов із цим ключем: {n}.', remove_key_chats: 'Видалити ключ і розмови ({n})', keep_chats: 'Залишити розмови',
    not_removed: 'Браузер не дав видалити все: оновіть сторінку й спробуйте ще раз.',
    not_moved: 'Браузер не дав перенести всі розмови разом із ключем: деякі залишилися там, де були.',
  },
  en: {
    chats: 'Chats', today: 'Today', yesterday: 'Yesterday', week: 'Last 7 days', older: 'Older',
    fold: 'Hide the bar', unfold: 'Show the bar', more: 'More', none: 'No chats yet',
    copy: 'Copy', copied: 'Copied', copy_failed: 'Could not copy', edit: 'Edit and ask again', again: 'Ask again',
    temp: 'Temporary chat', temp_note: 'Not saved. It is gone once you close it.', hello: 'What do you want to know?',
    find: 'Search chats', clear: 'Clear', found: 'Found: {n}', kept: 'Kept only in this browser.', remove_all: 'Delete all',
    rename: 'Rename', remove: 'Delete', name: 'Chat name', save: 'Save', cancel: 'Cancel',
    latest: 'To the latest message', full: 'Open in full window', back: 'Back to the chat', chat_menu: 'Chat actions',
    no_saved: 'No saved chats yet.', no_found: 'No chats found.',
    missing: 'This chat is not in this browser: it was deleted, or it is kept in another browser or tab.',
    deleted_elsewhere: 'This chat was deleted in another tab.', changed_elsewhere: 'This chat was changed in another tab.',
    blocked: 'This browser does not let the site keep chats: this one is gone once you close the page.',
    full_store: 'The browser has no room left: this chat is gone once you close the page.',
    made_room: 'The browser ran out of room, so the oldest chats were deleted.',
    elsewhere: 'Being written in another tab…',
    other_way: 'This chat was held another way. A new question starts a new chat.',
    other_key: 'This chat was held with another key. A new question starts a new chat.',
    delete_one: 'Delete this chat?', delete_one_text: 'It is deleted in this browser, also in other open tabs.',
    delete_all: 'Delete all chats ({n})?', delete_all_text: 'They are deleted in this browser, also in other open tabs. This cannot be undone.',
    remove_key: 'Remove the key?', remove_key_text: 'Chats held with this key: {n}.', remove_key_chats: 'Remove the key and its chats ({n})', keep_chats: 'Keep the chats',
    not_removed: 'The browser did not let everything be deleted: reload the page and try again.',
    not_moved: 'The browser did not let every chat move with the key: some stay where they were.',
  },
};

/** One phrase, in the page's language. */
export const w = (name) => (WORDS[lang()] || WORDS.en)[name] ?? WORDS.en[name] ?? name;

export const WORD_LISTS = WORDS; // for the tests: both languages say the same things
