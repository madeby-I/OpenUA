"""SQL expressions that blank a source's hidden fields, for the policy views in ``policy_sql``.

Every hidden path of a column is first merged into one tree, then the tree is turned into a single
expression built from the plain column reference. Wrapping one rule's output in the next would repeat
the whole expression at every step and grow exponentially with the number of rules.

Typed tables keep their column types: ``struct_update`` blanks a field inside a struct and
``list_transform`` walks lists. A JSON-typed column (a degraded typed table) is edited with one
``json_merge_patch`` per level. The raw ``records`` JSON is masked in Python instead (public_records).
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

import duckdb

from .policy import SourceRules, flat_keys

PLAIN_KEY = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")


def sql_literal(value: str) -> str:
    return "'" + value.replace("'", "''") + "'"


def quote_ident(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'


def json_path(parts: list[str]) -> str:
    return "$." + ".".join(p if PLAIN_KEY.match(p) else '"' + p.replace('"', '\\"') + '"' for p in parts)


def kind_of(dtype: Any) -> str:
    return str(getattr(dtype, "id", "")).lower()


def children(dtype: Any) -> list[tuple[str, Any]]:
    try:
        return list(dtype.children)
    except (duckdb.InvalidInputException, AttributeError):
        return []


def null_of(dtype: Any) -> str:
    return f"CAST(NULL AS {dtype})"


def matches(expr: str, patterns: list[str]) -> str:
    return " OR ".join(f"regexp_full_match(CAST({expr} AS VARCHAR), {sql_literal(p)})" for p in patterns)


@dataclass
class Node:
    """What to blank at one place in a value: all of it, matching values, fields inside, list items."""

    blank: bool = False
    patterns: list[str] = field(default_factory=list)
    fields: dict[str, Node] = field(default_factory=dict)
    items: Node | None = None

    def add(self, steps: list[tuple[str, bool]], pattern: str | None) -> None:
        node = self
        for key, is_list in steps:
            node = node.fields.setdefault(key, Node())
            if is_list:
                node.items = node.items or Node()
                node = node.items
        node.mark(pattern)

    def mark(self, pattern: str | None) -> None:
        if pattern is None:
            self.blank = True
        elif pattern not in self.patterns:
            self.patterns.append(pattern)


# ---------------------------------------------------------------------- typed columns
def typed_expr(expr: str, dtype: Any, node: Node, depth: int = 0) -> str:
    if node.blank:
        return null_of(dtype)
    kind = kind_of(dtype)
    if kind == "json":
        out = json_expr(expr, node, depth)
    elif kind == "struct" and node.fields:
        types = dict(children(dtype))
        updates = [
            f"{quote_ident(key)} := {typed_expr(f'{expr}.{quote_ident(key)}', types[key], sub, depth + 1)}"
            for key, sub in node.fields.items()
            if key in types
        ]
        out = f"struct_update({expr}, {', '.join(updates)})" if updates else expr
    elif kind == "list" and node.items is not None:
        var = f"x{depth}"
        out = f"list_transform({expr}, lambda {var}: {typed_expr(var, children(dtype)[0][1], node.items, depth + 1)})"
    else:
        out = expr
    if node.patterns:
        return f"CASE WHEN {matches(expr, node.patterns)} THEN {null_of(dtype)} ELSE {out} END"
    return out


def column_trees(columns: dict[str, Any], hide: list[tuple[list[tuple[str, bool]], Any]]) -> dict[str, Node]:
    """One tree per column, flattened keys ('a.b.c' kept as one column) included."""
    trees: dict[str, Node] = {}

    def tree(name: str) -> Node:
        return trees.setdefault(name, Node())

    for steps, compiled in hide:
        pattern = compiled.pattern if compiled is not None else None
        key, rest = flat_keys(steps)
        through_list = steps[len(key.split(".")) - 1][1]
        flattened = "." in key
        if flattened and through_list and key in columns:  # 'a.b[]' kept as the column 'a.b'
            node = tree(key)
            node.items = node.items or Node()
            node.items.add(rest, pattern)
        if not through_list:
            for name in columns:
                if name.startswith(key + ".") or (flattened and name == key):
                    tree(name).mark(pattern)
        head, head_is_list = steps[0]
        if head in columns:
            node = tree(head)
            if head_is_list:
                node.items = node.items or Node()
                node = node.items
            node.add(steps[1:], pattern)
        elif "data" in columns and kind_of(columns["data"]) == "json":  # a degraded, JSON-only typed table
            tree("data").add(steps, pattern)
    return trees


# ---------------------------------------------------------------------- JSON values
def json_expr(expr: str, node: Node, depth: int = 0) -> str:
    """``expr`` (JSON) with the tree applied, in one ``json_merge_patch`` per object level: a null in the
    patch deletes a key, so many removals cost one copy of the document instead of one copy each.
    Lists are rebuilt item by item with ``list_transform`` (a patch replaces an array whole)."""
    if node.blank:
        return "NULL"
    if node.items is not None:
        var = f"j{depth}"
        inner = json_expr(var, node.items, depth + 1)
        return (f"CASE WHEN json_type({expr}) = 'ARRAY' THEN to_json(list_transform(CAST({expr} AS JSON[]), "
                f"lambda {var}: {inner})) ELSE {expr} END")
    if node.patterns and not node.fields:  # a scalar item of a list
        value = f"json_extract_string({expr}, '$')"
        return f"CASE WHEN {_any_match(value, node.patterns)} THEN NULL ELSE {expr} END"
    entries = [f"{sql_literal(key)}, {_patch_value(expr, key, sub, depth)}" for key, sub in node.fields.items()]
    return f"json_merge_patch({expr}, json_object({', '.join(entries)}))" if entries else expr


def _any_match(value: str, patterns: list[str]) -> str:
    return " OR ".join(f"COALESCE(regexp_full_match({value}, {sql_literal(p)}), FALSE)" for p in patterns)


def _patch_value(expr: str, key: str, sub: Node, depth: int) -> str:
    """The patch entry for one key: null deletes it, the current value keeps it, a nested patch edits it."""
    path = sql_literal(json_path([key]))
    current = f"json_extract({expr}, {path})"
    if sub.blank:
        return "NULL"
    if sub.items is not None:
        return json_expr(current, sub, depth + 1)
    value = current
    if sub.fields:
        nested = ", ".join(f"{sql_literal(k)}, {_patch_value(current, k, s, depth + 1)}" for k, s in sub.fields.items())
        # only patch inside an object: a nested patch on a missing key would create an empty object
        value = f"CASE WHEN json_type({current}) = 'OBJECT' THEN json_object({nested}) ELSE {current} END"
    if sub.patterns:
        value = f"CASE WHEN {_any_match(f'json_extract_string({expr}, {path})', sub.patterns)} THEN NULL ELSE {value} END"
    return value


def json_value(expr: str, path: str) -> str:
    """A dotted path read from JSON: the literal key 'a.b' when present, else walking a -> b."""
    literal = f"json_extract_string({expr}, {sql_literal(json_path([path]))})"
    if "." not in path:
        return literal
    return f"COALESCE({literal}, json_extract_string({expr}, {sql_literal(json_path(path.split('.')))}))"


# ---------------------------------------------------------------------- people's rows
def not_company(expr: str, pattern: str) -> str:
    """A filled name that does not look like a company (NULL-safe: no name is not a person)."""
    return f"COALESCE(trim({expr}) <> '' AND NOT regexp_full_match({expr}, {sql_literal(pattern)}), FALSE)"


def typed_value(columns: dict[str, Any], path: str) -> str | None:
    """SQL for a dotted path inside a typed table, or None when the table has no such field."""
    if path in columns:  # a flattened source keeps 'entity.id' as one column
        return f"CAST({quote_ident(path)} AS VARCHAR)"
    head, *rest = path.split(".")
    if head not in columns:
        if "data" in columns and kind_of(columns["data"]) == "json":
            return json_value("data", path)
        return None
    dtype, expr = columns[head], quote_ident(head)
    for depth, part in enumerate(rest):
        if kind_of(dtype) == "json":
            return f"json_extract_string({expr}, {sql_literal(json_path(rest[depth:]))})"
        types = dict(children(dtype))
        if kind_of(dtype) != "struct" or part not in types:
            return None
        expr, dtype = f"{expr}.{quote_ident(part)}", types[part]
    return f"CAST({expr} AS VARCHAR)"


def typed_person(columns: dict[str, Any], rules: SourceRules) -> str:
    """True for a person's row. A rule field missing from the table counts as a match: blank, not leak."""
    parts = []
    for path, pattern in rules.when:
        expr = typed_value(columns, path)
        if expr is None:
            return "TRUE"
        parts.append(f"COALESCE(regexp_full_match({expr}, {sql_literal(pattern.pattern)}), FALSE)")
    for path, pattern in rules.when_not:
        expr = typed_value(columns, path)
        if expr is None:
            return "TRUE"
        parts.append(not_company(expr, pattern.pattern))
    return "(" + " OR ".join(parts) + ")" if parts else "FALSE"


def covers(column: str, steps: list[tuple[str, bool]]) -> bool:
    """Whether hiding ``steps`` for a person blanks this column (the column, one it lies in, or a flattened part)."""
    joined = ".".join(key for key, _ in steps)
    return column == joined or column.startswith(joined + ".") or column == steps[0][0]
