"""The data lake: DuckDB for queries, gzip'd JSON-lines snapshots as the raw archive.

Two layers per source:

* ``records`` — one row per (source, record key) with first/last seen timestamps and the
  latest JSON body. This is the *current state* plus history of when things appeared.
* ``t_<source>`` — a typed table rebuilt from the latest snapshot with DuckDB's JSON
  auto-detection, so SQL users get real columns instead of JSON extraction.

Every fetch also lands as ``data/snapshots/<source>/<timestamp>.jsonl.gz`` — the
append-only lake you can reprocess later.
"""

from __future__ import annotations

import contextlib
import datetime as dt
import decimal
import gzip
import hashlib
import logging
import os
import re
import threading
import time
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import duckdb
import orjson

from . import policy_search, public_records
from .catalog import Source
from .copy_check import clone
from .folding import Folding
from .policy import Policy
from .policy_sql import CAP_MACROS, PolicyViolation, check_sql, shadow_statements
from .redact import redact

log = logging.getLogger("openua.lake")

MAX_JSON_OBJECT_BYTES = 64 * 1024 * 1024
QUERY_TIMEOUT_SECONDS = 30.0  # no read of the lake lasts longer
ASK_AGAIN_SECONDS = 0.2
CLOSE_WAIT_SECONDS = 10.0  # how long close() keeps stopping the reads that still run
DEFAULT_SNAPSHOT_KEEP = 60
LATEST_MARKER = "LATEST"  # the snapshot whose rows are stored
PENDING_MARKER = "PENDING"  # the one being stored: a pull that failed half-way is not taken for the latest
TOUCH_EVERY = dt.timedelta(days=1)
RECENT_SNAPSHOTS = 8  # kept whatever their age; older ones thin out to one a day

SCHEMA = """
CREATE TABLE IF NOT EXISTS records (
    source_id   VARCHAR NOT NULL,
    record_key  VARCHAR NOT NULL,
    first_seen  TIMESTAMP NOT NULL,
    last_seen   TIMESTAMP NOT NULL,
    fetched_at  TIMESTAMP NOT NULL,
    data        JSON NOT NULL,
    PRIMARY KEY (source_id, record_key)
);
CREATE SEQUENCE IF NOT EXISTS fetch_log_seq;
CREATE TABLE IF NOT EXISTS fetch_log (
    id           BIGINT PRIMARY KEY DEFAULT nextval('fetch_log_seq'),
    source_id    VARCHAR NOT NULL,
    started_at   TIMESTAMP NOT NULL,
    finished_at  TIMESTAMP NOT NULL,
    status       VARCHAR NOT NULL,
    records      INTEGER DEFAULT 0,
    new_records  INTEGER DEFAULT 0,
    bytes        BIGINT DEFAULT 0,
    error        VARCHAR
);
CREATE TABLE IF NOT EXISTS source_state (
    source_id            VARCHAR PRIMARY KEY,
    last_fetch_at        TIMESTAMP,
    last_success_at      TIMESTAMP,
    last_status          VARCHAR,
    last_error           VARCHAR,
    last_count           INTEGER,
    total_records        BIGINT DEFAULT 0,
    consecutive_failures INTEGER DEFAULT 0,
    next_due_at          TIMESTAMP,
    typed_table          VARCHAR,
    last_snapshot        VARCHAR,
    recipe_hash          VARCHAR
);
ALTER TABLE source_state ADD COLUMN IF NOT EXISTS recipe_hash VARCHAR;
CREATE TABLE IF NOT EXISTS source_checks (
    source_id VARCHAR PRIMARY KEY,
    memo      VARCHAR NOT NULL
);
"""

WRAPPABLE_PREFIX = re.compile(r"^\s*(select|with|from|values|\()", re.IGNORECASE)
# Plain EXPLAIN of a query: no ANALYZE (it runs the query and reports row counts) and no options.
PLAIN_EXPLAIN = re.compile(r"\Aexplain\s+(?=(?:select|with|from|values)\b)", re.IGNORECASE)
NOTHING = "SELECT 1 WHERE false"
NOT_READ = "only read queries are allowed (SELECT, WITH, DESCRIBE, SHOW, SUMMARIZE, EXPLAIN SELECT)"
DEFAULT_TEMP_LIMIT = "10GB"
MAX_DEFAULT_MEMORY = 8 * 1024**3


class QueryRejected(ValueError):
    """The SQL was refused by the read-only guard."""


class QueryTimeout(RuntimeError):
    """The SQL ran longer than the allowed budget and was interrupted."""


class QueryFailed(ValueError):
    """DuckDB rejected the SQL (syntax, unknown table/column, type error)."""


POLICY_REJECTED = "this query reaches past the data policy"


@dataclass
class IngestResult:
    source_id: str
    fetched_at: dt.datetime
    total: int
    new: int
    updated: int
    snapshot: Path | None
    typed_table: str | None
    typed_error: str | None = None
    unchanged: bool = False


