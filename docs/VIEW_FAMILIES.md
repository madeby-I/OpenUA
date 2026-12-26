# Page families and cross-links

Two additions to the topic files in `views/` (see the module docstrings in `openua/views.py` and
`openua/view_family.py`).

## A page per region: `views/families/*.json`

One template page, filled in once per member, so 25 region pages are one file instead of 25 copies:

```json
{"hub": "regions", "parent": "regions-compared",
 "members": [{"id": "kharkiv", "name_uk": "Харківська область", "name_en": "Kharkiv region", "short": "Харківська", "lun": 120}],
 "template": {"id": "region-{{id}}", "title": {"uk": "{{name_uk}}", "en": "{{name_en}}"},
              "blocks": [{"type": "stats", "needs": "lun", "sql": "… WHERE cityId = '{{lun}}'", "…": "…"}]}}
```

- Every `{{key}}` in the template's strings is replaced by the member's value; a key the member does not
  have is an error when the files load.
- A block with `"needs": "key"` is left out for members whose value is empty (no rent table for a region
  without a city in the LUN data).
- Member values end up inside SQL: a placeholder in SQL must sit inside a quoted literal (`'{{lun}}'`), and values may hold only letters, digits, spaces and `. , -`: no quotes,
  backslashes or braces. They come from this repository, never from a request.
- The pages are normal views (`/api/views/region-kharkiv`, exported by `cloudflare/export.py`), but they
  are not tiles of their topic and not in the copilot's map: their `parent` page lists and links them, the
  topic payload names them under `behind`, and each page's payload carries `parent: {id, title}`.

`scripts/check_views.py` runs every expanded page's SQL like a hand-written page.

## `also`: pages of other topics people look for here

```json
{"id": "prices", "also": ["agro-grain-prices", "realestate-housing-prices"], "…": "…"}
```

Up to four page ids of *other* topics (a page of the topic itself or an unknown id fails on load). The topic
payload (`GET /api/hubs/<id>`) carries `also: [{id, title, summary, topic: {id, title}}]`; a page hidden by
the data policy is left out.
