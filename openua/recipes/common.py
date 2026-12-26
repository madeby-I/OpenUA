"""Helpers shared by recipes: request building, record extraction, transforms."""

from __future__ import annotations

import re
from typing import Any

import orjson

from ..catalog import Source, substitute_env
from ..http import HttpResponse
from ..redact import redact
from .base import RecipeError

PLACEHOLDER = re.compile(r"\{([A-Za-z0-9_.]+)\}")
# An ArcGIS REST layer (Kyiv's city maps): a failed query still comes back as HTTP 200.
ARCGIS_LAYER = re.compile(r"/rest/services/.+/(?:MapServer|FeatureServer|ImageServer)\b", re.IGNORECASE)


def build_request(source: Source) -> tuple[str, dict[str, Any], dict[str, str], Any]:
    """Resolve URL, params, headers and body with env substitution and auth injection."""
    recipe = source.recipe
    url = substitute_env(recipe.url, source)
    params = {k: (substitute_env(v, source) if isinstance(v, str) else v) for k, v in recipe.params.items()}
    headers = {k: substitute_env(v, source) for k, v in recipe.headers.items()}
    body = recipe.body
    if isinstance(body, str):
        body = substitute_env(body, source)
    secret = source.secret()
    if secret:
        if source.auth.header:
            headers[source.auth.header] = f"{source.auth.prefix}{secret}"
        if source.auth.param:
            params[source.auth.param] = secret
        if source.auth.type == "basic" and not source.auth.header:
            headers["Authorization"] = f"Basic {secret}"
    return url, params, headers, body


def ensure_ok(response: HttpResponse, source_id: str) -> None:
    if response.status >= 400:
        snippet = response.content[:200].decode("utf-8", errors="replace").replace("\n", " ")
        raise RecipeError(redact(f"{source_id}: HTTP {response.status} from {response.url}: {snippet}"))


def ensure_no_arcgis_error(payload: Any, url: str, source_id: str) -> None:
    """ArcGIS answers a failed query with HTTP 200 and a top-level ``error``: that is a failed pull, not an empty one."""
    if not (ARCGIS_LAYER.search(url) and isinstance(payload, dict) and payload.get("error")):
        return
    error = payload["error"]
    code, message = (error.get("code"), error.get("message")) if isinstance(error, dict) else (None, error)
    raise RecipeError(redact(f"{source_id}: ArcGIS error {code} from {url}: {str(message)[:200]}"))


def parse_json(content: bytes, source_id: str) -> Any:
    if not content.strip():
        raise RecipeError(f"{source_id}: empty response body")
    try:
        return orjson.loads(content)
    except orjson.JSONDecodeError as exc:
        head = content[:120].decode("utf-8", errors="replace").replace("\n", " ")
        raise RecipeError(f"{source_id}: response is not JSON ({exc}); starts with: {head!r}") from exc


def get_path(obj: Any, path: str) -> Any:
    """Walk a dotted path. ``*`` on a dict yields its values; digits index lists."""
    if not path:
        return obj
    current = obj
    for segment in path.split("."):
        if current is None:
            return None
        if segment == "*":
            if isinstance(current, dict):
                current = list(current.values())
            continue
        if isinstance(current, list):
            if segment.isdigit() and int(segment) < len(current):
                current = current[int(segment)]
            else:
                return None
        elif isinstance(current, dict):
            current = current.get(segment)
        else:
            return None
    return current


def to_records(obj: Any) -> list[dict[str, Any]]:
    if obj is None:
        return []
    if isinstance(obj, list):
        return [item if isinstance(item, dict) else {"value": item} for item in obj]
    if isinstance(obj, dict):
        return [obj]
    return [{"value": obj}]


def extract_records(payload: Any, records_path: str) -> list[dict[str, Any]]:
    """Extract records at ``records_path``; a path ending in ``*`` explodes a dict of dicts, one ending in ``?``
    names a wrapper the publisher sometimes leaves out: a bare list is then the records."""
    if records_path.endswith("?"):
        if isinstance(payload, list):
            return to_records(payload)
        records_path = records_path[:-1]
        if get_path(payload, records_path) is None:  # an error object, not "nothing today"
            keys = ", ".join(sorted(map(str, payload))[:8]) if isinstance(payload, dict) else type(payload).__name__
            raise RecipeError(f"the answer has no {records_path} and is not a list ({keys})")
    if records_path.endswith("*"):
        base = records_path[:-1].rstrip(".")
        node = get_path(payload, base)
        if isinstance(node, dict):
            return [
                ({"_key": key, **value} if isinstance(value, dict) else {"_key": key, "value": value})
                for key, value in node.items()
            ]
        return to_records(node)
    node = get_path(payload, records_path)
    if node is None and records_path:
        return []
    return to_records(node)


