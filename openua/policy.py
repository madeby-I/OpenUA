"""What OpenUA may show: personal data, robots rules, licences and wartime safety, in one file.

``catalog/policy.json`` holds every decision:

* ``sources.<id>.off`` switches a source off (``personal``, ``robots``, ``refused``, ``wartime``) with a one-line
  reason. An off source stays in the catalog, but it is not pulled and none of its stored rows are
  served. ``OPENUA_INCLUDE_PERSONAL_DATA=1`` (a private install) switches the ``personal`` ones back on.
* ``sources.<id>.hide`` lists fields that are always blanked when read (a contact person's phone in a
  tender). A field may carry ``"if": <regex>`` to blank it only when the value matches (a 10-digit
  personal tax number where companies have 8 digits).
* ``sources.<id>.people`` blanks whole rows about private people in a source that mixes them with
  companies: when any ``when`` field matches its regex, only the ``keep`` fields stay.
* ``licence_rules`` / ``hosts`` / ``sources.<id>.licence`` give every source a licence class, and the
  class decides what a public copy may redistribute.

The rules are applied when data is read, never when it is stored, so rows already in the lake obey a
policy change at once. ``Lake`` applies them to records, search and SQL; ``Service`` to listings.

Path syntax: ``a.b`` walks into objects, ``a[]`` walks into every item of a list
(``bids[].tenderers[].contactPoint``). Regexes must match the whole value and use the subset shared by
Python and DuckDB (RE2): no look-arounds or back-references.
"""

from __future__ import annotations

import copy
import json
import os
import re
from collections.abc import Collection
from dataclasses import dataclass
from functools import cached_property
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from .presentation import Text

POLICY_FILE = "policy.json"
INCLUDE_PERSONAL_ENV = "OPENUA_INCLUDE_PERSONAL_DATA"

OffReason = Literal["personal", "robots", "refused", "wartime"]
LicenceClass = Literal["open", "public", "noncommercial", "unofficial"]
Redistribution = Literal["full", "noncommercial", "figures-only"]

# What a public copy (the Cloudflare snapshot, a demo) may carry for each licence class.
REDISTRIBUTION: dict[str, Redistribution] = {
    "open": "full",
    "public": "full",
    "noncommercial": "noncommercial",
    "unofficial": "figures-only",
}
DEFAULT_LICENCE: LicenceClass = "unofficial"  # unknown terms: the cautious class
# Checked after policy.json's own rules, so a catalog without one still knows the common open licences.
BUILT_IN_LICENCE_RULES: tuple[tuple[str, LicenceClass], ...] = (
    (r"\bNC\b|BY-NC|non-?commercial", "noncommercial"),
    (r"CC[- ]?BY|CC0|ODbL|open government licence|public domain|open data", "open"),
)
PATH_RE = re.compile(r"^[^.\[\]]+(\[\])?(\.[^.\[\]]+(\[\])?)*$")
UNSUPPORTED_REGEX = re.compile(r"\(\?[=!<]|\\[1-9]")

HIDDEN_NOTE = Text(uk="Особисті дані людей у цьому джерелі приховано.", en="Personal details of people in this source are hidden.")


class PolicyError(ValueError):
    """catalog/policy.json is malformed."""


def _check_regex(value: str) -> str:
    if UNSUPPORTED_REGEX.search(value):
        raise ValueError(f"regex {value!r} uses look-arounds or back-references, which DuckDB cannot run")
    try:
        re.compile(value)
    except re.error as exc:
        raise ValueError(f"bad regex {value!r}: {exc}") from exc
    return value


def _check_path(value: str) -> str:
    if not PATH_RE.match(value):
        raise ValueError(f"bad field path {value!r}: use a.b for objects and a[] for lists")
    return value


class Hide(BaseModel):
    model_config = ConfigDict(extra="forbid")

    path: str
    if_: str | None = Field(default=None, alias="if", description="Blank only when the value matches")

    @field_validator("path")
    @classmethod
    def _path(cls, value: str) -> str:
        return _check_path(value)

    @field_validator("if_")
    @classmethod
    def _regex(cls, value: str | None) -> str | None:
        return None if value is None else _check_regex(value)