def utcnow() -> dt.datetime:
    return dt.datetime.now(dt.UTC).replace(tzinfo=None)


def sql_literal(value: str) -> str:
    return "'" + value.replace("'", "''") + "'"


def _value(con: duckdb.DuckDBPyConnection, sql: str, params: list[Any] | None = None) -> Any:
    """The one value of a query. Not fetchone(): the row it leaves unread keeps the read open (see Lake._reading)."""
    return con.execute(sql, params or []).fetchall()[0][0]


@contextlib.contextmanager
def _limited(cursor: duckdb.DuckDBPyConnection, seconds: float) -> Iterator[None]:
    """Stops whatever runs on ``cursor`` after ``seconds``: every read ends, so the log can always be folded.
    It asks again until the work is over, because one request only stops the statement running at that moment."""
    done = threading.Event()

    def watch() -> None:
        wait = seconds
        while not done.wait(wait):
            cursor.interrupt()
            wait = ASK_AGAIN_SECONDS

    watcher = threading.Thread(target=watch, daemon=True, name="openua-read-limit")
    watcher.start()
    try:
        yield
    except duckdb.InterruptException as exc:
        raise QueryTimeout(f"query exceeded {seconds:.0f}s and was cancelled") from exc
    finally:
        done.set()
        watcher.join()  # so a late request cannot reach the next read on this connection


