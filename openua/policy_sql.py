"""The data policy inside DuckDB: a guarded, policy-aware connection for every read query.

Each reading connection gets TEMP views that shadow the real tables of the same name (DuckDB resolves
an unqualified name, or ``main.x``, to the temp view first):

* ``records`` without the rows of off sources, with hidden fields blanked;
* ``t_<source>`` of an off source: same columns, no rows (a count on a page says 0, nothing leaks);
* ``t_<source>`` of a masked source: hidden fields set to NULL and people's rows blanked, with the
  column types unchanged so curated SQL keeps working.

``check_sql`` then refuses what could step around the views: anything DuckDB cannot serialize to a tree, a
catalog-qualified or internal table (``lake.main.records``, ``records_public``), reading files (``read_json``,
``FROM 'x.csv'``), and every function that is not on the allowlist in ``sql_functions``.

The SQL for the masking itself is built in ``mask_sql``.
"""

from __future__ import annotations

import json
import re
from typing import Any

import duckdb

from .mask_sql import (
    column_trees,
    covers,
    null_of,
    quote_ident,
    sql_literal,
    typed_expr,
    typed_person,
)
from .policy import Policy, SourceRules
from .sql_functions import ALLOWED_FUNCTIONS

TABLE_FUNCTIONS = frozenset({
    "range", "generate_series", "unnest", "json_each", "json_tree", "duckdb_tables", "duckdb_columns",
    "duckdb_views", "duckdb_schemas", "duckdb_types", "duckdb_functions", "duckdb_keywords",
    "duckdb_constraints", "pragma_table_info", "pragma_show",
})
# The lake's own bookkeeping: masked copies, and error texts. source_state is shadowed by a view (pages date
# themselves with it) that leaves out its error texts and file paths.
INTERNAL_TABLES = frozenset({"records_public", "records_public_state", "fetch_log", "source_checks"})
# DuckDB's own views that report settings, file paths or what others ran.
SYSTEM_DENIED = frozenset(
    {"pg_settings", "duckdb_databases", "pragma_database_list", "pg_database", "duckdb_logs", "pg_prepared_statements"}
)
STATE_COLUMNS = (
    "source_id, last_fetch_at, last_success_at, last_status, last_count, total_records, consecutive_failures, "
    "next_due_at, typed_table"
)
# Temp macros shadow the built-ins for visitors' queries: one value may not pass this many characters or items.
MAX_VALUE_LENGTH = 100_000
_TOO_LONG = f"error('a value longer than {MAX_VALUE_LENGTH} is not allowed here')"
def _capped(too_big: str, call: str) -> str:
    """``call`` with ``{n}`` replaced by 0 when too big: DuckDB computes constant branches ahead of the CASE, so
    the real function must never be handed the large number at all."""
    bounded = call.replace("{n}", f"CASE WHEN {too_big} THEN 0 ELSE n END")
    return f"CASE WHEN {too_big} THEN {_TOO_LONG} ELSE {bounded} END"


def _range_macro(name: str) -> str:
    # range() as a value builds the whole list at once (FROM range() is a different thing and streams)
    two, three = f"n - a > {MAX_VALUE_LENGTH}", f"(n - a) // nullif(c, 0) > {MAX_VALUE_LENGTH}"
    return (
        f"CREATE OR REPLACE TEMP MACRO {name}(n) AS {_capped(f'n > {MAX_VALUE_LENGTH}', f'system.main.{name}({{n}})')}, "
        f"(a, n) AS {_capped(two, f'system.main.{name}(a, CASE WHEN {two} THEN a ELSE n END)')}, "
        f"(a, n, c) AS {_capped(three, f'system.main.{name}(a, CASE WHEN {three} THEN a ELSE n END, c)')}"
    )


