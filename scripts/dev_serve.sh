#!/bin/sh
# Local development server: API + portal + MCP + scheduler on 127.0.0.1:8790 (OPENUA_PORT).
# Settings can live in config.local.sh at the repository root (git-ignored; see docs/SELF_HOSTING.md).
# The copilot needs ANTHROPIC_API_KEY; if it is not set, the first ANTHROPIC_API_KEY=... line of the file
# OPENUA_KEY_FILE names is used. Only that one variable is read, and nothing is written to disk.
set -eu
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
[ -f "$ROOT/config.local.sh" ] && . "$ROOT/config.local.sh"
KEY_FILE="${OPENUA_KEY_FILE:-}"
if [ -z "${ANTHROPIC_API_KEY:-}" ] && [ -n "$KEY_FILE" ] && [ -f "$KEY_FILE" ]; then
  ANTHROPIC_API_KEY="$(grep -E '^ANTHROPIC_API_KEY=' "$KEY_FILE" | head -n 1 | cut -d= -f2- | tr -d "\"'")"
  export ANTHROPIC_API_KEY
fi
cd "$ROOT"
# Dev tooling (portal, scripts, agents) all share 127.0.0.1, so scale the per-client limits up locally.
export OPENUA_RATE_SCALE="${OPENUA_RATE_SCALE:-20}"
exec "$ROOT/.venv/bin/python" -m uvicorn openua.api:app --host 127.0.0.1 --port "${OPENUA_PORT:-8790}"
