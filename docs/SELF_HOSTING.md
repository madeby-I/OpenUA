# Self-hosting

OpenUA runs on any Linux or macOS machine with Python 3.12 or newer. One process serves the portal,
the API and MCP and runs the scheduler; the data lives in one folder.

## What it needs

- **Disk.** The full catalog, pulled for a while, grows to several gigabytes (the lake plus the snapshot
  archive), so leave room to grow.
- **Memory.** DuckDB uses what it is given; on a shared machine cap it with
  `OPENUA_DUCKDB_MEMORY=2GB` and `OPENUA_DUCKDB_THREADS=3`.
- **Network.** Outbound HTTPS to the publishers. Some Ukrainian sources refuse addresses outside Ukraine
  or the EU (`geo-blocked` in [SOURCES.md](SOURCES.md)); everything else works from anywhere.
- **Keys** are optional: <!--fact:sources_without_key-->974<!--/fact--> sources need none.
  [KEYS.md](KEYS.md) lists the variables that switch on the rest; the copilot needs `ANTHROPIC_API_KEY`.

## Install and first pull

```bash
git clone https://github.com/madeby-I/openua.git && cd openua
make setup                                  # .venv with OpenUA and its dev tools
.venv/bin/openua validate                   # the catalog is well formed
.venv/bin/openua serve                      # portal + API + MCP + scheduler on 127.0.0.1:8790
```

The scheduler starts pulling at once and spreads the work over the following
hours, <!--fact:per_host_pulls-->2<!--/fact--> sources per host at a time. `scripts/pull_report.py --wait` shows progress by category. To fill the lake in one go
instead (the server must be stopped, since the lake has one writer): `.venv/bin/openua fetch --all`.

Moving to a new machine needs no re-pull: copy `data/snapshots/` and run `openua restore`.

## Settings

All settings are environment variables ([ENV.md](ENV.md)); no `.env` file is read. Keep them in your
process manager's unit, or in `config.local.sh` at the repository root, which is git-ignored and read by
`scripts/dev_serve.sh`.

## Run it as a service

**Linux, systemd** (`/etc/systemd/system/openua.service`):

```ini
[Unit]
Description=OpenUA
After=network-online.target
Wants=network-online.target

[Service]
User=openua
WorkingDirectory=/opt/openua
Environment=OPENUA_DATA_DIR=/var/lib/openua
Environment=OPENUA_DUCKDB_MEMORY=2GB
EnvironmentFile=-/etc/openua/keys
ExecStart=/opt/openua/.venv/bin/openua serve
Restart=on-failure
TimeoutStopSec=30

[Install]
WantedBy=multi-user.target
```

```bash
sudo systemctl daemon-reload && sudo systemctl enable --now openua
journalctl -u openua -f
```

`/etc/openua/keys` holds `ANTHROPIC_API_KEY=…` and any source keys, readable by the service user only
(`chmod 600`).

**macOS, launchd** (`~/Library/LaunchAgents/org.openua.portal.plist`):

```xml
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>Label</key><string>org.openua.portal</string>
  <key>ProgramArguments</key>
  <array><string>/Users/you/openua/.venv/bin/openua</string><string>serve</string></array>
  <key>WorkingDirectory</key><string>/Users/you/openua</string>
  <key>EnvironmentVariables</key>
  <dict><key>OPENUA_DATA_DIR</key><string>/Users/you/openua/data</string></dict>
  <key>RunAtLoad</key><true/>
  <key>KeepAlive</key><true/>
  <key>StandardOutPath</key><string>/Users/you/openua/data/openua.log</string>
  <key>StandardErrorPath</key><string>/Users/you/openua/data/openua.log</string>
</dict>
</plist>
```

```bash
launchctl bootstrap gui/$(id -u) ~/Library/LaunchAgents/org.openua.portal.plist
launchctl kickstart -k gui/$(id -u)/org.openua.portal     # restart after an update
```

Replace `you` with your user name. Keys can go in the `EnvironmentVariables` dictionary; keep the file
readable by you only.

## Who may use the expensive endpoints

Reading pages, sources and records is open to anyone who can reach the server. SQL, search, fetching,
reloading, the copilot and MCP cost compute or money. Set `OPENUA_ALLOWED_USERS` to the sign-ins
allowed to use them; OpenUA then trusts the `Tailscale-User-Login` header, which must be set by a proxy
you control and never passed through from the client.

- **Tailscale** (simplest): `tailscale serve --bg 8790` sets the header for people on your tailnet.
- **Any other proxy** can set the same header from its own sign-in and must remove a client's copy
  (Caddy example below).

Without `OPENUA_ALLOWED_USERS`, every endpoint is open: fine on `127.0.0.1`, never on a public address.
OpenUA will not start on any other address unless that list is set or `OPENUA_ALLOW_OPEN=1` (needed in a
container whose port you publish only to this machine). The identity header counts only on connections that
arrive on loopback, so run the proxy on the same machine.

OpenUA answers only to `localhost`, `127.0.0.1`, `[::1]`, `*.ts.net` (with an owner list) and the names in
`OPENUA_ALLOWED_HOSTS`: add your proxy's domain or the server's address there. It refuses changes (`POST`)
that a browser sends from another site.

## Behind a reverse proxy

Keep OpenUA on `127.0.0.1` and put a proxy in front for HTTPS. Caddy, with a password for the costly
endpoints:

```caddy
openua.example.org {
	@costly path_regexp ^/(api/(query|search|reload|copilot/|sources/[^/]+/fetch)|mcp)
	basic_auth @costly {
		alice $2a$14$REPLACE_WITH_caddy_hash-password_OUTPUT
	}
	request_header -Tailscale-User-Login
	request_header @costly Tailscale-User-Login {http.auth.user.id}
	reverse_proxy 127.0.0.1:8790 {
		flush_interval -1
	}
}
```

with `OPENUA_ALLOWED_USERS=alice` and `OPENUA_ALLOWED_HOSTS=openua.example.org`. `flush_interval -1` lets the copilot's streamed answer through as it
is written; nginx needs `proxy_buffering off` on `/api/copilot/` for the same reason. Set
`OPENUA_CORS_ORIGINS` only if another site's pages call the API from the browser.

## The online copy

To open the portal from anywhere without exposing your machine, the engine can keep a read-only copy on
Cloudflare Workers fresh by pushing the pages that changed: [`cloudflare/README.md`](../cloudflare/README.md).

## Updating

```bash
git pull && make setup && sudo systemctl restart openua     # or launchctl kickstart -k …
```

The lake keeps its data across updates. A changed catalog or page file can also be loaded without a
restart: `POST /api/reload`.

## Backups

`data/snapshots/` is the source of truth; `openua restore` rebuilds the lake from it. Back up that
folder (and `data/translations.sqlite`, the stored English texts). The DuckDB file itself can always be
rebuilt.
