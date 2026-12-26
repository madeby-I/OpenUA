#!/bin/sh
# Publish the OpenUA online copy to Cloudflare Workers.
#   ./publish.sh            snapshot the running local API ($OPENUA_API_URL) and deploy
#   ./publish.sh --no-export deploy the existing dist/ as is
#   ./publish.sh --secrets  (first time) also store the two Worker secrets, then deploy
#   ./publish.sh --rotate   make a new personal link (the old one stops working), then deploy
#   ./publish.sh --link     print the personal link and exit (it carries the key: not in shared logs)
#   ./publish.sh --no-undo  deploy without the check and the automatic undo below
# Needs wrangler.jsonc (copy wrangler.example.jsonc). Settings may live in ../config.local.sh (git-ignored):
#   OPENUA_CF_URL      the Worker's address, e.g. https://openua.<your-subdomain>.workers.dev
#   OPENUA_API_URL     the local OpenUA to snapshot (default http://127.0.0.1:8790)
# Secrets never pass through arguments or the terminal: each is piped from its file into wrangler.
#   OPENUA_ACCESS_KEY  generated once into $OPENUA_ACCESS_FILE (mode 600)
#   ANTHROPIC_API_KEY  the first ANTHROPIC_API_KEY=... line of $OPENUA_KEY_FILE (--secrets only)
#
# Automatic undo: before the deploy the script notes the live version (after any secret change, because each one
# makes a new version and an older one would bring the old secret back) and looks at the public address
# (vars.PUBLIC_URL, else OPENUA_CF_URL) with site-check.mjs. After the deploy it looks again for about 90 s. If
# something is broken that was not broken before, it runs `wrangler rollback` to the noted version: code, settings
# and page files go back together; D1 data and secrets do not. Exit codes: 0 deployed, 1 nothing deployed,
# 3 deployed and taken back, 4 taken back but the site still does not work, the undo itself failed, the check itself
# broke, or the script was stopped while it checked; 5 wrangler reported an error, the site was checked and works.
set -eu
(set -o pipefail) 2>/dev/null && set -o pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
[ -f "$HERE/../config.local.sh" ] && . "$HERE/../config.local.sh"
ACCESS_FILE="${OPENUA_ACCESS_FILE:-$HOME/.config/openua/cloudflare-access-key}"
KEY_FILE="${OPENUA_KEY_FILE:-}"
URL="${OPENUA_CF_URL:-}"
API="${OPENUA_API_URL:-http://127.0.0.1:8790}"
WRANGLER="${OPENUA_WRANGLER:-npx wrangler}"  # the tests put a pretend wrangler here
[ -f "$HERE/wrangler.jsonc" ] || { echo "copy wrangler.example.jsonc to wrangler.jsonc and fill in your D1 database id" >&2; exit 1; }
EXPORT=1
SECRETS=0
ROTATE=0
UNDO=1
for arg in "$@"; do
  case "$arg" in
    --no-export) EXPORT=0 ;;
    --secrets) SECRETS=1 ;;
    --rotate) ROTATE=1 ;;
    --no-undo) UNDO=0 ;;
    --link) [ -n "$URL" ] || { echo "set OPENUA_CF_URL" >&2; exit 1; }; echo "$URL/open/$(cat "$ACCESS_FILE")"; exit 0 ;;
    *) echo "unknown option: $arg" >&2; exit 2 ;;
  esac
done
cd "$HERE"
[ -d node_modules ] || npm install --no-audit --no-fund

wrangler() { $WRANGLER "$@"; }  # word splitting of $WRANGLER on purpose: "npx wrangler"
check() { node "$HERE/site-check.mjs" "$@"; }
# The one version at 100 %. Only its id leaves this function: wrangler's answer also names the author's e-mail.
live_version() { wrangler deployments status --json 2>/dev/null | check live; }
loud() { printf '\n!!  %s\n' "$*"; }
# wrangler 4 ignores --yes on rollback and asks two questions when it sees a terminal: with stdin from /dev/null
# it takes the given message and "yes" by itself. Whatever wrangler says, the live version decides.
go_back() {
  for try in 1 2; do
    wrangler rollback "$OLD" --message "publish.sh: automatic undo, the public site check failed" --yes < /dev/null || true
    NOW="$(live_version)" || NOW="unknown"
    [ "$NOW" = "$OLD" ] && return 0
    [ "$try" = 2 ] || { echo "live is $NOW, not $OLD: trying the undo once more"; sleep "${OPENUA_UNDO_PAUSE:-5}"; }
  done
  return 1
}

