// Word search for the Worker copilot's list_sources and list_views: the same algorithm as
// openua/search.py (read its docstring), reading the same openua/search_words.json, checked by the
// same 30 questions (tests/fixtures/copilot_questions.json). Change both together.

import WORDS from '../../openua/search_words.json' with { type: 'json' };

const MIN_STEM = 3;
const PREFIX_FACTOR = 0.8;
const SYNONYM_FACTOR = 0.9;
const COVERAGE_BONUS = 2.0;

export const SOURCE_FIELDS = [['id', 3.0], ['name', 3.0], ['name_uk', 3.0], ['tags', 2.5], ['category', 1.5], ['about', 1.0]];
export const PAGE_FIELDS = [['id', 3.0], ['title', 3.0], ['summary', 2.0], ['topic', 1.5]];

const TOKEN = /[\p{L}\p{N}]+/gu;
const APOSTROPHES = /[’'ʼ`´]/g;
const CYRILLIC = /[а-яіїєґё]/;
const SUFFIXES = Object.fromEntries(Object.entries(WORDS.suffixes).map(([script, list]) => [script, [...list].sort((a, b) => b.length - a.length)]));

export function normalize(text) {
  return String(text ?? '').toLowerCase().replace(APOSTROPHES, '').replaceAll('ё', 'е').replaceAll('ґ', 'г');
}

export function tokens(text) {
  return normalize(text).match(TOKEN) || [];
}

/** A light stem: one common ending off, never below MIN_STEM letters (short words stay whole). */
export function stem(word) {
  if (word.length <= MIN_STEM) return word;
  if (CYRILLIC.test(word)) {
    for (const suffix of SUFFIXES.cyrillic) {
      if (word.endsWith(suffix) && word.length - suffix.length >= MIN_STEM) return word.slice(0, -suffix.length);
    }
    return word;
  }
  if (word.endsWith('ies') && word.length > 4) return `${word.slice(0, -3)}y`;
  if (word.endsWith('ss')) return word;
  for (const suffix of SUFFIXES.latin) {
    if (suffix !== 'ies' && word.endsWith(suffix) && word.length - suffix.length >= MIN_STEM) return word.slice(0, -suffix.length);
  }
  return word;
}

const STOPWORDS = new Set(WORDS.stopwords.map(normalize));
const GROUPS = new Map();
for (const group of WORDS.synonyms) {
  const stems = new Set(group.flatMap((w) => tokens(w).map(stem)));
  for (const s of stems) GROUPS.set(s, new Set([...(GROUPS.get(s) || []), ...stems]));
}

/** The question's meaningful words, each with its synonyms; stop words and repeats dropped. */
export function concepts(query) {
  const out = [];
  const seen = new Set();
  for (const token of tokens(query)) {
    if (STOPWORDS.has(token) || (token.length < 2 && !/^\d$/.test(token))) continue;
    const s = stem(token);
    if (seen.has(s)) continue;
    seen.add(s);
    out.push({ asked: s, alternatives: new Set([...(GROUPS.get(s) || []), s]) });
  }
  return out;
}

function match(alt, token) {
  if (token === alt || stem(token) === alt) return 1;
  if (alt.length >= MIN_STEM && token.startsWith(alt)) return PREFIX_FACTOR;
  return 0;
}

function fieldText(value) {
  if (value && typeof value === 'object') return (Array.isArray(value) ? value : Object.values(value)).filter(Boolean).join(' ');
  return String(value ?? '');
}

/** {item, fields: [[weight, tokens]], hay} for each item. */
export function index(items, fields) {
  return items.map((item) => {
    const parts = fields.map(([name, weight]) => [weight, tokens(fieldText(item[name]))]);
    return { item, fields: parts, hay: parts.map(([, t]) => t.join(' ')).join(' ') };
  });
}

/** Normalised text a raw record can be skipped on before it is parsed (see listSources). */
export function couldMatch(normalizedText, wanted) {
  return wanted.some((c) => [...c.alternatives].some((alt) => normalizedText.includes(alt)));
}

export function score(doc, wanted) {
  let total = 0;
  let matched = 0;
  for (const concept of wanted) {
    let best = 0;
    for (const alt of concept.alternatives) {
      if (!doc.hay.includes(alt)) continue;
      const factor = alt === concept.asked ? 1 : SYNONYM_FACTOR;
      for (const [weight, fieldTokens] of doc.fields) {
        for (const token of fieldTokens) {
          const m = match(alt, token);
          if (m) best = Math.max(best, weight * m * factor);
        }
      }
    }
    if (best) {
      total += best + COVERAGE_BONUS;
      matched += 1;
    }
  }
  return [total, matched];
}

/** Items matching the query, best first; every item (as given) when the query has no words. */
export function rank(docs, query, hasData = null) {
  const wanted = concepts(query);
  if (!wanted.length) return docs.map((d) => d.item);
  const scored = [];
  docs.forEach((doc, position) => {
    const [total, matched] = score(doc, wanted);
    if (total) scored.push([-total, -matched, hasData && hasData(doc.item) ? -1 : 0, position, doc.item]);
  });
  scored.sort((a, b) => a[0] - b[0] || a[1] - b[1] || a[2] - b[2] || a[3] - b[3]);
  return scored.map((row) => row[4]);
}

/** The searchable fields of one c:sources line (online.brief: _tags, _about; _match in older pushes). */
export function sourceDoc(brief) {
  return { id: brief.id, name: brief.name, name_uk: brief.name_uk, category: brief.category, tags: brief._tags, about: brief._about ?? brief._match };
}

/** Pages to search, from the compact map's topics ({id, title, pages: [{id, title, summary}]}). */
export function pageDocs(topics) {
  return topics.flatMap((topic) => (topic.pages || []).map((page) => ({ id: page.id, title: page.title, summary: page.summary, topic: topic.title })));
}
