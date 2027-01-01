# REST API

Everything the portal shows is available as JSON from the same server. The OpenAPI description is at
`/api/openapi.json` and an interactive page at `/api/docs`. The examples below were run against
`openua demo` (data from <!--fact:demo_date-->2026-12-25<!--/fact-->); the base address is
`http://127.0.0.1:8790` unless you set `OPENUA_PORT`.

All text comes in both languages (`{"uk": …, "en": …}`); data values stay in the original Ukrainian,
with an English version next to them under `<field>__en` when one exists. Times are UTC in ISO 8601.

## Reading pages

The portal's topics and pages, with the numbers already computed.

```bash
curl -s http://127.0.0.1:8790/api/hubs                    # the topics, each with its headline number
curl -s http://127.0.0.1:8790/api/hubs/finance            # one topic: its pages as tiles
curl -s http://127.0.0.1:8790/api/views/exchange-rates    # one page: headline and every block
```

```json
{
  "id": "exchange-rates",
  "title": {"uk": "Курси валют", "en": "Exchange rates"},
  "headline": {
    "value": 44.9557,
    "field": {"key": "usd", "format": "money", "unit": "₴", "digits": 2},
    "caption": {"uk": "Долар, офіційний курс", "en": "US dollar, official rate"},
    "updated": "2026-12-24T22:37:09"
  },
  "blocks": [{"type": "stats", "rows": [ … ]}, {"type": "table", "rows": [
    {"src": "privat_cash", "cur": "USD", "buy": 44.65, "sell": 45.25}, … ]}]
}
```

(Shortened: `…` marks what was cut.)

## Sources and records

```bash
curl -s "http://127.0.0.1:8790/api/sources?q=prozorro"                       # search the catalog
curl -s http://127.0.0.1:8790/api/sources/nbu-exchange-rates                 # one source in full
curl -s "http://127.0.0.1:8790/api/sources/nbu-exchange-rates/records?limit=1&q=USD"
```

```json
{
  "source_id": "nbu-exchange-rates",
  "typed_table": "t_nbu_exchange_rates",
  "policy": {"shown": true, "off": null, "personal_fields_hidden": false, "licence_class": "open", "redistribution": "full"},
  "total": 45, "limit": 1, "offset": 0,
  "records": [{"key": "840", "first_seen": "2026-12-24T22:37:09", "last_seen": "2026-12-24T22:37:09",
               "data": {"cc": "USD", "exchangedate": "25.12.2026", "r030": 840, "rate": 44.9557, "txt": "Долар США"}}]
}
```

Every source answer carries its `policy`: whether it is shown, why not if it is off, whether personal
fields were blanked, and its licence class ([DATA_POLICY.md](DATA_POLICY.md)).

On the online copy, the check times inside a page or a source are a floor: `/api/checks` (`{source id: time}`) has
the last check of every source.

## SQL

Read-only DuckDB SQL over the lake. Each source has a typed table `t_<id with underscores>`; all sources
share `records` (one JSON row per record).

```bash
curl -s -X POST http://127.0.0.1:8790/api/query -H 'content-type: application/json' \
  -d "{\"sql\": \"SELECT cc, txt, rate, exchangedate FROM t_nbu_exchange_rates WHERE cc IN ('USD','EUR','PLN') ORDER BY cc\", \"limit\": 10}"
```

```json
{"columns": ["cc", "txt", "rate", "exchangedate"],
 "rows": [["EUR", "Євро", 48.0318, "25.12.2026"], ["PLN", "Злотий", 10.8484, "25.12.2026"], ["USD", "Долар США", 44.9557, "25.12.2026"]],
 "row_count": 3, "truncated": false}
```

Anything but a single read statement is refused:

```bash
curl -s -X POST http://127.0.0.1:8790/api/query -H 'content-type: application/json' -d '{"sql": "DROP TABLE records"}'
```

```json
{"detail": "only read queries are allowed (SELECT, WITH, DESCRIBE, SHOW, SUMMARIZE, EXPLAIN SELECT)"}
```

Queries stop after <!--fact:query_timeout_seconds-->30<!--/fact--> seconds, see only what the data policy
allows, and cannot read files or reach the network. Functions outside a fixed list, `EXPLAIN ANALYZE` and the
lake's internal tables are refused; so are very long
`range()`/`repeat`/`lpad`/`printf` values.

## Search

```bash
curl -s -G http://127.0.0.1:8790/api/search --data-urlencode "q=дизель" -d limit=2
```

```json
{"query": "дизель", "per_source": [{"source_id": "ukrstat-fuel-usage-stocks-monthly", "matches": 156},
                                   {"source_id": "prozorro-portal-active-tenders", "matches": 19}, …], …}
```

## Everything else

| endpoint | what |
|---|---|
| `GET /api/health` | `{"ok": true, "version": "1.1.4", …}`; 503 with `"ok": false` once the database has failed and the server is about to end. With `OPENUA_COPY_DIR` set also `copy`: the daily copies (`last_good`, `last_try`, `good`, `damaged`, `late`) |
| `GET /api/stats` | counts: sources, fetchable, needing a key, off by policy, lake size, scheduler. With `OPENUA_COPY_DIR` set also `copy_late`: `true` when there was no good daily copy for 30 hours. The online copy shows it too |
| `GET /api/categories` | categories with source counts |
| `GET /api/catalog.json` | the whole catalog |
| `GET /api/tables` | tables in the lake |
| `GET /api/sources/{id}/schema` | the typed table's columns |
| `GET /api/sources/{id}/preview` | the readable cards a source page shows |
| `GET /api/scheduler`, `GET /api/fetches` | what is due, recent pulls |
| `POST /api/sources/{id}/fetch` | pull one source now |
| `POST /api/reload` | reload the catalog, policy and pages without a restart |
| `POST /api/copilot/chat` | the copilot, as server-sent events (needs `ANTHROPIC_API_KEY`) |

## Who may call what

Reading pages, sources and records is open. SQL, search, fetching, reloading, the copilot and MCP cost
compute or money, so with `OPENUA_ALLOWED_USERS` set they need a signed-in identity
([SELF_HOSTING.md](SELF_HOSTING.md#who-may-use-the-expensive-endpoints)); without it, on your own machine,
everything is open. Every endpoint is rate-limited per client.
