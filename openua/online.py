"""What the online copy shows, rendered once for both ways of publishing it.

The Cloudflare copy cannot run the lake, so it is fed rendered answers. One ``Row`` is one page or one
source, exactly as the portal and the Worker's copilot read it:

  stats            /api/stats (+ the copilot's lake_stats text)
  hubs, hub:<id>   /api/hubs, /api/hubs/<id>
  view:<id>        /api/views/<id> (+ the copilot's read_view text)
  source:<id>      /api/sources/<id>, its preview, the copilot's describe_source text and latest records
  sources          /api/sources?fields=brief (the portal's slim list)
  checks           /api/checks (when each source was last checked; sent on every push)
  c:views_index, c:sources, c:digest, c:meta   the copilot's indexes

``cloudflare/export.py`` writes the rows as static files (deployed with wrangler); ``openua.push`` sends
the changed ones to the Worker, which keeps them in D1. Both read the engine through a ``Reader``: over
HTTP from a running API, or in-process from inside it.
"""

from __future__ import annotations

import json
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from typing import Any, Protocol

from fastapi.encoders import jsonable_encoder

from .asof import short_publisher
from .copilot import _clip, _kyiv  # the same Kyiv-time + clip rules as the local copilot
from .copilot_map import category_counts, compact_map, topic
from .search import search_about, search_tags, tokens
from .translate import Translator, originals

RECORDS_PER_SOURCE = 50
RECORDS_FILE_BYTES = 200_000  # small enough for the Worker to parse inside its CPU budget
HTTP_RETRIES = 5
# Fields that change on every fetch even when the data does not ("last checked" noise).
VOLATILE = frozenset({
    "last_fetch_at", "last_success_at", "next_due_at", "last_seen", "recent_fetches", "consecutive_failures",
    "last_status", "last_count", "check_seconds",
})


@dataclass(frozen=True)
class Row:
    """One page or source of the online copy. Text fields are what the Worker serves as is."""

    key: str
    body: str
    preview: str | None = None
    copilot: str | None = None
    records: str | None = None
    # The same content without "last checked" noise; empty = every change matters.
    stable: str = ""

    def texts(self) -> dict[str, str]:
        fields = {"body": self.body, "preview": self.preview, "copilot": self.copilot, "records": self.records}
        return {name: text for name, text in fields.items() if text is not None}

    @property
    def size(self) -> int:
        return sum(len(text.encode()) for text in self.texts().values())


class Reader(Protocol):
    def stats(self) -> dict[str, Any]: ...
    def hubs(self) -> list[dict[str, Any]]: ...
    def hub(self, hub_id: str) -> dict[str, Any]: ...
    def view(self, view_id: str) -> dict[str, Any]: ...
    def sources(self) -> list[dict[str, Any]]: ...
    def sources_brief(self) -> dict[str, Any]: ...
    def checks(self) -> dict[str, str]: ...
    def source(self, source_id: str) -> dict[str, Any]: ...
    def preview(self, source_id: str) -> dict[str, Any]: ...
    def records(self, source_id: str, limit: int) -> dict[str, Any]: ...


class HttpReader:
    """Reads a running OpenUA API (GET only), backing off when its rate limiter says 429."""

    def __init__(self, api: str, timeout: float = 120.0) -> None:
        self.api = api.rstrip("/")
        self.timeout = timeout

    def get(self, path: str) -> Any:
        for attempt in range(HTTP_RETRIES):
            try:
                with urllib.request.urlopen(self.api + path, timeout=self.timeout) as response:
                    return json.load(response)
            except urllib.error.HTTPError as exc:
                if exc.code == 429 and attempt < HTTP_RETRIES - 1:
                    time.sleep(2 ** attempt)
                    continue
                raise RuntimeError(f"{path}: HTTP {exc.code}") from exc
        raise RuntimeError(f"{path}: gave up after {HTTP_RETRIES} tries")

    def stats(self) -> dict[str, Any]:
        return self.get("/api/stats")

    def hubs(self) -> list[dict[str, Any]]:
        return self.get("/api/hubs")

    def hub(self, hub_id: str) -> dict[str, Any]:
        return self.get(f"/api/hubs/{_quote(hub_id)}")

    def view(self, view_id: str) -> dict[str, Any]:
        return self.get(f"/api/views/{_quote(view_id)}")

    def sources(self) -> list[dict[str, Any]]:
        return self.get("/api/sources")

    def sources_brief(self) -> dict[str, Any]:
        return self.get("/api/sources?fields=brief")

    def checks(self) -> dict[str, str]:
        return self.get("/api/checks")

    def source(self, source_id: str) -> dict[str, Any]:
        return self.get(f"/api/sources/{_quote(source_id)}")

    def preview(self, source_id: str) -> dict[str, Any]:
        return self.get(f"/api/sources/{_quote(source_id)}/preview")

    def records(self, source_id: str, limit: int) -> dict[str, Any]:
        return self.get(f"/api/sources/{_quote(source_id)}/records?limit={limit}")