def flatten(record: dict[str, Any], prefix: str = "") -> dict[str, Any]:
    flat: dict[str, Any] = {}
    for key, value in record.items():
        name = f"{prefix}{key}"
        if isinstance(value, dict) and value:
            flat.update(flatten(value, name + "."))
        else:
            flat[name] = value
    return flat


def check_lookup(lookup: Any) -> dict[str, dict[str, dict[str, Any]]]:
    """``{"cityId": {"115": {"city": "Одеса", "city_en": "Odesa"}}}``: field -> value -> fields to add."""
    valid = isinstance(lookup, dict) and all(
        isinstance(table, dict) and all(isinstance(fields, dict) for fields in table.values()) for table in lookup.values()
    )
    if not valid:
        raise RecipeError('transform.lookup must map a field to {value: {field: value, ...}}')
    return lookup


def looked_up(item: dict[str, Any], lookup: dict[str, dict[str, dict[str, Any]]]) -> dict[str, Any]:
    """The record plus the fields its values name in ``lookup`` (values compared as text; unknown adds nothing)."""
    extra: dict[str, Any] = {}
    for field, table in lookup.items():
        value = item.get(field)
        if value is not None:
            extra.update(table.get(str(value), {}))
    return {**item, **extra} if extra else item


def compile_cut(cut: Any) -> dict[str, list[re.Pattern[str]]]:
    """``{"title": ["VIN [A-Z0-9]{17}"]}``: field -> patterns removed from its text before it is stored."""
    if not isinstance(cut, dict) or not all(isinstance(patterns, list) for patterns in cut.values()):
        raise RecipeError("transform.cut must map a field to a list of regular expressions")
    try:
        return {field: [re.compile(pattern) for pattern in patterns] for field, patterns in cut.items()}
    except (re.error, TypeError) as exc:
        raise RecipeError(f"transform.cut has a bad regular expression: {exc}") from exc


def cut_text(item: dict[str, Any], cut: dict[str, list[re.Pattern[str]]]) -> dict[str, Any]:
    """The record with every matching part removed from the named text fields."""
    changed: dict[str, Any] = {}
    for field, patterns in cut.items():
        text = item.get(field)
        if isinstance(text, str):
            for pattern in patterns:
                text = pattern.sub("", text)
            changed[field] = text.strip(" ,;")
    return {**item, **changed}


def apply_transform(records: list[dict[str, Any]], transform: dict[str, Any]) -> list[dict[str, Any]]:
    if not transform:
        return records
    keep = transform.get("keep")
    drop = set(transform.get("drop") or [])
    rename = transform.get("rename") or {}
    lookup = check_lookup(transform["lookup"]) if "lookup" in transform else {}
    cut = compile_cut(transform["cut"]) if "cut" in transform else {}
    add = transform.get("add") or {}
    do_flatten = bool(transform.get("flatten"))
    out: list[dict[str, Any]] = []
    for record in records:
        item = flatten(record) if do_flatten else dict(record)
        if keep:
            item = {k: item.get(k) for k in keep}
        if drop:
            item = {k: v for k, v in item.items() if k not in drop}
        if rename:
            item = {rename.get(k, k): v for k, v in item.items()}
        if cut:
            item = cut_text(item, cut)
        if lookup:
            item = looked_up(item, lookup)
        if add:
            item = {**item, **add}
        out.append(item)
    return out


def fill_template(template: str, record: dict[str, Any]) -> str:
    """Replace ``{field}`` / ``{a.b}`` placeholders with values from the record."""

    def _sub(match: re.Match[str]) -> str:
        value = get_path(record, match.group(1))
        if value is None:
            raise RecipeError(f"template field {match.group(1)!r} missing in record")
        return str(value)

    return PLACEHOLDER.sub(_sub, template)
