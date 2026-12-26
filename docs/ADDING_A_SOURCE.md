# Adding a source

A source is one JSON entry in a file in `catalog/`. No Python is needed for most of them.

## In ten lines

```json
{
  "id": "nbu-exchange-rates",
  "name": "NBU official exchange rates",
  "name_uk": "Офіційні курси НБУ",
  "category": "finance",
  "website": "https://bank.gov.ua/",
  "license": "CC BY 4.0",
  "business_value": "The official hryvnia rate for every currency.",
  "refresh_seconds": 3600,
  "recipe": {"kind": "http_json", "url": "https://bank.gov.ua/NBUStatService/v1/statdirectory/exchange?json", "key": ["r030"]}
}
```

Then:

```bash
.venv/bin/openua validate --file catalog/30-finance.json        # the entry is well formed
OPENUA_DATA_DIR=/tmp/openua-try OPENUA_API_URL=http://127.0.0.1:1 .venv/bin/openua fetch nbu-exchange-rates
OPENUA_DATA_DIR=/tmp/openua-try OPENUA_API_URL=http://127.0.0.1:1 \
  .venv/bin/openua query "SELECT cc, rate FROM t_nbu_exchange_rates LIMIT 5"
```

`OPENUA_API_URL` pointing at a closed port makes the CLI work on its own scratch lake even while your
server runs. When the entry works, open a pull request ([CONTRIBUTING.md](../CONTRIBUTING.md)).

**Before you add it, check three things.** The licence allows reuse (write what the publisher states in
`license`). The data is not about private people; if it mixes people and companies, add a rule to
`catalog/policy.json` (below). And if the recipe reads a web page or an unofficial endpoint, its
`robots.txt` must allow it (`scripts/check_robots.py` checks).

## Source

Each file in `catalog/` (except `policy.json`) is a JSON list of entries, or `{"sources": [...]}`.

| field | required | notes |
|---|---|---|
| `id` | yes | kebab-case, unique across all files: `nbu-exchange-rates` |
| `name`, `name_uk` | name yes | English name; Ukrainian name |
| `publisher` | no | organisation |
| `category` | yes | one of: `finance` `macro` `procurement` `business` `legal` `vehicles` `logistics` `security` `energy` `retail` `real-estate` `labor` `health` `cities` `media` `agriculture` `government` `trade` `education` `telecom` `mobility` `demographics` `recovery` `startups` `open-data` `environment` |
| `subcategory` | no | free text |
| `website`, `docs_url`, `license` | website yes | |
| `business_value` | yes | one line: why an entrepreneur cares |
| `refresh_seconds` | no (86400) | ≥ 60. How often the data is worth pulling: realtime feeds 120–900, daily data 21600–86400, monthly dumps 604800. An engine set to check more often only downloads what changed |
| `min_check_seconds` | no (0) | The shortest wait between two checks, retries included, however often the engine checks (`OPENUA_CHECK_SECONDS`). For a list read in full, page by page, on every check: the six big Prozorro.Sale lists and TED wait 3600. No longer than `refresh_seconds` (`openua validate` checks it): a number is called late after three missed checks |
| `upstream_refresh` | no | free text, e.g. `daily`, `monthly` |
| `tags` | no | list of strings |
| `auth` | no | `{"type": "none|free-key|paid-key|oauth|basic", "env": "UPPER_SNAKE", "header": "Authorization", "prefix": "Bearer ", "param": "apiKey", "signup_url": "..."}` — the key is read from the env var; never store a key |
| `status` | no (`live`) | `live` · `needs-key` · `geo-blocked` · `docs-only` · `disabled`. `geo-blocked` is informational — the scheduler still tries it (it may work from a Ukrainian/EU host); `docs-only` and `disabled` are never fetched |
| `sample_fields` | no | list of field names for humans |
| `notes` | no | anything a maintainer should know |
| `volatile` | no (`false`) | `true` when the row count swings by nature (live alerts, outage lists): the shrink guard lets such a pull shrink or come back empty |
| `recipe` | yes | see below |