class People(BaseModel):
    """Rows about private people inside a source that also lists companies."""

    model_config = ConfigDict(extra="forbid")

    when: dict[str, str] = Field(default_factory=dict, description="field path (no lists) -> regex; any match marks a person")
    when_not: dict[str, str] = Field(
        default_factory=dict, description="field -> regex for a company name; a filled value that does not match marks a person"
    )
    keep: list[str] | None = Field(default=None, description="top-level fields still shown for a person (all others go)")
    hide: list[str] | None = Field(default=None, description="or: the fields blanked for a person (no lists)")

    @field_validator("when", "when_not")
    @classmethod
    def _rules(cls, value: dict[str, str]) -> dict[str, str]:
        for path, pattern in value.items():
            _check_path(path)
            if "[]" in path:
                raise ValueError(f"people.when path {path!r} cannot go through a list")
            _check_regex(pattern)
        return value

    @model_validator(mode="after")
    def _keep_or_hide(self) -> People:
        if not self.when and not self.when_not:
            raise ValueError("people needs when and/or when_not")
        if (self.keep is None) == (self.hide is None):
            raise ValueError("people needs exactly one of keep (fields shown) or hide (fields blanked)")
        for path in self.hide or []:
            _check_path(path)
            if "[]" in path:
                raise ValueError(f"people.hide path {path!r} cannot go through a list")
        return self


class SourcePolicy(BaseModel):
    model_config = ConfigDict(extra="forbid")

    off: OffReason | None = None
    reason: Text | None = None
    hide: list[Hide] = Field(default_factory=list)
    people: People | None = None
    licence: LicenceClass | None = None
    note: str = Field(default="", description="for maintainers: evidence behind the decision")

    @field_validator("hide", mode="before")
    @classmethod
    def _plain_paths(cls, value: Any) -> Any:
        if isinstance(value, list):
            return [{"path": v} if isinstance(v, str) else v for v in value]
        return value

    @model_validator(mode="after")
    def _reason_when_off(self) -> SourcePolicy:
        if self.off and self.reason is None:
            raise ValueError("a source that is off needs a reason (uk and en)")
        return self

    @property
    def masks(self) -> bool:
        return bool(self.hide or self.people)


class LicenceRule(BaseModel):
    model_config = ConfigDict(extra="forbid")

    pattern: str = Field(description="case-insensitive regex searched in the source's licence text")
    licence: LicenceClass

    @field_validator("pattern")
    @classmethod
    def _regex(cls, value: str) -> str:
        return _check_regex(value)


class PolicyFile(BaseModel):
    model_config = ConfigDict(extra="forbid")

    version: int = 1
    licence_rules: list[LicenceRule] = Field(default_factory=list)
    hosts: dict[str, LicenceClass] = Field(default_factory=dict)
    sources: dict[str, SourcePolicy] = Field(default_factory=dict)


@dataclass(frozen=True)
class Verdict:
    """The policy as it applies to one source on this install."""

    shown: bool
    off: str | None
    reason: Text | None
    licence: str
    redistribution: str
    masks: bool

    def public(self) -> dict[str, Any]:
        note = self.reason or (HIDDEN_NOTE if self.masks else None)
        return {
            "shown": self.shown,
            "off": self.off,
            "reason": note.model_dump() if note else None,
            "personal_fields_hidden": self.masks and self.shown,
            "licence_class": self.licence,
            "redistribution": self.redistribution,
        }


# ---------------------------------------------------------------------- record masking (Python side)
def split_path(path: str) -> list[tuple[str, bool]]:
    """'bids[].tenderers[].contactPoint' -> [('bids', True), ('tenderers', True), ('contactPoint', False)]."""
    return [(part[:-2], True) if part.endswith("[]") else (part, False) for part in path.split(".")]


def _blank(value: Any, pattern: re.Pattern[str] | None) -> bool:
    if pattern is None:
        return True
    return isinstance(value, (str, int)) and not isinstance(value, bool) and bool(pattern.fullmatch(str(value)))


def flat_keys(steps: list[tuple[str, bool]]) -> tuple[str, list[tuple[str, bool]]]:
    """Where a flattened record ('transform.flatten') keeps this path as one top-level key.

    Flattening joins nested object keys with dots and leaves lists alone, so the path up to (and
    including) its first list is one key: ('a.b.c', []) for 'a.b.c', ('a.b', [rest]) for 'a.b[].c'.
    """
    names: list[str] = []
    for index, (key, is_list) in enumerate(steps):
        names.append(key)
        if is_list:
            return ".".join(names), steps[index + 1:]
    return ".".join(names), []


def _hide_flat(node: dict[str, Any], steps: list[tuple[str, bool]], pattern: re.Pattern[str] | None) -> dict[str, Any]:
    """The same path in a flattened record: 'a.b' also blanks the keys 'a.b' and 'a.b.*'."""
    key, rest = flat_keys(steps)
    is_list = steps[len(key.split(".")) - 1][1]
    changed = dict(node)
    if is_list:
        if len(steps) > 1 and key in node and isinstance(node[key], list):
            changed[key] = [_hide(item, rest, pattern) for item in node[key]] if rest else [
                None if _blank(item, pattern) else item for item in node[key]
            ]
    else:
        for name, value in node.items():
            covered = name.startswith(key + ".") or (name == key and len(steps) > 1)
            if covered and value is not None and _blank(value, pattern):
                changed[name] = None
    return changed if changed != node else node


