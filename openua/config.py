"""Runtime settings, read from environment variables with safe defaults.

No .env file is read by this module on purpose: export the variables in the shell,
in the process manager, or in the container runtime. See docs/ENV.md for the list.
"""

from __future__ import annotations

import datetime as dt
import logging
import os
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
# An installed package carries catalog, views, web and demo inside itself (hatch_build.py); a clone has them at its root.
BUNDLE = Path(__file__).resolve().parent / "bundle"
PACKAGED = (BUNDLE / "catalog").is_dir()
RESOURCES = BUNDLE if PACKAGED else PROJECT_ROOT

# Names the software, not a person: whoever runs a copy should add their own contact (OPENUA_USER_AGENT).
DEFAULT_USER_AGENT = "OpenUA/1.0 (open-data lake; follows robots.txt)"
DEFAULT_MODEL = "claude-opus-5-5"
DEFAULT_HTTP_TIMEOUT_SECONDS = 45.0
DEFAULT_FETCH_CONCURRENCY = 12
DEFAULT_MAX_RECORDS_PER_FETCH = 50_000
DEFAULT_QUERY_ROW_LIMIT = 500
DEFAULT_PORT = 8790
DEFAULT_SNAPSHOT_KEEP = 60
DEFAULT_CHECK_DAILY_MB = 200
MIN_CHECK_SECONDS = 60
DEFAULT_TRANSLATE_MODEL = "qwen3.5:9b"  # a local Ollama model; see docs/ENV.md for the benchmark
DEFAULT_OLLAMA_URL = "http://127.0.0.1:11434"
DEFAULT_COPY_AT = dt.time(4, 0)
DEFAULT_PUSH_INTERVAL_SECONDS = 600
DEFAULT_PUSH_DAILY_ROWS = 25_000
MIN_PUSH_INTERVAL_SECONDS = 60

log = logging.getLogger("openua.config")


def default_data_dir() -> Path:
    """``data/`` in a clone; the user's own data folder for an installed package, so an upgrade never deletes a lake."""
    if not PACKAGED:
        return PROJECT_ROOT / "data"
    base = os.environ.get("XDG_DATA_HOME") or os.environ.get("LOCALAPPDATA") or Path.home() / ".local" / "share"
    return Path(base) / "openua"


def _env_bool(name: str, default: bool) -> bool:
    raw = os.environ.get(name)
    if raw is None:
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


def _env_int(name: str, default: int) -> int:
    raw = os.environ.get(name)
    if raw is None or not raw.strip():
        return default
    try:
        return int(raw)
    except ValueError as exc:
        raise ValueError(f"{name} must be an integer, got {raw!r}") from exc


def _env_float(name: str, default: float) -> float:
    raw = os.environ.get(name)
    if raw is None or not raw.strip():
        return default
    try:
        return float(raw)
    except ValueError as exc:
        raise ValueError(f"{name} must be a number, got {raw!r}") from exc


def _env_path(name: str) -> Path | None:
    raw = os.environ.get(name, "").strip()
    return Path(raw).expanduser().resolve() if raw else None


def _env_time(name: str, default: dt.time) -> dt.time:
    raw = os.environ.get(name, "").strip()
    if not raw:
        return default
    try:
        return dt.datetime.strptime(raw, "%H:%M").time()
    except ValueError as exc:
        raise ValueError(f"{name} must be a time like 04:00, got {raw!r}") from exc


@dataclass(frozen=True)
class Settings:
    data_dir: Path
    db_path: Path
    snapshots_dir: Path
    snapshot_keep: int
    catalog_dir: Path
    views_dir: Path
    web_dir: Path
    host: str
    port: int
    api_url: str
    model: str
    user_agent: str
    http_timeout: float
    fetch_concurrency: int
    max_records_per_fetch: int
    query_row_limit: int
    scheduler_enabled: bool
    copilot_enabled: bool
    fallbacks_enabled: bool
    mcp_http_enabled: bool
    allowed_users: frozenset[str] = frozenset()
    cors_origins: tuple[str, ...] = ()
    allowed_hosts: tuple[str, ...] = ()  # Host names beyond localhost that this install answers to
    allow_open: bool = False  # serve other machines with no owner list
    check_seconds: int = 0  # look at every source at least this often; 0 = each source's own interval
    check_daily_mb: int = DEFAULT_CHECK_DAILY_MB  # what repeated checks of one source may download a day
    translate_engine: str = ""  # "" = off, "ollama", or "anthropic" (paid; only when set explicitly)
    translate_model: str = DEFAULT_TRANSLATE_MODEL
    ollama_url: str = DEFAULT_OLLAMA_URL
    copy_dir: Path | None = None  # one checked copy of the lake a day goes here; None = off (openua.lake_copy)
    copy_at: dt.time = DEFAULT_COPY_AT  # local time
    copy_busy_lock: Path | None = None  # no copy while another program holds a lock on this file

    @property
    def translations_path(self) -> Path:
        return self.data_dir / "translations.sqlite"
    # The online copy (openua.push): where to send changed pages, the key (never printed), how often.
    push_url: str = ""
    push_key: str = field(default="", repr=False)
    push_interval: int = DEFAULT_PUSH_INTERVAL_SECONDS
    push_daily_rows: int = DEFAULT_PUSH_DAILY_ROWS
    # Where the source code lives (the About page links it; empty hides the link).
    repo_url: str = ""

    @property
    def push_enabled(self) -> bool:
        return bool(self.push_url and self.push_key)

    @property
    def anthropic_key_present(self) -> bool:
        return bool(os.environ.get("ANTHROPIC_API_KEY") or os.environ.get("ANTHROPIC_AUTH_TOKEN"))


