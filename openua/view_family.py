"""Page families: one template page filled in per member (a page for every region).

``views/families/<name>.json`` holds ``{"hub", "parent", "members": [...], "template": {...}}``. Every
``{{key}}`` in the template's strings is replaced by the member's value, so 25 region pages are one file
instead of 25 copies. A template block with ``"needs": "key"`` is left out for members without that value.
The pages sit behind their ``parent`` page (it links to them) instead of each being a tile of the topic.

Member values land inside SQL, so a placeholder in SQL must sit inside a quoted literal, values may hold only a
short list of harmless characters, and they never come from a request: they are part of the repository.
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

FAMILY_DIR = "families"
PLACEHOLDER = re.compile(r"\{\{(\w+)\}\}")
SAFE_VALUE = re.compile(r"^[\w .,-]{0,120}$")  # no quotes, backslashes, brackets or braces: nothing can leave a SQL string


class Family(BaseModel):
    model_config = ConfigDict(extra="forbid")

    hub: str
    parent: str
    members: list[dict[str, str | int | None]] = Field(min_length=1, max_length=60)
    template: dict[str, Any]


class FamilyError(ValueError):
    """A family file is malformed."""


def _fill(node: Any, member: dict[str, Any]) -> Any:
    if isinstance(node, str):
        def value(m: re.Match[str]) -> str:
            if m.group(1) not in member:
                raise FamilyError(f"template names {m.group(1)!r}, which member {member.get('id')!r} does not have")
            return str(member[m.group(1)] if member[m.group(1)] is not None else "")
        return PLACEHOLDER.sub(value, node)
    if isinstance(node, list):
        return [_fill(item, member) for item in node]
    if isinstance(node, dict):
        return {key: _fill(item, member) for key, item in node.items()}
    return node


def _check(member: dict[str, Any]) -> None:
    for key, value in member.items():
        if value is not None and not SAFE_VALUE.match(str(value)):
            raise FamilyError(f"member {member.get('id')!r}: value of {key!r} has characters a page may not use")


def _quoted_only(node: Any, path: str = "template") -> None:
    """In SQL a placeholder must sit inside a '…' literal, so a value can only ever be a string there."""
    if isinstance(node, dict):
        for key, item in node.items():
            if key == "sql" and isinstance(item, str):
                outside = item.split("'")[::2]  # the parts between literals
                if any(PLACEHOLDER.search(part) for part in outside):
                    raise FamilyError(f"{path}.sql: put every {{{{key}}}} inside quotes, e.g. cityId = '{{{{lun}}}}'")
            else:
                _quoted_only(item, f"{path}.{key}")
    elif isinstance(node, list):
        for i, item in enumerate(node):
            _quoted_only(item, f"{path}[{i}]")


def expand(family: Family) -> list[dict[str, Any]]:
    """The family's pages as plain view documents (validated by the caller like any other page)."""
    _quoted_only(family.template)
    pages = []
    for member in family.members:
        _check(member)
        page = _fill(family.template, member)
        page["blocks"] = [{k: v for k, v in block.items() if k != "needs"}
                          for block in page.get("blocks", []) if not block.get("needs") or member.get(block["needs"])]
        pages.append({**page, "parent": family.parent})
    return pages


def load_families(views_dir: Path) -> list[tuple[Family, list[dict[str, Any]]]]:
    folder = views_dir / FAMILY_DIR
    if not folder.is_dir():
        return []
    out = []
    for path in sorted(folder.glob("*.json")):
        try:
            family = Family.model_validate(json.loads(path.read_text(encoding="utf-8")))
            out.append((family, expand(family)))
        except Exception as exc:
            raise FamilyError(f"{FAMILY_DIR}/{path.name}: {exc}") from exc
    return out
