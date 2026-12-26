"""The source catalog: what OpenUA pulls, from where, how, and how often.

Sources are declared in JSON files under ``catalog/`` (one file per family). Each entry
is validated into a :class:`Source`. A source carries a *recipe* — a declarative
description of how to fetch and parse it — so most sources need no Python at all.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
from functools import cached_property
from pathlib import Path
from typing import Any, Literal
from urllib.parse import urlsplit

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from .policy import POLICY_FILE, Policy, Verdict
from .presentation import Display

ID_PATTERN = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
ENV_PATTERN = re.compile(r"\$\{([A-Z][A-Z0-9_]*)\}")

RecipeKind = Literal["http_json", "csv", "xlsx", "rss", "geojson", "xml", "ckan", "html", "mcp", "custom"]
SourceStatus = Literal["live", "needs-key", "geo-blocked", "docs-only", "disabled"]
AuthType = Literal["none", "free-key", "paid-key", "oauth", "basic"]


class CatalogError(ValueError):
    """Raised when the catalog on disk is malformed."""


class MissingSecret(RuntimeError):
    """Raised when a source needs an environment variable that is not set."""

    def __init__(self, source_id: str, env_name: str) -> None:
        super().__init__(f"source {source_id!r} needs environment variable {env_name} (not set)")
        self.source_id = source_id
        self.env_name = env_name


class Auth(BaseModel):
    model_config = ConfigDict(extra="forbid")

    type: AuthType = "none"
    env: str | None = Field(default=None, description="Environment variable that holds the key")
    header: str | None = Field(default=None, description="Header name to send the key in")
    prefix: str = Field(default="", description="Prefix before the key inside the header, e.g. 'Bearer '")
    param: str | None = Field(default=None, description="Query parameter name to send the key in")
    signup_url: str | None = None
    notes: str = ""


class Expand(BaseModel):
    """Optional second step: fetch a detail URL per record and replace the record with it."""

    model_config = ConfigDict(extra="forbid")

    url: str = Field(description="Template with {field} placeholders taken from the list record")
    records_path: str = ""
    max: int = Field(default=50, ge=1, le=2000)
    concurrency: int = Field(default=4, ge=1, le=16)
    merge: bool = Field(default=True, description="Merge the list record into the detail record")


class EachVariant(BaseModel):
    """One run of a recipe that repeats per region, budget, …: its own params/body, and labels for its records."""

    model_config = ConfigDict(extra="forbid")

    add: dict[str, str | int | float] = Field(min_length=1, description="Fields added to every record of this run")
    params: dict[str, Any] = Field(default_factory=dict, description="Merged over the recipe's params")
    body: dict[str, Any] = Field(default_factory=dict, description="Merged over the recipe's JSON body")


class PeriodRule(BaseModel):
    """Where the period the data is FOR is written when its rows carry none (see ``openua/recipes/period.py``)."""

    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    from_: Literal["resource_name", "file_name", "published", "css"] = Field(
        alias="from", description="CKAN resource title, the file name, the resource's publication day, or a page element")
    css: str = Field(default="", description="For from=css: the element whose text names the period, e.g. 'table caption'")
    field: str = Field(default="period", min_length=1, description="Field added to every record")

    @model_validator(mode="after")
    def _css_needs_selector(self) -> PeriodRule:
        if self.from_ == "css" and not self.css:
            raise ValueError("period.from 'css' needs a 'css' selector")
        return self


# Words only a browser puts in its User-Agent. OpenUA always names itself; a recipe may not pretend otherwise.
BROWSER_AGENT = re.compile(r"mozilla/|applewebkit|chrome/|safari/|firefox/|gecko/|edg/|opera|msie|trident/", re.IGNORECASE)


class Recipe(BaseModel):
    model_config = ConfigDict(extra="forbid")

    kind: RecipeKind
    url: str = ""
    method: Literal["GET", "POST"] = "GET"
    params: dict[str, Any] = Field(default_factory=dict)
    headers: dict[str, str] = Field(default_factory=dict)
    body: Any = None
    records_path: str = Field(
        default="", description="Dotted path to the array of records; a ? at its end also takes a bare array, for a wrapper that comes and goes; an answer with neither is an error"
    )
    key: list[str] = Field(default_factory=list, description="Fields that identify a record")
    pagination: dict[str, Any] | None = None
    expand: Expand | None = None
    max_records: int = Field(default=50_000, ge=1)
    encoding: str | None = None
    delimiter: str | None = None
    sheet: str | int | None = None
    header_row: int = Field(default=0, ge=0)
    selectors: dict[str, Any] = Field(default_factory=dict)
    ckan: dict[str, Any] = Field(default_factory=dict)
    mcp: dict[str, Any] = Field(default_factory=dict)
    custom: str = Field(default="", description="'package.module:function' for kind=custom")
    transform: dict[str, Any] = Field(default_factory=dict)
    each: list[EachVariant] = Field(default_factory=list, max_length=60, description="Run the recipe once per variant")
    period: PeriodRule | None = Field(default=None, description="Stamp every record with the period read from the file's name or title")

    @field_validator("headers")
    @classmethod
    def _honest_client(cls, headers: dict[str, str]) -> dict[str, str]:
        for name, value in headers.items():
            if name.lower() == "user-agent" and BROWSER_AGENT.search(value):
                raise ValueError(f"User-Agent {value!r} looks like a browser: a recipe must name its client honestly")
        return headers


class Source(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str
    name: str
    name_uk: str = ""
    publisher: str = ""
    publisher_uk: str = ""
    category: str
    subcategory: str = ""
    website: str = ""
    docs_url: str = ""
    license: str = ""
    license_uk: str = ""
    business_value: str = ""
    business_value_uk: str = ""
    refresh_seconds: int = Field(default=86_400, ge=60)
    min_check_seconds: int = Field(default=0, ge=0, description="Shortest wait between two checks, however often the engine checks")
    upstream_refresh: str = ""
    tags: list[str] = Field(default_factory=list)
    auth: Auth = Field(default_factory=Auth)
    recipe: Recipe
    status: SourceStatus = "live"
    sample_fields: list[str] = Field(default_factory=list)
    notes: str = ""
    display: Display | None = None
    volatile: bool = Field(default=False, description="Row count swings by nature (live alerts): the shrink guard lets it shrink or empty")

    @field_validator("id")
    @classmethod
    def _check_id(cls, value: str) -> str:
        if not ID_PATTERN.match(value):
            raise ValueError(f"source id {value!r} must be kebab-case (a-z, 0-9, hyphens)")
        return value

    @field_validator("category")
    @classmethod
    def _check_category(cls, value: str) -> str:
        cleaned = value.strip().lower()
        if not cleaned:
            raise ValueError("category must not be empty")
        return cleaned

    @model_validator(mode="after")
    def _checked_within_refresh(self) -> Source:
        if self.min_check_seconds > self.refresh_seconds:
            raise ValueError(f"min_check_seconds {self.min_check_seconds} is longer than refresh_seconds "
                             f"{self.refresh_seconds}: the pages would call the data late before its next check")
        return self

    @property
    def typed_table(self) -> str:
        return "t_" + self.id.replace("-", "_")

    @cached_property
    def recipe_hash(self) -> str:
        """Identifies how the source is pulled: when it changes, the stored rows came from an older recipe."""
        recipe = self.recipe.model_dump(mode="json", exclude_defaults=True)
        return hashlib.sha256(json.dumps(recipe, sort_keys=True, ensure_ascii=False).encode()).hexdigest()[:16]

    def secret(self) -> str | None:
        if not self.auth.env:
            return None
        value = os.environ.get(self.auth.env)
        return value if value else None

    def fetchability(self) -> tuple[bool, str]:
        """Whether the scheduler should attempt this source, and why not if not."""
        if self.status == "disabled":
            return False, "disabled in catalog"
        if self.status == "docs-only":
            return False, "no machine-readable endpoint yet (docs-only)"
        if self.auth.type in {"free-key", "paid-key", "oauth", "basic"} and self.auth.env and not self.secret():
            return False, f"needs environment variable {self.auth.env}"
        if self.status == "geo-blocked":
            # Still attempted: the label records that some networks (e.g. US IPs) are refused,
            # so the same catalog starts working unattended on a Ukrainian or EU host.
            return True, "ok (may be refused outside Ukraine/EU)"
        return True, "ok"


def source_host(source: Source) -> str:
    """The upstream host a source is pulled from ('mcp:<command>' for MCP servers)."""
    recipe = source.recipe
    if recipe.kind == "ckan":
        url = recipe.ckan.get("base_url") or "https://data.gov.ua"
    elif recipe.kind == "mcp":
        return "mcp:" + str(recipe.mcp.get("command", ""))
    else:
        url = recipe.url
    return urlsplit(url).hostname or recipe.kind


def substitute_env(value: str, source: Source) -> str:
    """Replace ``${VAR}`` placeholders with environment values; missing ones raise."""

    def _replace(match: re.Match[str]) -> str:
        name = match.group(1)
        found = os.environ.get(name)
        if not found:
            raise MissingSecret(source.id, name)
        return found

    return ENV_PATTERN.sub(_replace, value)


def _parse_file(path: Path) -> list[dict[str, Any]]:
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise CatalogError(f"{path.name}: invalid JSON at line {exc.lineno}: {exc.msg}") from exc
    if isinstance(payload, dict) and "sources" in payload:
        payload = payload["sources"]
    if not isinstance(payload, list):
        raise CatalogError(f"{path.name}: expected a list of sources or {{'sources': [...]}}")
    return payload


def load_catalog(catalog_dir: Path) -> list[Source]:
    """Load and validate every ``*.json`` file in the catalog directory."""
    if not catalog_dir.is_dir():
        raise CatalogError(f"catalog directory not found: {catalog_dir}")
    sources: list[Source] = []
    seen: dict[str, str] = {}
    for path in sorted(catalog_dir.glob("*.json")):
        if path.name == POLICY_FILE:  # the data policy, not sources (see openua/policy.py)
            continue
        for index, raw in enumerate(_parse_file(path)):
            try:
                source = Source.model_validate(raw)
            except Exception as exc:  # pydantic.ValidationError, re-raised with location
                raise CatalogError(f"{path.name} entry #{index} ({raw.get('id', '?')}): {exc}") from exc
            if source.id in seen:
                raise CatalogError(f"duplicate source id {source.id!r} in {path.name} and {seen[source.id]}")
            seen[source.id] = path.name
            sources.append(source)
    return sorted(sources, key=lambda s: (s.category, s.id))


class Catalog:
    """In-memory index over the loaded sources, with the data policy that applies to them."""

    def __init__(self, sources: list[Source], policy: Policy | None = None) -> None:
        self._sources = list(sources)
        self._by_id = {s.id: s for s in self._sources}
        self.policy = policy or Policy()

    @classmethod
    def load(cls, catalog_dir: Path) -> Catalog:
        return cls(load_catalog(catalog_dir), Policy.load(catalog_dir))

    def fetchability(self, source: Source) -> tuple[bool, str]:
        """Source.fetchability() plus the data policy: an off source is never pulled."""
        off = self.policy.off_reason(source.id)
        if off is not None:
            return False, f"off by the data policy ({off})"
        return source.fetchability()

    def verdict(self, source: Source) -> Verdict:
        """What the data policy allows for this source: shown or off, licence class, masked fields."""
        return self.policy.verdict(source.id, source.license, source_host(source))

    def __len__(self) -> int:
        return len(self._sources)

    def __iter__(self):
        return iter(self._sources)

    def get(self, source_id: str) -> Source | None:
        return self._by_id.get(source_id)

    def require(self, source_id: str) -> Source:
        source = self._by_id.get(source_id)
        if source is None:
            raise KeyError(f"unknown source {source_id!r}")
        return source

    def categories(self) -> dict[str, int]:
        counts: dict[str, int] = {}
        for source in self._sources:
            counts[source.category] = counts.get(source.category, 0) + 1
        return dict(sorted(counts.items()))

    def search(self, query: str = "", category: str | None = None, status: str | None = None) -> list[Source]:
        needle = query.strip().lower()
        results = []
        for source in self._sources:
            if category and source.category != category:
                continue
            if status and source.status != status:
                continue
            if needle:
                haystack = " ".join(
                    [source.id, source.name, source.name_uk, source.publisher, source.category,
                     source.subcategory, source.business_value, " ".join(source.tags)]
                ).lower()
                if needle not in haystack:
                    continue
            results.append(source)
        return results