class LocalReader:
    """Reads the engine in-process (the push loop inside the API): same answers, no HTTP, no rate limit.
    Values pass through FastAPI's encoder so they match what the HTTP API would have sent, English
    ``__en`` keys included (``translator``, as on the API's pages and previews)."""

    def __init__(self, service: Any, views: Any, translator: Translator | None = None) -> None:
        self.service = service
        self.views = views
        self.translator = translator or Translator(None)

    def stats(self) -> dict[str, Any]:
        return jsonable_encoder({**self.service.stats(), "repo_url": self.service.settings.repo_url})

    def hubs(self) -> list[dict[str, Any]]:
        return jsonable_encoder(self.translator.hubs(self.views.list_hubs()))

    def hub(self, hub_id: str) -> dict[str, Any]:
        return jsonable_encoder(self.translator.hub(self.views.hub(hub_id)))

    def view(self, view_id: str) -> dict[str, Any]:
        return jsonable_encoder(self.translator.view(self.views.view(view_id)))

    def sources(self) -> list[dict[str, Any]]:
        return jsonable_encoder(self.service.list_sources())

    def sources_brief(self) -> dict[str, Any]:
        return jsonable_encoder(self.service.list_sources_slim())

    def checks(self) -> dict[str, str]:
        return self.service.checks()

    def source(self, source_id: str) -> dict[str, Any]:
        return jsonable_encoder(self.service.describe_source(source_id))

    def preview(self, source_id: str) -> dict[str, Any]:
        return jsonable_encoder(self.translator.preview(self.service.preview(source_id)))  # the data policy applies there

    def records(self, source_id: str, limit: int) -> dict[str, Any]:
        return jsonable_encoder(self.service.get_records(source_id, limit))


def _quote(value: str) -> str:
    return urllib.parse.quote(value, safe="")


def dump(data: Any) -> str:
    return json.dumps(data, ensure_ascii=False, separators=(",", ":"), default=str)


def without_noise(data: Any) -> Any:
    """A copy without the fields that change on every fetch, for telling real changes from re-checks."""
    if isinstance(data, dict):
        return {k: without_noise(v) for k, v in data.items() if k not in VOLATILE}
    if isinstance(data, list):
        return [without_noise(v) for v in data]
    return data


CHECK_TIMES = frozenset({"checked", "updated", "behind"})  # of a page, a headline, a block or a source chip


def without_check_times(page: Any) -> Any:
    """A topic or page without the moments its sources were checked: the portal takes those from the ``checks``
    row, so a page goes out only when its figures change. Data rows are left alone: their columns are data."""
    if isinstance(page, list):
        return [without_check_times(item) for item in page]
    if not isinstance(page, dict):
        return page
    kept = {k: v if k == "rows" else without_check_times(v) for k, v in page.items() if k not in CHECK_TIMES}
    if (kept.get("as_of") or {}).get("precision") == "live":
        kept["as_of"] = "live"
    return kept


# ---------------------------------------------------------------------- copilot indexes
def new_words(text: str, seen: set[str]) -> str:
    """The words of ``text`` not in ``seen`` yet, which then are. The search scores a word by its best match over the
    fields, so a word already in a field that weighs as much or more (search.SOURCE_FIELDS) adds nothing there."""
    kept = []
    for word in tokens(text):
        if word not in seen:
            seen.add(word)
            kept.append(word)
    return " ".join(kept)


def brief(s: dict[str, Any]) -> dict[str, Any]:
    """One source for the Worker's list_sources tool (one NDJSON line; the search reads _tags, _about).

    All lines go to the Worker in one row, and one row must fit in one push (openua.push.MAX_REQUEST_BYTES): the
    searched texts carry each word once, which ranks every query the same as the full texts."""
    state, policy = s.get("state") or {}, s.get("policy") or {}
    off = {} if policy.get("shown", True) else {"off": (policy.get("reason") or {}).get("en") or policy.get("off")}
    seen = set(tokens(" ".join(str(s.get(k) or "") for k in ("id", "name", "name_uk"))))
    tags = new_words(search_tags(s), seen)  # tags weigh less than the names
    seen.update(tokens(str(s.get("category") or "")))  # and the category more than the rest
    return {
        "id": s["id"], "name": s["name"], "name_uk": s.get("name_uk"), "category": s["category"],
        "status": s.get("status"), "records": state.get("total_records"),
        "last_fetch_at": _kyiv(state.get("last_fetch_at")), **off,
        # Searched but not shown (search.source_doc): tags, publisher and what the data is for.
        "_tags": tags, "_about": new_words(search_about(s), seen),
    }


def chip_names(source: dict[str, Any]) -> list[str]:
    """[name, name_uk, publisher, publisher_uk]: what the online chat calls a source."""
    name, publisher = source["name"], short_publisher(source.get("publisher") or "")
    return [name, source.get("name_uk") or name, publisher, short_publisher(source.get("publisher_uk") or "") or publisher]


