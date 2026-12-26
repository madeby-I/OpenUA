"""Presentation models shared by curated views and source previews.

The portal never shows SQL, column names or JSON. Everything a person sees is described here:
a bilingual label, a value format and a unit. The server runs the SQL; the browser only formats.
"""

from __future__ import annotations

import html
import re
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

Format = Literal["text", "money", "number", "percent", "date", "datetime", "ago", "link", "badge", "change", "code"]
IDENT_SEGMENT = re.compile(r"^[^\"\x00]{1,120}$")
ENTITY = re.compile(r"&(#\d{1,6}|#x[0-9a-f]{1,6}|[a-z]{2,8});", re.I)


def readable(value: Any) -> Any:
    """Text as a person reads it: feeds and portals often send '&quot;' and '&#39;' already escaped.

    The portal escapes everything it shows, so decoding here never lets markup through.
    """
    if isinstance(value, str) and "&" in value and ENTITY.search(value):
        return html.unescape(value)
    return value


class Text(BaseModel):
    """A bilingual string. Ukrainian is the product's first language."""

    model_config = ConfigDict(extra="forbid")

    uk: str = Field(min_length=1, max_length=400)
    en: str = Field(min_length=1, max_length=400)


class ValueField(BaseModel):
    """One displayed value: which result column, how to label it, how to format it."""

    model_config = ConfigDict(extra="forbid")

    key: str = Field(min_length=1, max_length=200, description="Result column (views) or table column / dotted struct path (sources)")
    expr: str | None = Field(default=None, max_length=1000, description="Sources only: SQL expression instead of a plain column")
    label: Text | None = None
    format: Format = "text"
    unit: str = Field(default="", max_length=20)
    digits: int | None = Field(default=None, ge=0, le=6)
    map: dict[str, Text] | None = Field(default=None, description="Show codes as words, e.g. {'complete': {'uk': 'Завершено', 'en': 'Complete'}}")
    better: Literal["up", "down"] | None = Field(default=None, description="format change: which direction is good news (green); None = neutral colour")

    @field_validator("key")
    @classmethod
    def _check_key(cls, value: str) -> str:
        if not all(IDENT_SEGMENT.match(part) for part in value.split(".")):
            raise ValueError(f"invalid field key {value!r}")
        return value


class Display(BaseModel):
    """How a source's latest records appear on its page (catalog entry field ``display``)."""

    model_config = ConfigDict(extra="forbid")

    kind: Literal["cards", "table"] = "cards"
    title: ValueField
    subtitle: ValueField | None = None
    value: ValueField | None = None
    date: ValueField | None = None
    badge: ValueField | None = None
    meta: list[ValueField] = Field(default_factory=list, max_length=4)
    link: ValueField | None = None
    where: str | None = Field(default=None, max_length=1000)
    order_by: str | None = Field(default=None, max_length=300)
    limit: int = Field(default=12, ge=1, le=100)