## Recipe

`kind` is one of `http_json` `csv` `xlsx` `rss` `xml` `geojson` `ckan` `html` `mcp` `custom`.

Common fields: `url`, `method` (`GET`/`POST`), `params` (dict), `headers` (dict), `body` (POST JSON),
`records_path` (dotted path to the array; `a.b.*` explodes a dict-of-dicts into records with `_key`),
`key` (list of fields identifying a record; nested with dots; omit → hash of the record),
`max_records` (default 50000), `transform` (`{"keep": [...], "drop": [...], "rename": {...}, "cut": {...}, "lookup": {...}, "add": {...}, "flatten": true}`;
`lookup` adds fields named by a value, after `rename`: `{"cityId": {"115": {"city": "Одеса", "city_en": "Odesa"}}}` gives every
record with cityId 115 a `city` and a `city_en`, so the name is in the data and not only in a page; an unknown value adds nothing;
`cut` removes personal details from a text before it is stored: `{"title": ["VIN [A-Z0-9]{17}"]}` deletes every match from `title`),
`period` (`{"from": "resource_name" | "file_name" | "published" | "css", "css": "table caption", "field": "period"}`: when the
rows carry no date, read the period the file is for from the CKAN resource title, the file name, the resource's publication
day, or a page element, and add it to every record, e.g. "за січень-вересень 2026 року" → `2026-09`; point a view's `as_of` at it).
`each` repeats the recipe per variant, in order: `[{"add": {"region": "kharkiv"}, "params": {...}, "body": {...}}, …]` merges each
variant's `params`/`body` over the shared ones and adds its `add` fields to every record of that run (one source for 25 regions, not 25 sources).
`${ENV_NAME}` inside `url`/`params`/`headers`/`body` is substituted from the environment.

| kind | extra fields |
|---|---|
| `http_json` | `pagination`: `{"type": "page", "param": "page", "start": 1, "max_pages": 10}` (add `"in": "body"` for a page number in a POST body, `"size": 100` to stop at a short page) · `{"type": "offset", "param": "offset", "limit_param": "limit", "limit": 100, "max_pages": 10}` · `{"type": "next_url", "path": "next_page.uri", "max_pages": 10}`. A pull that stops at `max_pages` on a full page logs "stopped at N pages" and has `cut` in its result: the publisher has more, so a count over it is not a total. `expand`: `{"url": "https://.../{id}", "records_path": "data", "max": 50, "concurrency": 4, "merge": true}` fetches a detail URL per record |
| `csv` | `encoding` (auto: utf-8-sig then cp1251), `delimiter` (auto-sniffed), `header_row` (0). Zip archives are opened automatically |
| `xlsx` | `sheet` (name or index), `header_row` |
| `rss` | none — records: id, title, link, published, published_at, summary, author, tags |
| `xml` | `records_path` over the xmltodict structure (`@attr`, `#text`) |
| `geojson` | `records_path` to the feature list (default `features`); records get `_lon`, `_lat`, `_geometry_type` |
| `ckan` | `ckan`: `{"base_url": "https://data.gov.ua", "package_id": "<dataset id or name>", "resource": {"index": 0} or {"format": "CSV"} or {"name_contains": "2026"} or {"id": "..."}}` — resolves the resource URL then parses by format |
| `html` | `selectors`: `{"rows": "table tr", "skip": 1, "fields": {"name": "td:nth-child(1)", "link": {"css": "a", "attr": "href"}}}`; without `fields` the first row is the header |
| `mcp` | `mcp`: `{"command": "npx", "args": [...], "env": {"X": "${X}"}, "calls": [{"tool": "set_store", "arguments": {...}, "record": false}, {"tool": "get_product", "arguments": {...}, "records_path": "", "label": "milk"}]}` — calls run in order in one session; `"record": false` runs a setup call without storing it; each stored record gets `_call` = label. See `catalog/60-silpo.json` |
| `custom` | `custom`: `"openua.connectors.mymodule:fetch"` — `async def fetch(source, http, settings) -> list[dict] | FetchResult`; `url`/`params` are available to the connector. Example: `openua/connectors/silpo.py` (full-assortment price walk) |

## More examples

```json
{"id": "nbu-exchange-rates", "name": "NBU official exchange rates", "category": "finance", "website": "https://bank.gov.ua/",
 "business_value": "The official UAH rate for every currency.", "refresh_seconds": 3600,
 "recipe": {"kind": "http_json", "url": "https://bank.gov.ua/NBUStatService/v1/statdirectory/exchange", "params": {"json": ""}, "key": ["r030"]}}
```

```json
{"id": "prozorro-tenders-latest", "name": "Prozorro — latest modified tenders", "category": "procurement", "website": "https://prozorro.gov.ua/",
 "business_value": "Every public tender as it changes.", "refresh_seconds": 1800,
 "recipe": {"kind": "http_json", "url": "https://public.api.openprocurement.org/api/2.5/tenders", "params": {"descending": "1", "limit": "100"},
            "records_path": "data", "key": ["id"], "expand": {"url": "https://public.api.openprocurement.org/api/2.5/tenders/{id}", "records_path": "data", "max": 60}}}
```

```json
{"id": "alerts-in-ua-active", "name": "alerts.in.ua — active air-raid alerts", "category": "security", "website": "https://alerts.in.ua/",
 "business_value": "Which oblasts are under alert right now.", "refresh_seconds": 120, "status": "needs-key",
 "auth": {"type": "free-key", "env": "ALERTS_IN_UA_TOKEN", "header": "Authorization", "prefix": "Bearer ", "signup_url": "https://devs.alerts.in.ua/"},
 "recipe": {"kind": "http_json", "url": "https://api.alerts.in.ua/v1/alerts/active.json", "records_path": "alerts", "key": ["id"]}}
```

## Shrink guard

Before a pull replaces a source's table it is compared with the previous good pull. It is **held**
(the old table stays, pages keep their last good numbers) when it comes back empty after having
data, has fewer than half the previous rows (when the previous pull had at least 10), or loses a
column that a query in `views/*.json` uses. A held pull is logged with status `held`, listed under
`held` in `GET /api/stats`, and keeps `last_success_at` at the last good pull. A held source
is checked again within six hours, and a smaller table is believed once three checks in a row agree on its
size (within 20 %). An empty pull or a lost column is never believed. To store a change at once: `openua fetch --accept <id>` or `POST /api/sources/<id>/fetch?accept=true`.

## Data policy (`catalog/policy.json`)

What may be shown, in one file, applied when data is read (format documented in `openua/policy.py`):

```json
{"sources": {
  "police-persons-wanted": {"off": "personal", "reason": {"uk": "…", "en": "A list of wanted people…"}},
  "prozorro-tenders-latest": {"hide": ["procuringEntity.contactPoint", {"path": "awards[].suppliers[].identifier.id", "if": "\\d{9,10}"}]},
  "dsa-bankruptcy-cases": {"people": {"when": {"firm_edrpou": "(\\d{9,10})?"}, "hide": ["firm_name", "firm_edrpou"]}}
}}
```

`off` is `personal`, `robots` or `wartime`; `hide` blanks fields (optionally only when the value matches);
`people` blanks a private person's row in a source that also lists companies (`when` / `when_not` regexes,
then `keep` or `hide`). Licence classes come from `licence_rules`, `hosts` or a per-source `licence`.
A new source with personal data needs an entry here; `tests/test_policy_catalog.py` checks the file.

## Showing it on a page

A source appears in "All data" and in search as soon as it has data. To put it on a topic page, add a block
to a file in `views/` with its SQL and labels in both languages, then check it against a running server
with `scripts/check_views.py views/<file>.json`. Pages show words, not field names: see
[DESIGN.md](DESIGN.md).
