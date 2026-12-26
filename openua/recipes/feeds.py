"""RSS/Atom, XML and GeoJSON recipes."""

from __future__ import annotations

import re
import time
from typing import Any

import feedparser
import xmltodict

from ..catalog import Source
from ..config import Settings
from ..http import Http
from .base import FetchResult, RecipeError
from .common import build_request, ensure_no_arcgis_error, ensure_ok, extract_records, parse_json

TAG_RE = re.compile(r"<[^>]+>")
WS_RE = re.compile(r"\s+")


def strip_html(text: str | None) -> str:
    if not text:
        return ""
    return WS_RE.sub(" ", TAG_RE.sub(" ", text)).strip()


def _iso(struct: time.struct_time | None) -> str | None:
    if not struct:
        return None
    try:
        return time.strftime("%Y-%m-%dT%H:%M:%SZ", struct)
    except (ValueError, OverflowError):
        return None


async def _download(source: Source, http: Http) -> bytes:
    url, params, headers, body = build_request(source)
    if source.recipe.method == "POST":
        response = await http.post(url, params=params, headers=headers, json_body=body)
    else:
        response = await http.get(url, params=params, headers=headers)
    ensure_ok(response, source.id)
    return response.content


def parse_feed(content: bytes, max_summary: int = 2000) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    parsed = feedparser.parse(content)
    if parsed.get("bozo") and not parsed.get("entries"):
        raise RecipeError(f"feed could not be parsed: {parsed.get('bozo_exception')}")
    records: list[dict[str, Any]] = []
    for entry in parsed.entries:
        link = entry.get("link")
        records.append(
            {
                "id": entry.get("id") or link or entry.get("title"),
                "title": strip_html(entry.get("title")),
                "link": link,
                "published": entry.get("published") or entry.get("updated"),
                "published_at": _iso(entry.get("published_parsed") or entry.get("updated_parsed")),
                "summary": strip_html(entry.get("summary"))[:max_summary],
                "author": entry.get("author"),
                "tags": [t.get("term") for t in entry.get("tags", []) if t.get("term")],
            }
        )
    meta = {"feed_title": strip_html(parsed.feed.get("title")), "feed_link": parsed.feed.get("link")}
    return records, meta


async def fetch_rss(source: Source, http: Http, settings: Settings) -> FetchResult:
    content = await _download(source, http)
    records, meta = parse_feed(content)
    return FetchResult(records=records, raw_bytes=len(content), meta=meta)


async def fetch_xml(source: Source, http: Http, settings: Settings) -> FetchResult:
    content = await _download(source, http)
    try:
        payload = xmltodict.parse(content)
    except Exception as exc:
        raise RecipeError(f"{source.id}: XML could not be parsed: {exc}") from exc
    records = extract_records(payload, source.recipe.records_path)
    return FetchResult(records=records, raw_bytes=len(content))


def _centroid(geometry: dict[str, Any]) -> tuple[float | None, float | None]:
    gtype = geometry.get("type")
    coords = geometry.get("coordinates")
    try:
        if gtype == "Point":
            return float(coords[0]), float(coords[1])
        if gtype in {"LineString", "MultiPoint"}:
            points = coords
        elif gtype in {"Polygon", "MultiLineString"}:
            points = coords[0]
        elif gtype == "MultiPolygon":
            points = coords[0][0]
        else:
            return None, None
        xs = [float(p[0]) for p in points]
        ys = [float(p[1]) for p in points]
        return sum(xs) / len(xs), sum(ys) / len(ys)
    except (TypeError, IndexError, ValueError, ZeroDivisionError):
        return None, None


def geojson_records(payload: Any, records_path: str = "features", keep_geometry_bytes: int = 20_000) -> list[dict[str, Any]]:
    features = extract_records(payload, records_path or "features")
    records: list[dict[str, Any]] = []
    for feature in features:
        props = feature.get("properties") if isinstance(feature.get("properties"), dict) else {}
        geometry = feature.get("geometry") if isinstance(feature.get("geometry"), dict) else None
        record: dict[str, Any] = {**props}
        if "id" in feature and "id" not in record:
            record["id"] = feature["id"]
        if geometry:
            lon, lat = _centroid(geometry)
            record["_geometry_type"] = geometry.get("type")
            record["_lon"] = lon
            record["_lat"] = lat
            compact = str(geometry.get("coordinates"))
            if len(compact) <= keep_geometry_bytes:
                record["_geometry"] = geometry
        records.append(record)
    return records


async def fetch_geojson(source: Source, http: Http, settings: Settings) -> FetchResult:
    content = await _download(source, http)
    payload = parse_json(content, source.id)
    ensure_no_arcgis_error(payload, source.recipe.url, source.id)
    return FetchResult(records=geojson_records(payload, source.recipe.records_path), raw_bytes=len(content))
