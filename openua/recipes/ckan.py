"""CKAN portals (data.gov.ua and city portals): resolve a dataset's resource, then parse it."""

from __future__ import annotations

from typing import Any
from urllib.parse import urlsplit

from ..catalog import Source, substitute_env
from ..config import Settings
from ..datasets import change_time
from ..http import Http
from .base import FetchResult, RecipeError
from .common import ensure_ok, extract_records, parse_json
from .form_reports import LAYOUT, newest_report
from .tabular import ZIP_MAGIC, looks_like_xlsx, parse_csv, parse_xlsx, unzip_first

DEFAULT_BASE = "https://data.gov.ua"


def pick_resource(resources: list[dict[str, Any]], selector: dict[str, Any]) -> dict[str, Any]:
    if not resources:
        raise RecipeError("dataset has no resources")
    if "id" in selector:
        for res in resources:
            if res.get("id") == selector["id"]:
                return res
        raise RecipeError(f"resource id {selector['id']} not found")
    if "name_contains" in selector:
        needle = str(selector["name_contains"]).lower()
        matches = [r for r in resources if needle in str(r.get("name", "")).lower() or needle in str(r.get("url", "")).lower()]
        if not matches:
            raise RecipeError(f"no resource name contains {selector['name_contains']!r}")
        # index -1 = newest file of one series when a dataset interleaves several (FDMU Perelik_SG/Mayno).
        return matches[int(selector.get("index", 0)) % len(matches)]
    if "format" in selector:
        wanted = str(selector["format"]).lower()
        matches = [r for r in resources if str(r.get("format", "")).lower() == wanted or str(r.get("url", "")).lower().endswith("." + wanted)]
        if not matches:
            raise RecipeError(f"no resource with format {wanted}")
        return matches[int(selector.get("index", 0)) % len(matches)]
    index = int(selector.get("index", 0))
    if index >= len(resources):
        raise RecipeError(f"resource index {index} out of range ({len(resources)} resources)")
    return resources[index]


def _guess_format(resource: dict[str, Any], content_type: str) -> str:
    fmt = str(resource.get("format", "")).lower().strip()
    url = str(resource.get("url", "")).lower()
    if fmt in {"csv", "tsv", "xlsx", "xls", "json", "zip", "geojson"}:
        return "geojson" if fmt == "geojson" else fmt
    for ext in ("csv", "tsv", "xlsx", "json", "zip", "geojson"):
        if url.endswith("." + ext):
            return ext
    if "json" in content_type:
        return "json"
    if "csv" in content_type or "text/plain" in content_type:
        return "csv"
    if "spreadsheet" in content_type:
        return "xlsx"
    return "csv"


async def fetch(source: Source, http: Http, settings: Settings) -> FetchResult:
    recipe = source.recipe
    conf = recipe.ckan
    package_id = conf.get("package_id")
    if not package_id:
        raise RecipeError(f"{source.id}: ckan.package_id is required")
    base = (conf.get("base_url") or DEFAULT_BASE).rstrip("/")
    changed = await http.datasets.modified(http, base, package_id)
    if changed:
        http.stop_if(f"{changed} uploaded")
    show = await http.get(f"{base}/api/3/action/package_show", params={"id": package_id}, lookup=True)
    ensure_ok(show, source.id)
    payload = parse_json(show.content, source.id)
    if not payload.get("success"):
        raise RecipeError(f"{source.id}: package_show failed: {payload.get('error')}")
    result = payload.get("result") or {}
    resources = result.get("resources") or []
    resource = pick_resource(resources, conf.get("resource") or {})
    url = substitute_env(str(resource.get("url") or ""), source)
    if not url:
        raise RecipeError(f"{source.id}: resource has no url")
    # Replacing an uploaded file changes its dataset; a file that is only linked can change without the portal knowing.
    uploaded = urlsplit(url).hostname == urlsplit(base).hostname
    mark = f"{change_time(result)} {'uploaded' if uploaded else 'linked'}"
    http.mark(mark)
    if uploaded:
        http.stop_if(mark)
    download = await http.get(url)
    ensure_ok(download, source.id)
    content = download.content
    fmt = _guess_format(resource, download.content_type)
    cap = min(recipe.max_records, settings.max_records_per_fetch)
    if looks_like_xlsx(content):
        fmt = "xlsx"  # whatever the portal calls it: some workbooks are listed as CSV
    elif fmt == "zip" or (content.startswith(ZIP_MAGIC) and fmt != "xlsx"):
        content, member = unzip_first(content)
        fmt = "xlsx" if member.lower().endswith(".xlsx") else "json" if member.lower().endswith(".json") else "csv"
    if fmt in {"csv", "tsv"}:
        records = parse_csv(content, recipe.encoding, recipe.delimiter or ("\t" if fmt == "tsv" else None), recipe.header_row, cap)
    elif fmt == "xlsx":
        records = parse_xlsx(content, recipe.sheet, recipe.header_row, cap)
    elif fmt == "geojson":
        from .feeds import geojson_records

        records = geojson_records(parse_json(content, source.id), recipe.records_path or "features")
    elif conf.get("layout") == LAYOUT:
        records = newest_report(parse_json(content, source.id), source.id)
    else:
        records = extract_records(parse_json(content, source.id), recipe.records_path)
    meta = {
        "dataset_title": result.get("title"),
        "dataset_modified": result.get("metadata_modified"),
        "resource_name": resource.get("name"),
        "resource_url": url,
        "resource_modified": resource.get("last_modified") or resource.get("resource_modified"),
        "format": fmt,
    }
    return FetchResult(records=records, raw_bytes=len(download.content), meta=meta)