def index_rows(sources: list[dict[str, Any]], slim: dict[str, Any], topics: list[dict[str, Any]],
               view_meta: dict[str, Any]) -> list[Row]:
    briefs = [brief(s) for s in sources]
    lines = "\n".join(json.dumps(b, ensure_ascii=False, default=str) for b in briefs)
    slim_stable = {**slim, "rows": [row[:-1] for row in slim.get("rows", [])]}  # last column = last check
    return [
        Row("sources", dump(slim), stable=dump(slim_stable)),
        Row("c:sources", lines, stable=dump(without_noise(briefs))),
        # The compact map in the copilot's cached prompt (copilot_map.py), and the pages list_views searches.
        Row("c:digest", compact_map(topics, category_counts(sources))),
        Row("c:views_index", dump(topics)),
        Row("c:meta", dump({
            "names": {s["id"]: chip_names(s) for s in sources},
            "views": view_meta,
        })),
    ]


# ---------------------------------------------------------------------- pages and sources
def stats_row(reader: Reader, extra: dict[str, Any] | None = None) -> Row:
    stats = {k: v for k, v in reader.stats().items() if k != "copilot"}  # the Worker reports its own copilot
    stats.update(extra or {})
    return Row("stats", dump(stats), copilot=_clip(stats))


@dataclass(frozen=True)
class Site:
    rows: list[Row]               # stats, hubs, topics, pages and the copilot indexes
    sources: list[dict[str, Any]]  # the full source list (also served as a static file)


def render_site(reader: Reader, stats_extra: dict[str, Any] | None = None) -> Site:
    """Every row except the per-source ones: what one push always looks at."""
    rows = [stats_row(reader, stats_extra)]
    hubs = reader.hubs()
    rows.append(Row("hubs", dump(hubs), stable=dump(without_check_times(hubs))))
    topics: list[dict[str, Any]] = []
    view_meta: dict[str, Any] = {}
    for hub in hubs:
        detail = reader.hub(hub["id"])
        rows.append(Row(f"hub:{hub['id']}", dump(detail), stable=dump(without_check_times(detail))))
        tiles = detail.get("tiles", [])
        topics.append(topic(hub["id"], hub["title"], tiles))
        behind = detail.get("behind", [])
        for tile in tiles:
            # a page, then the family pages behind it (a page per region): not tiles, but the copy needs them
            for page_id in [tile["id"], *(p["id"] for p in behind if p.get("parent") == tile["id"])]:
                view = reader.view(page_id)
                # the copilot reads the Ukrainian originals (it answers in English itself)
                rows.append(Row(f"view:{page_id}", dump(view), stable=dump(without_check_times(view)),
                                copilot=_clip(originals({k: v for k, v in view.items() if k != "ask"}))))
                view_meta[page_id] = {"title": view.get("title"), "sources": [s["id"] for s in view.get("sources", [])]}
    sources = reader.sources()
    rows.append(Row("checks", dump(reader.checks())))  # no `stable`: every re-check goes out
    rows.extend(index_rows(sources, reader.sources_brief(), topics, view_meta))
    return Site(rows=rows, sources=sources)


def clip_records(records: dict[str, Any]) -> dict[str, Any]:
    rows = _kyiv(records.get("records") or [])
    while rows and len(dump(rows)) > RECORDS_FILE_BYTES:
        rows = rows[: max(1, len(rows) * 3 // 4)] if len(rows) > 1 else []
    return {**records, "records": rows}


WITHHELD = {
    "uk": "Записи цього джерела тут не публікуються: дивіться їх на сайті джерела.",
    "en": "This source's records are not republished here: see them on the source's own site.",
}


def public_copy(detail: dict[str, Any], records: dict[str, Any]) -> tuple[dict[str, Any], dict[str, Any]]:
    """What the online copy may carry (catalog/policy.json): no rows of an off source, and for sources with
    unofficial or proprietary terms only the small preview with attribution and a link, never bulk records."""
    policy = detail.get("policy") or {}
    if policy.get("shown", True) and policy.get("redistribution") != "figures-only":
        return detail, records
    note = policy.get("reason") if not policy.get("shown", True) else WITHHELD
    return {**detail, "sample": []}, {**records, "records": [], "withheld": note}


def source_row(reader: Reader, source_id: str) -> Row:
    detail = reader.source(source_id)
    preview = reader.preview(source_id)
    detail, records = public_copy(detail, clip_records(reader.records(source_id, RECORDS_PER_SOURCE)))
    return Row(
        f"source:{source_id}",
        body=dump(detail),
        preview=dump(preview),
        copilot=_clip({k: v for k, v in detail.items() if k != "recipe"}),
        records=dump(records),
        stable=dump(without_noise({"detail": detail, "preview": preview, "records": records})),
    )