def quote_ident(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'


def _json_path(field: str) -> str:
    """Build a JSONPath for a possibly nested field name."""
    parts = []
    for segment in field.split("."):
        if re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", segment):
            parts.append(segment)
        else:
            parts.append('"' + segment.replace('"', '\\"') + '"')
    return "$." + ".".join(parts)


def build_key_expr(key_fields: list[str]) -> str:
    """SQL expression computing the record key from the ``data`` JSON column."""
    if not key_fields:
        return "md5(data::VARCHAR)"
    parts = ", ".join(f"json_extract_string(data, {sql_literal(_json_path(f))})" for f in key_fields)
    return f"COALESCE(NULLIF(concat_ws('|', {parts}), ''), md5(data::VARCHAR))"


def _one_statement(sql: str, cursor: duckdb.DuckDBPyConnection) -> tuple[str, str]:
    """(statement type, statement text) by DuckDB's own parser, so nothing hides in a string or a comment."""
    try:
        statements = cursor.extract_statements(sql)
    except duckdb.Error as exc:  # what DuckDB cannot parse is never run
        raise QueryRejected(f"{type(exc).__name__}: {str(exc).strip()}") from exc
    if len(statements) != 1:
        raise QueryRejected("only a single statement is allowed" if statements else "empty query")
    return statements[0].type.name, statements[0].query.strip().rstrip("; \t\r\n")


def split_read_only(sql: str, cursor: duckdb.DuckDBPyConnection) -> tuple[str, str]:
    """("" or "EXPLAIN ", the one SELECT), or QueryRejected."""
    if not sql.strip():
        raise QueryRejected("empty query")
    kind, text = _one_statement(sql, cursor)
    prefix = ""
    if kind == "EXPLAIN":
        match = PLAIN_EXPLAIN.match(text)
        if not match:
            raise QueryRejected(f"{POLICY_REJECTED}: {NOT_READ}")
        prefix, (kind, text) = "EXPLAIN ", _one_statement(text[match.end():], cursor)
    if kind == "MULTI":  # PIVOT expands to several statements
        raise QueryRejected(f"{POLICY_REJECTED}: only SELECT queries are supported here (PIVOT: use GROUP BY)")
    if kind != "SELECT":
        raise QueryRejected(NOT_READ)
    return prefix, text


def validate_read_only(sql: str) -> str:
    """The statement as it may run, or QueryRejected."""
    con = duckdb.connect()
    try:
        return "".join(split_read_only(sql, con))
    finally:
        con.close()


def _plain(value: Any) -> Any:
    """Convert DuckDB values into JSON-friendly Python values."""
    if isinstance(value, (dt.datetime, dt.date, dt.time)):
        return value.isoformat()
    if isinstance(value, dt.timedelta):
        return value.total_seconds()
    if isinstance(value, decimal.Decimal):
        return float(value)
    if isinstance(value, (bytes, bytearray)):
        return f"<{len(value)} bytes>"
    if isinstance(value, dict):
        return {str(k): _plain(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_plain(v) for v in value]
    return value


MEMORY_LIMIT_RE = re.compile(r"^\d+(\.\d+)?\s*(KB|MB|GB|TB|KiB|MiB|GiB|TiB)$", re.I)


class Lake:
    """The DuckDB file plus the archive. Every read (records, search, SQL) goes through the data policy."""

    def __init__(
        self, db_path: Path, snapshots_dir: Path, snapshot_keep: int = DEFAULT_SNAPSHOT_KEEP, policy: Policy | None = None
    ) -> None:
        self.db_path = Path(db_path).resolve()
        self.snapshots_dir = Path(snapshots_dir).resolve()
        self.snapshot_keep = snapshot_keep
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.snapshots_dir.mkdir(parents=True, exist_ok=True)
        self._con = duckdb.connect(str(self.db_path))
        # Fence DuckDB into OpenUA's own directories. Read-only SQL can otherwise call read_text(),
        # read_csv(), glob() or http reads on arbitrary paths — a local file leak through /api/query,
        # MCP query_sql, or a prompt-injected copilot. Cannot be re-enabled while the database runs.
        allowed = sorted({f"{self.snapshots_dir}/", f"{self.db_path.parent}/"})
        self._con.execute("SET allowed_directories = ?", [allowed])
        self._con.execute("SET enable_external_access = false")
        try:
            self._apply_resource_limits()
            # Nothing after this line can change a setting, whatever SQL gets through.
            self._con.execute("SET python_enable_replacements = false")
            self._con.execute("SET autoinstall_known_extensions = false")
            self._con.execute("SET autoload_known_extensions = false")
            self._con.execute("SET lock_configuration = true")
        except ValueError:
            self._con.close()
            raise
        self._write_lock = threading.RLock()
        self._running: set[duckdb.DuckDBPyConnection] = set()  # cursors with a read on them, for close()
        self._running_lock = threading.Lock()
        self.longest_read = QUERY_TIMEOUT_SECONDS
        self._folding = Folding(self._con, self.db_path.with_name(self.db_path.name + ".wal"), self.longest_read)
        for statement in (SCHEMA + public_records.SCHEMA).split(";"):
            if statement.strip():
                self._con.execute(statement)
        self.policy = policy or Policy()
        self._database = _value(self._con, "SELECT current_database()")
        self._generation = 0  # bumped when the policy or a policy-affected table changes
        self._local = threading.local()

    # ------------------------------------------------------------------ the policy-aware reader
    def set_policy(self, policy: Policy) -> None:
        """Takes effect at once; masked raw JSON for SQL catches up in ``refresh_public`` (until then it is not shown)."""
        self.policy = policy
        self._generation += 1

    def refresh_public(self) -> dict[str, Any]:
        """Bring ``records_public`` in line with the policy, one source at a time (see public_records)."""
        with self._writing():
            build, drop = public_records.stale(self._con, self.policy)
            for source_id in drop:
                public_records.forget(self._con, source_id)
        rows = 0
        rebuilt: list[str] = []
        failed: list[str] = []
        for source_id in build:
            try:
                with self._writing():  # per source, so pulls are not held up for the whole rebuild
                    rows += public_records.rebuild(self._con, self.policy, source_id, self._raw("records"), self._scratch)
            except duckdb.FatalException:  # nothing works any more: see lake_watch
                raise
            except Exception as exc:  # noqa: BLE001 - one source must not keep the others hidden
                log.error("data policy: the masked copy of %s failed; its raw records stay hidden until its next pull: %s", source_id, exc)
                failed.append(source_id)
            else:
                rebuilt.append(source_id)
        if rebuilt:
            log.info("data policy: masked copy rebuilt for %d sources (%d rows)", len(rebuilt), rows)
        return {"rebuilt": rebuilt, "failed": failed, "dropped": drop, "rows": rows}

    @property
    def _scratch(self) -> Path:
        return self.db_path.parent / "tmp"

    def _reader(self) -> duckdb.DuckDBPyConnection:
        """This thread's reading connection, whose temp views apply the policy (see policy_sql)."""
        local = self._local
        cursor = getattr(local, "cursor", None)
        if cursor is not None and local.generation == self._generation:
            return cursor
        generation = self._generation
        if cursor is None:
            cursor = local.cursor = self._con.cursor()
        tables = set(self.tables(cursor))
        for table, statement in shadow_statements(cursor, self.policy, self._database, tables):
            try:
                cursor.execute(statement)
            except duckdb.Error as exc:
                # A view that cannot be built must not fall back to the raw table: show nothing instead.
                log.warning("policy view for %s failed, serving it empty: %s", table, exc)
                cursor.execute(f"CREATE OR REPLACE TEMP VIEW {quote_ident(table)} AS SELECT * FROM {self._raw(table)} WHERE FALSE")
        for statement in CAP_MACROS:
            cursor.execute(statement)
        local.generation = generation
        return cursor

    @contextlib.contextmanager
    def _reading(self, timeout: float | None = None) -> Iterator[duckdb.DuckDBPyConnection]:
        """This thread's reader, with its read ended on the way out, however far the result was read.

        A result with a row left keeps its transaction open for as long as the thread sits idle. Until it ends,
        DuckDB cannot fold its write-ahead log into the lake file or drop old row versions, and everything slows down.
        """
        with self._folding.reading():
            cursor = self._reader()
            try:
                with self._limited(cursor, timeout or self.longest_read):
                    yield cursor
            finally:
                try:
                    cursor.execute(NOTHING).fetchall()  # not close(): the connection holds the policy's views
                except duckdb.Error as exc:
                    log.debug("a read could not be ended, its thread may keep the log from being folded: %s", exc)

    @contextlib.contextmanager
    def _cursor(self) -> Iterator[duckdb.DuckDBPyConnection]:
        """A connection for one internal read, without the policy's views."""
        with self._folding.reading():
            cursor = self._con.cursor()
            try:
                with self._limited(cursor, self.longest_read):
                    yield cursor
            finally:
                cursor.close()

    @contextlib.contextmanager
    def _limited(self, cursor: duckdb.DuckDBPyConnection, seconds: float) -> Iterator[None]:
        """A read with its time limit, known to close() while it runs."""
        with self._running_lock:
            self._running.add(cursor)
        try:
            with _limited(cursor, seconds):
                yield
        except QueryTimeout as exc:
            if self._folding.shut:
                raise duckdb.ConnectionException("the lake was closed while this read ran") from exc
            raise
        finally:
            with self._running_lock:
                self._running.discard(cursor)

    @contextlib.contextmanager
    def _writing(self) -> Iterator[None]:
        """Around every write: one at a time. It ends with a look at the log (see folding). Do not nest it."""
        with self._write_lock:
            yield
            self._folding.after_write()

    def _apply_resource_limits(self) -> None:
        """Caps, so one query cannot take the whole machine: OPENUA_DUCKDB_MEMORY (default: half the RAM, at
        most 8 GB), OPENUA_DUCKDB_THREADS (default: all cores but one), OPENUA_DUCKDB_TEMP (default 10 GB)."""
        memory = os.environ.get("OPENUA_DUCKDB_MEMORY", "").strip()
        if memory and not MEMORY_LIMIT_RE.match(memory):
            raise ValueError(f"OPENUA_DUCKDB_MEMORY must look like '2GB' or '512MB', got {memory!r}")
        temp = os.environ.get("OPENUA_DUCKDB_TEMP", "").strip() or DEFAULT_TEMP_LIMIT
        if not MEMORY_LIMIT_RE.match(temp):
            raise ValueError(f"OPENUA_DUCKDB_TEMP must look like '10GB', got {temp!r}")
        threads = os.environ.get("OPENUA_DUCKDB_THREADS", "").strip()
        if threads and (not threads.isdigit() or int(threads) < 1):
            raise ValueError(f"OPENUA_DUCKDB_THREADS must be a positive integer, got {threads!r}")
        self._con.execute(f"SET memory_limit = '{memory or _default_memory()}'")
        self._con.execute(f"SET max_temp_directory_size = '{temp}'")
        self._con.execute(f"SET threads = {int(threads) if threads else max(1, (os.cpu_count() or 2) - 1)}")

    def fatal_error(self) -> str | None:
        """DuckDB's words when it has given up on the lake: from then on every statement fails until the file is
        opened again (see lake_watch). None while the lake works, also when it is merely busy or out of memory."""
        try:
            with contextlib.closing(self._con.cursor()) as cursor:
                cursor.execute(NOTHING).fetchall()
        except duckdb.FatalException as exc:
            return str(exc).strip()
        except duckdb.Error as exc:
            log.debug("the lake could not be asked: %s", exc)
        return None

    def clone_to(self, lake_copy: Path, log_copy: Path) -> tuple[dict[str, int], float]:
        """Clone the lake file and its log as they are at one moment between two writes. Returns the rows each table
        had then, and how long writes waited. Reads go on; nothing is folded (see lake_copy)."""
        log_path = self.db_path.with_name(self.db_path.name + ".wal")
        with self._write_lock:
            started = time.monotonic()
            for ending in (".checkpoint", ".recovery"):  # DuckDB's own, while it folds; never there between two writes
                if log_path.with_name(log_path.name + ending).exists():
                    raise duckdb.IOException("DuckDB has not finished folding its log")
            clone(self.db_path, lake_copy)
            if log_path.exists():
                clone(log_path, log_copy)
            with self._cursor() as cur:
                rows = {name: cur.execute(f"SELECT count(*) FROM {self._raw(name)}").fetchall()[0][0] for name in self.tables(cur)}
            return rows, time.monotonic() - started

    def close(self) -> None:
        """Ends the reads that still run (DuckDB refuses to close under them), then the lake."""
        with self._write_lock:
            self._folding.close()
            deadline = time.monotonic() + CLOSE_WAIT_SECONDS
            while not self._folding.quiet_within(ASK_AGAIN_SECONDS) and time.monotonic() < deadline:
                with self._running_lock:
                    running = list(self._running)
                for cursor in running:
                    with contextlib.suppress(duckdb.Error):  # its read ended and closed it in the meantime
                        cursor.interrupt()
            self._con.close()  # no fold needed here: DuckDB folds the log on its way out

    # ------------------------------------------------------------------ snapshots
    def write_snapshot(self, source_id: str, records: list[dict[str, Any]], fetched_at: dt.datetime) -> tuple[Path, bool]:
        """Archive a pull as gzip'd JSON lines. Returns (path, unchanged).

        When the content is byte-identical to the previous snapshot, no new file is written and the
        previous path is returned with unchanged=True. Old snapshots beyond ``snapshot_keep`` are pruned.
        """
        folder = self.snapshots_dir / source_id
        folder.mkdir(parents=True, exist_ok=True)
        digest = hashlib.sha256()
        lines = []
        for record in records:
            line = orjson.dumps(record, default=str, option=orjson.OPT_SORT_KEYS | orjson.OPT_NON_STR_KEYS) + b"\n"
            digest.update(line)
            lines.append(line)
        fingerprint = digest.hexdigest()
        marker = folder / LATEST_MARKER
        previous = self.snapshots(source_id)
        if previous and marker.exists():
            last_hash, _, last_name = marker.read_text().strip().partition(" ")
            if last_hash == fingerprint and (folder / last_name).exists():
                return folder / last_name, True
        path = folder / f"{fetched_at:%Y%m%dT%H%M%S}.jsonl.gz"
        tmp = path.with_suffix(".tmp")
        with gzip.open(tmp, "wb", compresslevel=6) as handle:
            handle.writelines(lines)
        tmp.replace(path)
        (folder / PENDING_MARKER).write_text(f"{fingerprint} {path.name}\n")  # ingest makes it the latest once stored
        self._prune_snapshots(source_id)
        return path, False

    def _prune_snapshots(self, source_id: str) -> None:
        """Keep the latest few archives and the last one of each day, ``snapshot_keep`` at most (OpenUA's own files)."""
        if self.snapshot_keep <= 0:
            return
        files = self.snapshots(source_id)
        last_of_day = {path.name[:8]: path for path in files}
        keep = {*files[-RECENT_SNAPSHOTS:], *last_of_day.values()}
        keep = set(sorted(keep)[-self.snapshot_keep:])
        for old in files:
            if old not in keep:
                old.unlink(missing_ok=True)

    def _has_table(self, table: str) -> bool:
        with self._cursor() as cur:
            return bool(cur.execute(
                "SELECT count(*) FROM information_schema.tables WHERE table_schema = 'main' AND table_name = ?", [table]
            ).fetchone()[0])

    def _has_rows(self, table: str) -> bool:
        """False without the table, and after ``empty_typed_table``: the same rows must then be loaded again."""
        if not self._has_table(table):
            return False
        with self._cursor() as cur:
            return bool(cur.execute(f"SELECT 1 FROM {quote_ident(table)} LIMIT 1").fetchall())

    def snapshots(self, source_id: str) -> list[Path]:
        folder = self.snapshots_dir / source_id
        if not folder.is_dir():
            return []
        return sorted(folder.glob("*.jsonl.gz"))

    # ------------------------------------------------------------------ ingest
    def ingest(self, source: Source, records: list[dict[str, Any]], fetched_at: dt.datetime | None = None) -> IngestResult:
        fetched_at = fetched_at or utcnow()
        if not records:
            return IngestResult(source.id, fetched_at, 0, 0, 0, None, None)
        # Asked before anything is written: a read that runs out of time then leaves nothing half done, and the
        # pull can be stored again (openua.scheduler tries it again).
        has_rows = self._has_rows(source.typed_table)
        snapshot, unchanged = self.write_snapshot(source.id, records, fetched_at)
        if unchanged and has_rows:
            # Same bytes as the last pull: skip the heavy stage + typed rebuild. last_seen of that pull's rows moves
            # once a day; source_state says when the source was last checked, and that is every time.
            with self._writing():
                seen = _value(self._con, "SELECT max(last_seen) FROM records WHERE source_id = ?", [source.id])
                if seen is not None and fetched_at - seen >= TOUCH_EVERY:
                    self._con.execute(
                        "UPDATE records SET last_seen = ?, fetched_at = ? WHERE source_id = ? AND last_seen = ?",
                        [fetched_at, fetched_at, source.id, seen],
                    )
                total = _value(self._con, "SELECT count(*) FROM records WHERE source_id = ?", [source.id])
            return IngestResult(source.id, fetched_at, total, 0, total, snapshot, source.typed_table, None, unchanged=True)
        path_literal = sql_literal(str(snapshot))
        key_expr = build_key_expr(source.recipe.key)
        typed_error: str | None = None
        with self._writing():
            con = self._con
            con.execute("BEGIN TRANSACTION")
            try:
                # read_ndjson_objects keeps each line as raw JSON. read_json(records=false) would infer a
                # STRUCT from a 20k-row sample and abort the whole ingest on the first row that disagrees.
                con.execute(
                    f"CREATE OR REPLACE TEMP TABLE stage AS SELECT json AS data FROM read_ndjson_objects("
                    f"{path_literal}, maximum_object_size={MAX_JSON_OBJECT_BYTES})"
                )
                con.execute(
                    "CREATE OR REPLACE TEMP TABLE stage_keyed AS "
                    f"SELECT record_key, data FROM (SELECT {key_expr} AS record_key, data FROM stage) "
                    "QUALIFY row_number() OVER (PARTITION BY record_key) = 1"
                )
                before = _value(con, "SELECT count(*) FROM records WHERE source_id = ?", [source.id])
                total = _value(con, "SELECT count(*) FROM stage_keyed")
                con.execute(
                    "INSERT INTO records (source_id, record_key, first_seen, last_seen, fetched_at, data) "
                    "SELECT ?, record_key, ?, ?, ?, data FROM stage_keyed "
                    "ON CONFLICT (source_id, record_key) DO UPDATE SET "
                    "last_seen = excluded.last_seen, fetched_at = excluded.fetched_at, data = excluded.data",
                    [source.id, fetched_at, fetched_at, fetched_at],
                )
                after = _value(con, "SELECT count(*) FROM records WHERE source_id = ?", [source.id])
                con.execute("DROP TABLE IF EXISTS stage")
                con.execute("DROP TABLE IF EXISTS stage_keyed")
                con.execute("COMMIT")
            except Exception:
                con.execute("ROLLBACK")
                raise
            # Outside the transaction: a failed typed-table attempt must not abort the committed records.
            typed_error = self._rebuild_typed_table(con, source.typed_table, path_literal, fetched_at)
            if source.id in self.policy.masked_ids or source.id in self.policy.off_ids:
                self._generation += 1  # the masking view must be rebuilt over the new columns
            if source.id in self.policy.masked_ids:
                public_records.rebuild(con, self.policy, source.id, self._raw("records"), self._scratch)
        if not unchanged:
            (snapshot.parent / PENDING_MARKER).replace(snapshot.parent / LATEST_MARKER)
        new = after - before
        return IngestResult(source.id, fetched_at, total, new, total - new, snapshot, source.typed_table, typed_error)

    def _typed_attempts(self, table: str, path_literal: str, fetched_at: dt.datetime) -> list[str]:
        ts = sql_literal(fetched_at.isoformat(sep=" "))
        return [
            f"CREATE OR REPLACE TABLE {quote_ident(table)} AS SELECT *, {ts}::TIMESTAMP AS _fetched_at FROM read_json("
            f"{path_literal}, format='newline_delimited', auto_detect=true, union_by_name=true, sample_size=-1, "
            f"maximum_object_size={MAX_JSON_OBJECT_BYTES}, map_inference_threshold=-1)",
            f"CREATE OR REPLACE TABLE {quote_ident(table)} AS SELECT *, {ts}::TIMESTAMP AS _fetched_at FROM read_json("
            f"{path_literal}, format='newline_delimited', auto_detect=true, union_by_name=true, sample_size=-1, "
            f"maximum_object_size={MAX_JSON_OBJECT_BYTES})",
            f"CREATE OR REPLACE TABLE {quote_ident(table)} AS SELECT json AS data, {ts}::TIMESTAMP AS _fetched_at "
            f"FROM read_ndjson_objects({path_literal}, maximum_object_size={MAX_JSON_OBJECT_BYTES})",
        ]

    def _rebuild_typed_table(self, con: duckdb.DuckDBPyConnection, table: str, path_literal: str, fetched_at: dt.datetime) -> str | None:
        attempts = self._typed_attempts(table, path_literal, fetched_at)
        last_error: str | None = None
        for index, statement in enumerate(attempts):
            try:
                con.execute(statement)
                # the first two attempts produce real columns; only the third is a degraded JSON-only table
                return None if index < 2 else f"typed columns unavailable, stored as JSON: {last_error}"
            except duckdb.Error as exc:
                last_error = f"{type(exc).__name__}: {exc}"
                log.debug("typed table %s attempt %d failed: %s", table, index + 1, last_error)
        return last_error

    # ------------------------------------------------------------------ bookkeeping
    def log_fetch(
        self,
        source_id: str,
        started_at: dt.datetime,
        finished_at: dt.datetime,
        status: str,
        records: int = 0,
        new_records: int = 0,
        nbytes: int = 0,
        error: str | None = None,
    ) -> None:
        with self._writing():
            self._con.execute(
                "INSERT INTO fetch_log (source_id, started_at, finished_at, status, records, new_records, bytes, error) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                [source_id, started_at, finished_at, status, records, new_records, nbytes, redact(error or "")[:2000] or None],
            )

    def update_state(self, source_id: str, **fields: Any) -> None:
        allowed = {
            "last_fetch_at", "last_success_at", "last_status", "last_error", "last_count", "total_records",
            "consecutive_failures", "next_due_at", "typed_table", "last_snapshot", "recipe_hash",
        }
        unknown = set(fields) - allowed
        if unknown:
            raise ValueError(f"unknown state fields: {sorted(unknown)}")
        if not fields:
            return
        if fields.get("last_error"):
            fields["last_error"] = redact(fields["last_error"])
        with self._writing():
            self._con.execute("INSERT INTO source_state (source_id) VALUES (?) ON CONFLICT DO NOTHING", [source_id])
            assignments = ", ".join(f"{name} = ?" for name in fields)
            self._con.execute(
                f"UPDATE source_state SET {assignments} WHERE source_id = ?", [*fields.values(), source_id]
            )

    def save_check(self, source_id: str, memo: str) -> None:
        """What the last good pull looked like from outside (openua.checks.Memo as text)."""
        with self._writing():
            self._con.execute(
                "INSERT INTO source_checks (source_id, memo) VALUES (?, ?) ON CONFLICT (source_id) DO UPDATE SET memo = excluded.memo",
                [source_id, memo],
            )

    def all_checks(self) -> dict[str, str]:
        with self._cursor() as cur:
            return dict(cur.execute("SELECT source_id, memo FROM source_checks").fetchall())

    def source_state(self, source_id: str) -> dict[str, Any] | None:
        with self._cursor() as cur:
            cur.execute("SELECT * FROM source_state WHERE source_id = ?", [source_id])
            row = cur.fetchone()
            if row is None:
                return None
            columns = [d[0] for d in cur.description]
            return _clean_errors({c: _plain(v) for c, v in zip(columns, row)})

    def all_states(self) -> dict[str, dict[str, Any]]:
        with self._cursor() as cur:
            cur.execute("SELECT * FROM source_state")
            columns = [d[0] for d in cur.description]
            return {row[0]: _clean_errors({c: _plain(v) for c, v in zip(columns, row)}) for row in cur.fetchall()}

    def recent_fetches(self, limit: int = 50, source_id: str | None = None) -> list[dict[str, Any]]:
        with self._cursor() as cur:
            if source_id:
                cur.execute(
                    "SELECT * FROM fetch_log WHERE source_id = ? ORDER BY finished_at DESC LIMIT ?", [source_id, limit]
                )
            else:
                cur.execute("SELECT * FROM fetch_log ORDER BY finished_at DESC LIMIT ?", [limit])
            columns = [d[0] for d in cur.description]
            return [_clean_errors({c: _plain(v) for c, v in zip(columns, row)}) for row in cur.fetchall()]

    # ------------------------------------------------------------------ reads
    def records(
        self, source_id: str, limit: int = 50, offset: int = 0, q: str | None = None
    ) -> list[dict[str, Any]]:
        """Latest records, policy applied: none for an off source, hidden fields blanked."""
        if self.policy.is_off(source_id):
            return []
        if q and source_id in self.policy.masked_ids:  # a hidden name must never select a record
            with self._reading() as cur:
                return policy_search.records_matching(cur, self._raw("records"), self.policy, source_id, q, limit, offset, _plain)
        params: list[Any] = [source_id]
        where = "source_id = ?"
        if q:
            where += " AND data::VARCHAR ILIKE ? ESCAPE '\\'"
            params.append("%" + _escape_like(q) + "%")
        with self._reading() as cur:
            rows = cur.execute(
                f"SELECT record_key, first_seen, last_seen, data FROM {self._raw('records')} WHERE {where} "
                "ORDER BY last_seen DESC, record_key LIMIT ? OFFSET ?",
                [*params, limit, offset],
            ).fetchall()
        out = []
        for key, first_seen, last_seen, data in rows:
            with contextlib.suppress(public_records.Unreadable):
                record = self.policy.mask(source_id, public_records.parse(source_id, key, data))
                out.append({"key": key, "first_seen": _plain(first_seen), "last_seen": _plain(last_seen), "data": record})
        return out

    def _raw(self, table: str) -> str:
        """The real table behind a policy view (internal SQL only; check_sql refuses this form)."""
        return f"{quote_ident(self._database)}.main.{quote_ident(table)}"

    def count(self, source_id: str) -> int:
        with self._cursor() as cur:
            return cur.execute("SELECT count(*) FROM records WHERE source_id = ?", [source_id]).fetchone()[0]

    def search(self, q: str, limit: int = 50, source_id: str | None = None) -> dict[str, Any]:
        """Text search over the sources that are shown, matching only what the policy lets through."""
        with self._reading() as cur:
            return policy_search.search(cur, self._raw("records"), self.policy, q, limit, source_id, _plain)

    def schema(self, table: str) -> list[dict[str, str]]:
        try:
            with self._cursor() as cur:
                cur.execute(f"DESCRIBE {quote_ident(table)}")
                return [{"column": row[0], "type": row[1]} for row in cur.fetchall()]
        except duckdb.Error:
            return []

    def filled_columns(self, table: str, candidates: set[str]) -> set[str]:
        """Which of ``candidates`` (lower-case) are real columns of ``table`` holding at least one value."""
        columns = {c["column"].lower(): c["column"] for c in self.schema(table)}
        if set(columns) <= {"data", "_fetched_at"}:
            return set()  # a JSON-only fallback table has no typed columns to protect
        present = sorted(name for name in candidates if name in columns and name != "_fetched_at")
        if not present:
            return set()
        counts = ", ".join(f"count({quote_ident(columns[name])})" for name in present)
        try:
            with self._cursor() as cur:
                row = cur.execute(f"SELECT {counts} FROM {quote_ident(table)}").fetchone()
        except duckdb.Error:
            return set()
        return {name for name, n in zip(present, row) if n}

    def empty_typed_table(self, table: str) -> None:
        """Keep the columns, drop the rows: a volatile source (live alerts) really has none right now."""
        if self._has_table(table):
            with self._writing():
                self._con.execute(f"DELETE FROM {quote_ident(table)}")

    def tables(self, cursor: duckdb.DuckDBPyConnection | None = None) -> list[str]:
        """Tables of the lake file itself (not the policy's temp views)."""
        with contextlib.nullcontext(cursor) if cursor else self._cursor() as cur:
            rows = cur.execute(
                "SELECT table_name FROM information_schema.tables WHERE table_catalog = ? AND table_schema = 'main' ORDER BY 1",
                [self._database],
            ).fetchall()
        return [row[0] for row in rows]

    def query(self, sql: str, limit: int = 500, timeout: float = QUERY_TIMEOUT_SECONDS) -> dict[str, Any]:
        """Run a read-only query with a row cap and a wall-clock budget, through the data policy."""
        with self._reading(timeout) as cur:
            return self._query(cur, sql, max(1, min(int(limit), 10_000)))

    @staticmethod
    def _query(cur: duckdb.DuckDBPyConnection, sql: str, limit: int) -> dict[str, Any]:
        prefix, select = split_read_only(sql, cur)
        try:
            check_sql(cur, select)
        except PolicyViolation as exc:
            raise QueryRejected(f"{POLICY_REJECTED}: {exc}") from exc
        if prefix or not WRAPPABLE_PREFIX.match(select):
            statement = prefix + select
        else:  # the newlines keep a trailing -- comment from swallowing the closing bracket
            statement = f"SELECT * FROM (\n{select}\n) AS openua_q LIMIT {limit}"
        try:
            cur.execute(statement)
            columns = [d[0] for d in cur.description] if cur.description else []
            rows = [[_plain(v) for v in row] for row in cur.fetchmany(limit)]
            return {"columns": columns, "rows": rows, "row_count": len(rows), "truncated": len(rows) >= limit}
        except duckdb.InterruptException:
            raise  # its time was up (see _limited)
        except duckdb.Error as exc:
            raise QueryFailed(f"{type(exc).__name__}: {str(exc).strip()}") from exc

    def stats(self) -> dict[str, Any]:
        with self._cursor() as cur:
            total = cur.execute("SELECT count(*) FROM records").fetchone()[0]
            per_source = cur.execute(
                "SELECT source_id, count(*), max(last_seen) FROM records GROUP BY source_id ORDER BY 2 DESC"
            ).fetchall()
            fetches = cur.execute("SELECT count(*), sum(CASE WHEN status = 'ok' THEN 1 ELSE 0 END) FROM fetch_log").fetchone()
            last = cur.execute("SELECT max(finished_at) FROM fetch_log").fetchone()[0]
        # Counting tens of thousands of files is no read of the lake: it must not hold up the fold.
        snap_bytes = sum(_size(p) for p in self.snapshots_dir.rglob("*.jsonl.gz"))
        return {
            "records": total,
            "sources_with_data": len(per_source),
            "per_source": [{"source_id": r[0], "records": r[1], "last_seen": _plain(r[2])} for r in per_source],
            "fetches": fetches[0] or 0,
            "fetches_ok": int(fetches[1] or 0),
            "last_fetch_at": _plain(last),
            "db_bytes": self.db_path.stat().st_size if self.db_path.exists() else 0,
            "snapshot_bytes": snap_bytes,
        }


def _size(path: Path) -> int:
    """Bytes of a file, 0 for one a pull has just pruned."""
    try:
        return path.stat().st_size
    except FileNotFoundError:
        return 0


def _clean_errors(row: dict[str, Any]) -> dict[str, Any]:
    for name in ("error", "last_error"):
        if row.get(name):
            row[name] = redact(row[name])
    return row


def _default_memory() -> str:
    try:
        half = os.sysconf("SC_PAGE_SIZE") * os.sysconf("SC_PHYS_PAGES") // 2
    except (ValueError, OSError):
        half = MAX_DEFAULT_MEMORY
    return f"{min(half, MAX_DEFAULT_MEMORY) // 1024**2}MiB"


def _escape_like(value: str) -> str:
    return value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