def _hide(node: Any, steps: list[tuple[str, bool]], pattern: re.Pattern[str] | None) -> Any:
    """A copy of ``node`` with the value at ``steps`` set to None (only where ``pattern`` matches)."""
    if not steps or not isinstance(node, dict):
        return node
    (key, is_list), rest = steps[0], steps[1:]
    if key not in node:
        return node
    value = node[key]
    if is_list:
        if not isinstance(value, list):
            return node
        if rest:
            new_value: Any = [_hide(item, rest, pattern) for item in value]
        else:
            new_value = [None if _blank(item, pattern) else item for item in value]
    elif rest:
        new_value = _hide(value, rest, pattern)
    else:
        new_value = None if (value is not None and _blank(value, pattern)) else value
    return node if new_value is value else {**node, key: new_value}


def hide_path(record: dict[str, Any], steps: list[tuple[str, bool]], pattern: re.Pattern[str] | None = None) -> dict[str, Any]:
    """Blank one hidden path in a record, nested or flattened."""
    return _hide_flat(_hide(record, steps, pattern), steps, pattern)


def get_path(node: Any, path: str) -> Any:
    if isinstance(node, dict) and path in node:
        return node[path]
    for part in path.split("."):
        if not isinstance(node, dict):
            return None
        node = node.get(part)
    return node


class SourceRules:
    """Compiled masking rules of one source."""

    def __init__(self, spec: SourcePolicy) -> None:
        self.spec = spec
        self.hide = [(split_path(h.path), re.compile(h.if_) if h.if_ else None) for h in spec.hide]
        people = spec.people
        self.when = [(path, re.compile(pattern)) for path, pattern in (people.when.items() if people else [])]
        self.when_not = [(path, re.compile(pattern)) for path, pattern in (people.when_not.items() if people else [])]
        self.keep = list(people.keep) if people and people.keep is not None else None
        self.person_hide = [split_path(path) for path in (people.hide or [])] if people else []
        self._heads = {steps[0][0] for steps, _ in self.hide} | {steps[0][0] for steps in self.person_hide}
        self._heads |= {path.split(".")[0] for path, _ in [*self.when, *self.when_not]} | set(self.keep or [])

    def aligned(self, names: Collection[str]) -> SourceRules:
        """The same rules with top-level fields spelled as the data spells them.

        Publishers rename a column from ``id`` to ``Id`` without notice. An exact comparison would then miss
        the field: a hidden one would show, and a rule that needs it would hide every row.
        """
        missing = [head for head in self._heads if head not in names]
        if not missing:
            return self
        spelled = {name.lower(): name for name in names}
        renamed = {head: spelled[head.lower()] for head in missing if head.lower() in spelled}
        if not renamed:
            return self

        def steps_of(steps: list[tuple[str, bool]]) -> list[tuple[str, bool]]:
            (head, is_list), rest = steps[0], steps[1:]
            return [(renamed.get(head, head), is_list), *rest]

        def path_of(path: str) -> str:
            head, dot, rest = path.partition(".")
            return renamed.get(head, head) + dot + rest

        rules = copy.copy(self)
        rules.hide = [(steps_of(steps), pattern) for steps, pattern in self.hide]
        rules.person_hide = [steps_of(steps) for steps in self.person_hide]
        rules.when = [(path_of(path), pattern) for path, pattern in self.when]
        rules.when_not = [(path_of(path), pattern) for path, pattern in self.when_not]
        rules.keep = [renamed.get(key, key) for key in self.keep] if self.keep is not None else None
        return rules

    @property
    def has_people(self) -> bool:
        return bool(self.when or self.when_not)

    def is_person(self, record: dict[str, Any]) -> bool:
        for path, pattern in self.when:
            value = get_path(record, path)
            if value is not None and not isinstance(value, (dict, list)) and pattern.fullmatch(str(value)):
                return True
        for path, pattern in self.when_not:
            value = get_path(record, path)
            if isinstance(value, str) and value.strip() and not pattern.fullmatch(value):
                return True
        return False

    def mask(self, record: Any) -> Any:
        if not isinstance(record, dict):
            return record
        rules = self.aligned(record)
        if rules.has_people and rules.is_person(record):
            if rules.keep is not None:
                record = {k: record[k] for k in rules.keep if k in record}
            for steps in rules.person_hide:
                record = hide_path(record, steps)
        for steps, pattern in rules.hide:
            record = hide_path(record, steps, pattern)
        return record


