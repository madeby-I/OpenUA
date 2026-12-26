// The portal's list of every source (All data, search): a slim table, expanded once into objects.
import { get } from './api.js';
import { latest, setChecks } from './fresh.js';
import { pick, t } from './i18n.js';

/** {fields, publishers, reasons, rows} from /api/sources?fields=brief -> [{id, name, …, off, state}]. */
export function expandSources(doc) {
  if (Array.isArray(doc)) return doc; // a full list (older copies) is already objects
  const at = Object.fromEntries(doc.fields.map((name, i) => [name, i]));
  return doc.rows.map((row) => {
    const [publisher, publisherUk] = doc.publishers[row[at.publisher]] || ['', ''];
    return {
      id: row[at.id], name: row[at.name], name_uk: row[at.name_uk], publisher, publisher_uk: publisherUk,
      category: row[at.category], tags: row[at.tags] || [], off: (doc.reasons || [])[row[at.off]] || null,
      state: { total_records: row[at.records], last_success_at: row[at.updated] },
    };
  });
}

/** Why the data policy switched a source off ({uk, en}), from its page (policy) or the list (off); else null. */
export const offReason = (s) => (s?.policy?.shown === false ? s.policy.reason : null) || s?.off || null;

/** "Switched off. <its reason>" in the reader's language, or null for a source that is on. */
export function offNote(s) {
  const reason = offReason(s);
  return reason ? `${t('off')}. ${pick(reason)}` : null;
}

/** "Checked" of a source with no good pull yet: "not yet", or a dash for one that is never pulled. */
export const neverChecked = (s) => (offReason(s) ? '—' : t('never'));

/** {source id: last check}. The online copy sends an unchanged source again only every few hours, this list always. */
export const loadChecks = () => get('/api/checks').then((map) => { setChecks(map); return map; }).catch(() => ({}));

const withCheck = (source, checks) => (checks[source.id]
  ? { ...source, state: { ...source.state, last_success_at: latest([source.state?.last_success_at, checks[source.id]]) } }
  : source);

/** One source as its own page needs it, with its latest check. */
export async function loadSource(id) {
  const [source, checks] = await Promise.all([get(`/api/sources/${encodeURIComponent(id)}`), loadChecks()]);
  return withCheck(source, checks);
}

export async function loadSources() {
  try {
    const [list, checks] = await Promise.all([get('/api/sources?fields=brief'), loadChecks()]);
    return expandSources(list).map((source) => withCheck(source, checks));
  } catch (error) {
    if (error.status === 404 || error.status === 422) return get('/api/sources'); // a copy without the slim list
    throw error;
  }
}
