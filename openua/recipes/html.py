"""HTML scraping with CSS selectors (for the few high-value sources without an API)."""

from __future__ import annotations

from typing import Any

from selectolax.lexbor import LexborHTMLParser, LexborNode

from ..catalog import Source
from ..config import Settings
from ..http import Http, decode_bytes
from ..robots import RobotsDenied
from .base import FetchResult, RecipeError
from .common import build_request, ensure_ok
from .tabular import _normalise_header


def _field_value(row: LexborNode, spec: Any) -> Any:
    if isinstance(spec, str):
        node = row.css_first(spec)
        return node.text(strip=True) if node else None
    css = spec.get("css")
    node = row.css_first(css) if css else row
    if node is None:
        return None
    attr = spec.get("attr")
    if attr:
        return node.attributes.get(attr)
    if spec.get("html"):
        return node.html
    return node.text(strip=True)


def scrape(html_text: str, selectors: dict[str, Any], cap: int = 50_000) -> list[dict[str, Any]]:
    rows_css = selectors.get("rows")
    if not rows_css:
        raise RecipeError("selectors.rows is required for html sources")
    tree = LexborHTMLParser(html_text)
    rows = tree.css(rows_css)
    skip = int(selectors.get("skip", 0))
    fields = selectors.get("fields") or {}
    records: list[dict[str, Any]] = []
    header: list[str] | None = None
    if not fields and rows:
        head_css = selectors.get("header")
        head_row = tree.css_first(head_css) if head_css else rows[0]
        if head_row is not None:
            header = _normalise_header([c.text(strip=True) for c in head_row.css("th,td")])
            if not head_css:
                skip = max(skip, 1)
    for row in rows[skip:]:
        if fields:
            record = {name: _field_value(row, spec) for name, spec in fields.items()}
        else:
            cells = [c.text(strip=True) for c in row.css("td,th")]
            if not cells:
                continue
            names = header or [f"col_{i + 1}" for i in range(len(cells))]
            record = {names[i] if i < len(names) else f"col_{i + 1}": cells[i] for i in range(len(cells))}
        if any(v not in (None, "") for v in record.values()):
            records.append(record)
        if len(records) >= cap:
            break
    return records


def element_text(html_text: str, css: str) -> str | None:
    """The text of the first element matching ``css`` (a caption that names the month, for ``period``)."""
    node = LexborHTMLParser(html_text).css_first(css)
    return node.text(separator=" ", strip=True) if node else None


async def fetch(source: Source, http: Http, settings: Settings) -> FetchResult:
    url, params, headers, body = build_request(source)
    try:
        await http.robots.ensure_allowed(http, url, settings.user_agent, source.id)
    except RobotsDenied as exc:
        raise RecipeError(str(exc)) from exc
    if source.recipe.method == "POST":
        response = await http.post(url, params=params, headers=headers, data=body)
    else:
        response = await http.get(url, params=params, headers=headers)
    ensure_ok(response, source.id)
    text = decode_bytes(response.content, source.recipe.encoding)
    cap = min(source.recipe.max_records, settings.max_records_per_fetch)
    meta = {"period_text": element_text(text, rule.css)} if (rule := source.recipe.period) and rule.from_ == "css" else {}
    return FetchResult(records=scrape(text, source.recipe.selectors, cap), raw_bytes=len(response.content), meta=meta)
