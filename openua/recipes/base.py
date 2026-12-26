from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


class RecipeError(RuntimeError):
    """A recipe could not produce records (bad response, unparseable payload, ...)."""


@dataclass
class FetchResult:
    records: list[dict[str, Any]]
    raw_bytes: int = 0
    meta: dict[str, Any] = field(default_factory=dict)