CAP_MACROS = (
    _range_macro("range"),
    _range_macro("generate_series"),
    "CREATE OR REPLACE TEMP MACRO repeat(s, n) AS "
    + _capped(f"len(s)::HUGEINT * n > {MAX_VALUE_LENGTH}", "system.main.repeat(s, {n})"),
    *(
        f"CREATE OR REPLACE TEMP MACRO {pad}(s, n, c) AS "
        + _capped(f"n > {MAX_VALUE_LENGTH}", f"system.main.{pad}(s, ({{n}})::INTEGER, c)")
        for pad in ("lpad", "rpad")
    ),
)
# A width or precision of four digits or more, or one taken from an argument.
WIDE = {
    "printf": re.compile(r"%(?:\d+\$)?[-+ #0',]*(?:\*|\d{4,}|\d*\.(?:\*|\d{4,}))"),
    "format": re.compile(r":[^{}]*(?:\{|\d{4,})"),
}
SHOW_LISTS = frozenset({'"tables"', "__show_tables_expanded"})  # SHOW TABLES, SHOW ALL TABLES
SCHEMAS = frozenset({"", "main", "information_schema", "pg_catalog"})
FILE_CHARS = set("./\\:*?")


class PolicyViolation(ValueError):
    """The SQL reaches past the policy-aware views."""


# ---------------------------------------------------------------------- the guard
def _walk(node: Any, found: list[dict[str, Any]]) -> list[dict[str, Any]]:
    if isinstance(node, dict):
        kind = node.get("type")  # not always a string: a SAMPLE clause carries a nested "type"
        if kind == "TABLE_FUNCTION":
            # its own call is judged as a table function; only what is inside it is judged as ordinary SQL
            found.append(node)
            call = node.get("function") or {}
            for value in [v for k, v in node.items() if k != "function"] + list(call.values()):
                _walk(value, found)
            return found
        if (isinstance(kind, str) and kind in {"BASE_TABLE", "SHOW_REF"}) or node.get("class") in {
            "FUNCTION", "WINDOW"
        }:
            found.append(node)
        for value in node.values():
            _walk(value, found)
    elif isinstance(node, list):
        for value in node:
            _walk(value, found)
    return found


def _check_table(node: dict[str, Any]) -> None:
    name = node.get("table_name") or ""
    if node.get("catalog_name") or (node.get("schema_name") or "") not in SCHEMAS:
        raise PolicyViolation("name tables without a database or schema prefix (just t_… or records)")
    if FILE_CHARS & set(name):
        raise PolicyViolation("reading files is not allowed; query the tables instead")
    if name.lower() in INTERNAL_TABLES | SYSTEM_DENIED:
        raise PolicyViolation(f"{name} is internal; query records or the t_… tables")


def _check_node(node: dict[str, Any]) -> None:
    kind = node.get("type")
    if kind == "BASE_TABLE":
        _check_table(node)
    elif kind == "SHOW_REF":
        if node.get("show_type") != "SHOW_SPECIAL":
            _check_table(node)
        elif node.get("table_name") not in SHOW_LISTS:
            raise PolicyViolation("only SHOW TABLES and SHOW ALL TABLES are supported")
    elif kind == "TABLE_FUNCTION":
        name = ((node.get("function") or {}).get("function_name") or "").lower()
        if name not in TABLE_FUNCTIONS:
            raise PolicyViolation(f"table function {name}() is not allowed; query the tables instead")
    else:
        name = (node.get("function_name") or "").lower()
        allowed = name in ALLOWED_FUNCTIONS or (not name and node.get("class") == "WINDOW")
        if not allowed or node.get("catalog") or node.get("schema"):
            raise PolicyViolation(f"function {name}() is not allowed here")
        if name in WIDE:
            _check_format(name, node.get("arguments") or [])


def _written_out(node: dict[str, Any]) -> list[str | None]:
    """The strings an expression can be, when it is a literal or a CASE of literals; None where it is not."""
    if node.get("class") == "CONSTANT":
        return [(node.get("literal") or {}).get("text")]
    if node.get("class") == "CASE":
        branches = [check.get("then_expr") or {} for check in node.get("case_checks") or []]
        return [text for branch in [*branches, node.get("else_expr") or {}] for text in _written_out(branch)]
    return [None]


def _check_format(name: str, arguments: list[dict[str, Any]]) -> None:
    first = (arguments[0].get("expression") or {}) if arguments else {}
    if any(text is None or WIDE[name].search(text) for text in _written_out(first)):
        raise PolicyViolation(f"{name}() needs a written-out format with widths under 1000")


