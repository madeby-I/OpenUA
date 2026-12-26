# Security

## Reporting a vulnerability

Please report security problems privately through GitHub: on this repository, open **Security →
Report a vulnerability** (a private security advisory). Do not open a public issue for them.

Say what you found, how to reproduce it, and what it lets someone do. You will get an answer within a
week. Once a fix is out, the advisory is published with credit to you, unless you prefer otherwise.

The same private channel is right for personal data that OpenUA shows by mistake; see
[docs/DATA_POLICY.md](docs/DATA_POLICY.md).

## What is in scope

- The engine (`openua/`): the read-only SQL guard (one `SELECT`, listed functions only), the Host and
  cross-site checks, the data policy on every read surface, the
  restrictions on DuckDB file and network access, the access rules for costly endpoints.
- The portal (`web/`) and the Cloudflare Worker (`cloudflare/`): the visitor gate, the push endpoint,
  analytics and guest limits.
- A visitor's own API key (`web/js/ownkey.js`): any way it, or a question asked with it, could reach anyone but
  the service it belongs to. How it is meant to work:
  [ARCHITECTURE.md](docs/ARCHITECTURE.md#with-the-visitors-own-key).
- The scripts and the demo dataset, for example a secret or personal data in a file.

The data itself belongs to its publishers; errors in it are bugs to report to them, or as an ordinary
issue here.

## Supported versions

Only the latest release gets fixes.