def _check_seconds(value: int) -> int:
    return max(MIN_CHECK_SECONDS, value) if value > 0 else 0


def read_key(key: str, key_file: str) -> str:
    """A secret from its variable, else the first line of the file another variable names. Never logged."""
    if key.strip():
        return key.strip()
    if key_file:
        try:
            return Path(key_file).expanduser().read_text(encoding="utf-8").strip().splitlines()[0].strip()
        except (OSError, IndexError):
            log.warning("cannot read the key file %s", key_file)
    return ""


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    data_dir = Path(os.environ.get("OPENUA_DATA_DIR") or default_data_dir()).expanduser().resolve()
    port = _env_int("OPENUA_PORT", DEFAULT_PORT)
    host = os.environ.get("OPENUA_HOST", "127.0.0.1")
    return Settings(
        data_dir=data_dir,
        db_path=Path(os.environ.get("OPENUA_DB", data_dir / "lake.duckdb")).expanduser().resolve(),
        snapshots_dir=data_dir / "snapshots",
        snapshot_keep=_env_int("OPENUA_SNAPSHOT_KEEP", DEFAULT_SNAPSHOT_KEEP),
        catalog_dir=Path(os.environ.get("OPENUA_CATALOG_DIR", RESOURCES / "catalog")).resolve(),
        views_dir=Path(os.environ.get("OPENUA_VIEWS_DIR", RESOURCES / "views")).resolve(),
        web_dir=Path(os.environ.get("OPENUA_WEB_DIR", RESOURCES / "web")).resolve(),
        host=host,
        port=port,
        api_url=os.environ.get("OPENUA_API_URL", f"http://{host}:{port}"),
        model=os.environ.get("OPENUA_MODEL", DEFAULT_MODEL),
        user_agent=os.environ.get("OPENUA_USER_AGENT", DEFAULT_USER_AGENT),
        http_timeout=_env_float("OPENUA_HTTP_TIMEOUT", DEFAULT_HTTP_TIMEOUT_SECONDS),
        fetch_concurrency=max(1, _env_int("OPENUA_FETCH_CONCURRENCY", DEFAULT_FETCH_CONCURRENCY)),
        max_records_per_fetch=max(1, _env_int("OPENUA_MAX_RECORDS", DEFAULT_MAX_RECORDS_PER_FETCH)),
        query_row_limit=max(1, _env_int("OPENUA_QUERY_ROW_LIMIT", DEFAULT_QUERY_ROW_LIMIT)),
        scheduler_enabled=_env_bool("OPENUA_SCHEDULER", True),
        copilot_enabled=_env_bool("OPENUA_COPILOT", True),
        fallbacks_enabled=_env_bool("OPENUA_FALLBACKS", True),
        mcp_http_enabled=_env_bool("OPENUA_MCP_HTTP", True),
        allowed_users=frozenset(u.strip().lower() for u in os.environ.get("OPENUA_ALLOWED_USERS", "").split(",") if u.strip()),
        allowed_hosts=tuple(h.strip().lower() for h in os.environ.get("OPENUA_ALLOWED_HOSTS", "").split(",") if h.strip()),
        allow_open=_env_bool("OPENUA_ALLOW_OPEN", False),
        check_seconds=_check_seconds(_env_int("OPENUA_CHECK_SECONDS", 0)),
        check_daily_mb=max(0, _env_int("OPENUA_CHECK_DAILY_MB", DEFAULT_CHECK_DAILY_MB)),
        cors_origins=tuple(o.strip() for o in os.environ.get("OPENUA_CORS_ORIGINS", "").split(",") if o.strip()),
        translate_engine=os.environ.get("OPENUA_TRANSLATE", "").strip().lower(),
        translate_model=os.environ.get("OPENUA_TRANSLATE_MODEL", "").strip() or DEFAULT_TRANSLATE_MODEL,
        ollama_url=os.environ.get("OPENUA_OLLAMA_URL", DEFAULT_OLLAMA_URL),
        copy_dir=_env_path("OPENUA_COPY_DIR"),
        copy_at=_env_time("OPENUA_COPY_AT", DEFAULT_COPY_AT),
        copy_busy_lock=_env_path("OPENUA_COPY_BUSY_LOCK"),
        push_url=os.environ.get("OPENUA_PUSH_URL", "").strip(),
        repo_url=os.environ.get("OPENUA_REPO_URL", "").strip(),
        push_key=read_key(os.environ.get("OPENUA_PUSH_KEY", ""), os.environ.get("OPENUA_PUSH_KEY_FILE", "")),
        push_interval=max(MIN_PUSH_INTERVAL_SECONDS, _env_int("OPENUA_PUSH_INTERVAL", DEFAULT_PUSH_INTERVAL_SECONDS)),
        push_daily_rows=max(0, _env_int("OPENUA_PUSH_DAILY_ROWS", DEFAULT_PUSH_DAILY_ROWS)),
    )