def check_sql(cursor: duckdb.DuckDBPyConnection, sql: str) -> None:
    """Raise PolicyViolation unless ``sql`` is a SELECT that only reads through the policy-aware views."""
    tree = json.loads(cursor.execute("SELECT json_serialize_sql(?)", [sql]).fetchone()[0])
    if tree.get("error"):  # fail closed: what cannot be inspected is not run
        raise PolicyViolation("only plain SELECT queries are supported here (PIVOT: use GROUP BY)")
    for node in _walk(tree, []):
        _check_node(node)


# ---------------------------------------------------------------------- the views
def masked_select(table_ref: str, columns: dict[str, Any], rules: SourceRules) -> str:
    rules = rules.aligned(columns)
    replaced = {name: typed_expr(quote_ident(name), columns[name], tree) for name, tree in column_trees(columns, rules.hide).items()}
    if rules.has_people:
        condition = typed_person(columns, rules)
        if rules.keep is not None:
            blanked = [name for name in columns if name not in set(rules.keep) | {"_fetched_at"}]
        else:
            blanked = [name for name in columns if any(covers(name, steps) for steps in rules.person_hide)]
        for name in blanked:
            current = replaced.get(name, quote_ident(name))
            replaced[name] = f"CASE WHEN {condition} THEN {null_of(columns[name])} ELSE {current} END"
    if not replaced:
        return f"SELECT * FROM {table_ref}"
    items = ", ".join(f"{expr} AS {quote_ident(name)}" for name, expr in replaced.items())
    return f"SELECT * REPLACE ({items}) FROM {table_ref}"


def records_view(policy: Policy, database: str) -> str:
    """Rows of shown sources as stored; rows of masked sources from ``records_public`` (see
    public_records), and only while its copy was built with the source's current rules."""
    from .public_records import fingerprint

    base = f"{quote_ident(database)}.main.records"
    public = f"{quote_ident(database)}.main.records_public"
    state = f"{quote_ident(database)}.main.records_public_state"
    columns = "source_id, record_key, first_seen, last_seen, fetched_at"
    hidden = sorted(policy.off_ids | policy.masked_ids)
    where = " WHERE source_id NOT IN (" + ", ".join(sql_literal(s) for s in hidden) + ")" if hidden else ""
    view = f"CREATE OR REPLACE TEMP VIEW records AS SELECT {columns}, data FROM {base}{where}"
    if policy.masked_ids:
        current = ", ".join(f"({sql_literal(sid)}, {sql_literal(fingerprint(policy, sid))})" for sid in sorted(policy.masked_ids))
        view += (
            f" UNION ALL SELECT r.source_id, r.record_key, r.first_seen, r.last_seen, r.fetched_at, p.data FROM {base} r"
            f" JOIN {public} p USING (source_id, record_key)"
            f" JOIN {state} s ON s.source_id = r.source_id"
            f" JOIN (VALUES {current}) AS f(source_id, fingerprint) ON f.source_id = r.source_id AND f.fingerprint = s.fingerprint"
        )
    return view


def typed_table(source_id: str) -> str:
    return "t_" + source_id.replace("-", "_")


def shadow_statements(
    cursor: duckdb.DuckDBPyConnection, policy: Policy, database: str, tables: set[str]
) -> list[tuple[str, str]]:
    """(table, CREATE TEMP VIEW statement) pairs that make ``cursor`` read through the policy."""
    views: list[tuple[str, str]] = []
    for source_id in sorted(policy.off_ids | policy.masked_ids):
        table = typed_table(source_id)
        if table not in tables:
            continue
        ref = f"{quote_ident(database)}.main.{quote_ident(table)}"
        if source_id in policy.off_ids:
            body = f"SELECT * FROM {ref} WHERE FALSE"
        else:
            description = cursor.execute(f"SELECT * FROM {ref} LIMIT 0").description or []
            columns = {name: dtype for name, dtype, *_ in description}
            body = masked_select(ref, columns, policy.rules(source_id))  # type: ignore[arg-type]
        views.append((table, f"CREATE OR REPLACE TEMP VIEW {quote_ident(table)} AS {body}"))
    state = f"{quote_ident(database)}.main.source_state"
    views.append(("source_state", f"CREATE OR REPLACE TEMP VIEW source_state AS SELECT {STATE_COLUMNS} FROM {state}"))
    return [("records", records_view(policy, database)), *views]