new_access_key() {
  (umask 077 && mkdir -p "$(dirname "$ACCESS_FILE")" && openssl rand -base64 32 | tr '+/' '-_' | tr -d '=\n' > "$ACCESS_FILE.new")
  mv "$ACCESS_FILE.new" "$ACCESS_FILE"
}

SITE=""
BEFORE=""
if [ "$UNDO" = 1 ]; then
  SITE="$(check url wrangler.jsonc)" || { echo "nothing deployed (or use --no-undo)" >&2; exit 1; }
fi

if [ "$ROTATE" = 1 ]; then
  new_access_key
  tr -d '\n' < "$ACCESS_FILE" | wrangler secret put OPENUA_ACCESS_KEY
fi

if [ "$SECRETS" = 1 ]; then
  [ -s "$ACCESS_FILE" ] || new_access_key
  # The Worker must exist before secrets can be attached to it. A first deploy has nothing to go back to.
  if ! live_version > /dev/null 2>&1; then
    [ -d dist ] || ../.venv/bin/python export.py
    wrangler deploy
  fi
  tr -d '\n' < "$ACCESS_FILE" | wrangler secret put OPENUA_ACCESS_KEY
  [ -n "$KEY_FILE" ] && [ -f "$KEY_FILE" ] || { echo "set OPENUA_KEY_FILE to a file with an ANTHROPIC_API_KEY=... line" >&2; exit 1; }
  grep -E '^ANTHROPIC_API_KEY=' "$KEY_FILE" | head -n 1 | cut -d= -f2- | tr -d "\"'\n" | wrangler secret put ANTHROPIC_API_KEY
fi

if [ "$EXPORT" = 1 ]; then
  curl -fsS -m 5 "$API/api/health" > /dev/null || { echo "start the local OpenUA first (scripts/dev_serve.sh)" >&2; exit 1; }
  ../.venv/bin/python export.py --api "$API"
fi

if [ "$UNDO" = 0 ]; then
  wrangler deploy
  echo "deployed${URL:+: $URL}  (no check, no undo; personal link: ./publish.sh --link)"
  exit 0
fi

# Noted last, right before the deploy: after the secret changes above.
BEFORE="$(mktemp "${TMPDIR:-/tmp}/openua-site.XXXXXX")"
trap 'rm -f "$BEFORE"' EXIT
OLD="$(live_version)" || { echo "nothing deployed: no single live version to go back to (wrangler deployments status), or use --no-undo" >&2; exit 1; }
echo "live version before the deploy: $OLD"
check look "$SITE" "$BEFORE"
# From here on a stop (Ctrl-C, closed terminal) must not leave a new version live without a word.
trap 'trap - INT TERM HUP; loud "STOPPED before the check ended: a new version may be live. To go back: npx wrangler rollback $OLD"; exit 4' INT TERM HUP
FAILED=0
if ! wrangler deploy; then
  NOW="$(live_version)" || NOW="unknown"
  [ "$NOW" != "$OLD" ] || { echo "the deploy failed; version $OLD is still live, nothing changed" >&2; exit 1; }
  echo "the deploy failed, but the live version is now $NOW: checking the site like after any deploy"
  FAILED=1
fi
echo "checking $SITE"
# 0 works, 3 something new is broken; anything else is the checker's own failure, and no reason to go back.
SEEN=0
check watch "$SITE" "$BEFORE" || SEEN=$?
case "$SEEN" in
  0) if [ "$FAILED" = 1 ]; then
       loud "wrangler reported an error, but the site works (live version: $NOW). Look: npx wrangler deployments status"
       exit 5
     fi
     echo "deployed and checked: $SITE  (personal link: ./publish.sh --link)"
     exit 0 ;;
  3) ;;
  *) loud "THE CHECK ITSELF FAILED (code $SEEN): nothing was taken back. Look at $SITE; to go back: npx wrangler rollback $OLD"
     exit 4 ;;
esac

loud "GOING BACK to version $OLD"
if ! go_back; then
  loud "THE UNDO DID NOT TAKE: live is $NOW, not $OLD. Go back by hand: npx wrangler rollback $OLD"
  exit 4
fi
trap - INT TERM HUP  # the undo is done: a stop from here on leaves the old version live
echo "version $OLD is live again; dist/ on this computer still holds the files of the version that was taken back"
if check watch "$SITE" "$BEFORE"; then
  loud "TAKEN BACK: the site runs the version from before the deploy again (reason above)"
  exit 3
fi
loud "TAKEN BACK, but the site does not work as before either: the cause is probably not this deploy"
exit 4
