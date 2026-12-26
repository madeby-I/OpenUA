# Views: the date a number is for (`as_of`)

`views/*.json` holds the topics and their pages (`openua/views.py` validates them). This note covers the
part visitors asked about most: **what period a number is for**, which is not the same as when we last
checked its source. "Annual inflation 8.1 %, checked 18 min ago" was the August figure; November was 12.0 %.

## The contract

A headline and every block may name, in `as_of`, a column of **its own SQL** that holds the data's date:

| Column holds | Example | Precision |
| --- | --- | --- |
| a timestamp | `2026-12-24 19:38` | `time` |
| a date (also `20261224`, `24.12.2026`) | `2026-12-24` | `day` |
| a month (also `серпень 2026`) | `2026-11` | `month` |
| a quarter | `2026-Q3` | `quarter` |
| a year | `2026` | `year` |

or the literal `"live"` for things that are true at the moment of checking (shop prices, open tenders):
the date is then the last successful check of the source.

```json
"headline": {
  "sql": "SELECT value AS yoy, strftime(strptime(dt, '%Y%m%d') - INTERVAL 1 DAY, '%Y-%m') AS period FROM …",
  "value": {"key": "yoy", "format": "percent"},
  "caption": {"uk": "Інфляція за рік", "en": "Annual inflation"},
  "as_of": "period",
  "caption_stale": {"uk": "Інфляція за рік, останні дані", "en": "Annual inflation, latest data"}
}
```

- `"since": true` beside `as_of` means the date is when the value took effect (a key rate holds until the
  bank changes it). The line then reads `since 30 Oct 2026`, and it turns old only when the checks stop.
- `"stale_by"` beside `as_of` decides the old-number dot instead of that date, so the dot stays where it was when
  an item's dating changes: a column (its newest value; a value still ahead never turns old), `"check"` (old when
  even the newest check of its sources is late) or `"never"`. The line still names the `as_of` date.
- A block without `as_of` inherits nothing: the page then shows when the source was **checked**.
- When the column repeats (a table), the newest value wins.
- The `as_of` column is read, never shown: it is dropped from the rows unless the block also lists it
  as a field.
- `openua validate` lists every headline and block without `as_of` (a warning); `--strict` fails.

## What the API returns

Next to the headline and each block: `as_of: {"value": "2026-11", "precision": "month"}` (or `null`),
`stale: true|false`, `source: {id, name, name_uk}` (the publisher's short name) and `checked` (the
source's last successful check). The portal turns that into one quiet line under the number:
`November 2026  National Bank of Ukraine`, `checked today, 19:38  Silpo` for live data, and
`official rate for 25 Dec 2026` for a date that starts tomorrow. A block does not repeat the line when it
says the same as the page's headline.

## When data counts as old

A period is **stale** when its last day is further back than the usual publication lag for its
precision **plus** one check interval of the source (`refresh_seconds`):

| Precision | Usual lag |
| --- | --- |
| time, day | 4 days (11 for a source published weekly) |
| month | 62 days |
| quarter | 153 days |
| year | 548 days |

Live data is stale when its source missed three checks in a row (plus an hour). A stale line turns
amber: `latest published: August 2026`.

## Words that promise freshness

On a stale number, "now" is wrong. The headline uses `caption_stale` when the view gives one. Otherwise
(and for block titles) these whole words are dropped: English *now, right now, today, current,
currently*; Ukrainian *зараз, сьогодні, нині, наразі, поточн…*. "Prices now" becomes "Prices".
A label that is nothing but such a word is kept as it is. The rule lives in `openua/asof.py`.