# ---------------------------------------------------------------------- curated pages
TYPED_TABLE_RE = re.compile(r"\bt_([a-z0-9_]+)\b")


def reads_off(sql: str, off_ids: frozenset[str]) -> bool:
    """Whether SQL reads the typed table of any source that is off."""
    return any(m.group(1).replace("_", "-") in off_ids for m in TYPED_TABLE_RE.finditer(sql))


def reads_only_off(sql: str, off_ids: frozenset[str]) -> bool:
    """Whether SQL reads typed tables and every one of them belongs to a source that is off."""
    ids = {m.group(1).replace("_", "-") for m in TYPED_TABLE_RE.finditer(sql)}
    return bool(ids) and ids <= off_ids


# ---------------------------------------------------------------------- the policy
def include_personal_from_env() -> bool:
    return (os.environ.get(INCLUDE_PERSONAL_ENV) or "").strip().lower() in {"1", "true", "yes", "on"}


class Policy:
    """Loaded policy plus this install's switch for personal data."""

    def __init__(self, data: PolicyFile | None = None, include_personal: bool = False) -> None:
        self.data = data or PolicyFile()
        self.include_personal = include_personal
        rules = [(r.pattern, r.licence) for r in self.data.licence_rules] + list(BUILT_IN_LICENCE_RULES)
        self._licence_rules = [(re.compile(pattern, re.IGNORECASE), licence) for pattern, licence in rules]
        self._rules = {sid: SourceRules(spec) for sid, spec in self.data.sources.items() if spec.masks}

    @classmethod
    def load(cls, catalog_dir: Path, include_personal: bool | None = None) -> Policy:
        include = include_personal_from_env() if include_personal is None else include_personal
        path = Path(catalog_dir) / POLICY_FILE
        if not path.exists():
            return cls(None, include)
        try:
            data = PolicyFile.model_validate(json.loads(path.read_text(encoding="utf-8")))
        except Exception as exc:  # JSONDecodeError or pydantic.ValidationError, re-raised with the file name
            raise PolicyError(f"{POLICY_FILE}: {exc}") from exc
        return cls(data, include)

    def spec(self, source_id: str) -> SourcePolicy | None:
        return self.data.sources.get(source_id)

    def off_reason(self, source_id: str) -> str | None:
        """'personal' / 'robots' / 'refused' / 'wartime' when the source is off on this install, else None."""
        spec = self.spec(source_id)
        if spec is None or spec.off is None:
            return None
        if spec.off == "personal" and self.include_personal:
            return None
        return spec.off

    def is_off(self, source_id: str) -> bool:
        return self.off_reason(source_id) is not None

    def rules(self, source_id: str) -> SourceRules | None:
        """Masking rules in force for a source (none on a private install with personal data on)."""
        if self.include_personal:
            return None
        return self._rules.get(source_id)

    @cached_property
    def off_ids(self) -> frozenset[str]:
        return frozenset(sid for sid in self.data.sources if self.is_off(sid))

    @cached_property
    def masked_ids(self) -> frozenset[str]:
        return frozenset(sid for sid in self._rules if not self.is_off(sid) and self.rules(sid))

    def mask(self, source_id: str, record: Any) -> Any:
        rules = self.rules(source_id)
        return rules.mask(record) if rules else record

    def licence(self, source_id: str, licence_text: str, host: str) -> LicenceClass:
        """Per-source decision, then the host (exact, or a '.suffix' entry), then the licence text."""
        spec = self.spec(source_id)
        if spec and spec.licence:
            return spec.licence
        hosts = self.data.hosts
        if host in hosts:
            return hosts[host]
        for suffix, licence in hosts.items():
            if suffix.startswith(".") and host.endswith(suffix):
                return licence
        for pattern, licence in self._licence_rules:
            if pattern.search(licence_text or ""):
                return licence
        return DEFAULT_LICENCE

    def verdict(self, source_id: str, licence_text: str = "", host: str = "") -> Verdict:
        spec = self.spec(source_id)
        off = self.off_reason(source_id)
        licence = self.licence(source_id, licence_text, host)
        return Verdict(
            shown=off is None,
            off=off,
            reason=spec.reason if spec and off else None,
            licence=licence,
            redistribution=REDISTRIBUTION[licence],
            masks=self.rules(source_id) is not None,
        )

    def unknown_ids(self, known: set[str]) -> list[str]:
        return sorted(set(self.data.sources) - known)
