#!/bin/sh
# Installs the `openua` command:
#   curl -LsSf https://raw.githubusercontent.com/madeby-I/openua/main/install.sh | sh
#
# It uses uv (https://docs.astral.sh/uv/), which keeps OpenUA and its Python in a folder of their own; uv is
# installed first when it is missing. No sudo, no account, no keys. To undo: uv tool uninstall openua
set -eu

SOURCE="${OPENUA_SOURCE:-git+https://github.com/madeby-I/openua}"

say() { printf '%s\n' "$*"; }

main() {
  PATH="$HOME/.local/bin:$PATH"
  if ! command -v uv >/dev/null 2>&1; then
    say "Installing uv, the Python tool manager OpenUA needs"
    curl -LsSf https://astral.sh/uv/install.sh | sh
    command -v uv >/dev/null 2>&1 || { say "uv is not on the PATH yet: open a new terminal and run this again" >&2; exit 1; }
  fi
  case "$SOURCE" in
    git+*) command -v git >/dev/null 2>&1 || { say "OpenUA is downloaded with git, which is missing: install git and run this again" >&2; exit 1; } ;;
  esac

  say "Installing OpenUA"
  uv tool install --quiet --force --python ">=3.12" "$SOURCE"
  bin="$(uv tool dir --bin)"
  say ""
  say "$("$bin/openua" --version) is ready"
  say ""
  say "  openua demo                  open the portal with sample data"
  say "  openua connect claude-code   let Claude Code use the data (or codex, claude-desktop, cursor, vscode)"
  case ":$ORIGINAL_PATH:" in
    *":$bin:"*) ;;
    *) say ""; say "Open a new terminal first, or run: export PATH=\"$bin:\$PATH\"" ;;
  esac
}

ORIGINAL_PATH="$PATH"
main
