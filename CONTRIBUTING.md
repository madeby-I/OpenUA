# Contributing

Thank you for helping. The most useful contributions are new sources, fixes for sources that broke,
and corrections to how pages read in Ukrainian or English.

## Set up

```bash
make setup     # .venv with OpenUA and its dev tools (Python 3.12+)
make demo      # the portal on bundled sample data, http://127.0.0.1:8790/
make test      # Python tests, and JavaScript tests if node is installed
make lint      # ruff
```

The Worker's tests need `npm install` in `cloudflare/` first. `make coverage` shows test coverage of
`openua/`.

## Ways to help

- **Add a source.** One JSON entry; [docs/ADDING_A_SOURCE.md](docs/ADDING_A_SOURCE.md) shows how to try
  it on a scratch lake. Say in the pull request where the licence is stated.
- **Fix a broken source.** `scripts/pull_report.py` on a running install lists failing sources by cause.
- **Improve a page.** Pages live in `views/*.json`: SQL plus labels in both languages.
  `scripts/check_views.py` runs them against a running server; [docs/DESIGN.md](docs/DESIGN.md) says how
  pages should read.
- **Report personal data or a security problem** privately, as [SECURITY.md](SECURITY.md) explains.

## Pull requests

- Write the test first for a change in behaviour, and keep `make test` and `make lint` clean.
- Keep changes small and focused; one pull request, one purpose.
- Commit messages follow Conventional Commits: `feat:`, `fix:`, `docs:`, `test:`, `refactor:`, `chore:`.
- Text people see is plain, short and in both languages: no field names, ids or SQL on a page.
- A source with personal data needs an entry in `catalog/policy.json`; `tests/test_policy_catalog.py`
  checks it.
- Regenerate what is generated: `make docs` (sources, keys, licences, the numbers in the docs).
- Before a release, `make check-public` must find nothing.

## Code style

Python 3.12, ruff with the rules in `pyproject.toml`, type hints on public functions, small modules.
Vanilla JavaScript in `web/` with no build step; escape every value that comes from data.

Everyone taking part follows the [Code of Conduct](CODE_OF_CONDUCT.md).
