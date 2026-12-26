# OpenUA. `make setup && make demo` gives a working portal on http://127.0.0.1:8790/ without keys.
# The newest Python 3.12+ on PATH; override with `make setup PYTHON=/path/to/python3.12`.
PYTHON ?= $(shell command -v python3.14 || command -v python3.13 || command -v python3.12 || echo python3)
VENV   := .venv
PY     := $(VENV)/bin/python
OPENUA := $(VENV)/bin/openua
NODE   ?= node

.PHONY: help setup demo serve test test-py test-js lint coverage validate list fetch-all probe check-public docs

help:
	@echo "make setup        create .venv and install OpenUA with its dev tools (Python 3.12+)"
	@echo "make demo         serve the portal from the bundled sample data (no keys, no pulls)"
	@echo "make serve        serve the portal on your own lake, scheduler on (pulls live data)"
	@echo "make test         Python and JavaScript tests"
	@echo "make lint         ruff"
	@echo "make coverage     tests with a coverage report for openua/"
	@echo "make check-public scan the tree and the git history for private strings and secrets"
	@echo "make docs         regenerate the generated docs (sources, keys, licences, facts)"

$(PY):
	@$(PYTHON) -c 'import sys; sys.exit(0 if sys.version_info >= (3, 12) else "OpenUA needs Python 3.12 or newer: make setup PYTHON=python3.12")'
	$(PYTHON) -m venv $(VENV)

setup: $(PY)
	$(PY) -m pip install --quiet --upgrade pip
	$(PY) -m pip install --quiet -e ".[dev]"
	@echo "ready: make demo"

demo: $(PY)
	$(OPENUA) demo

serve: $(PY)
	$(OPENUA) serve

test: test-py test-js

test-py: $(PY)
	$(PY) -m pytest -q

test-js:
	@command -v $(NODE) >/dev/null || { echo "node not found: skipping the JavaScript tests"; exit 0; }; \
	$(NODE) --test tests/js/*.test.mjs && \
	if [ -d cloudflare/node_modules ]; then (cd cloudflare && $(NODE) --test test/*.test.js); \
	else echo "cloudflare/node_modules missing: run 'npm install' in cloudflare/ for the Worker tests"; fi

lint: $(PY)
	$(VENV)/bin/ruff check .

coverage: $(PY)
	$(PY) -m pytest -q --cov=openua --cov-report=term

validate list fetch-all probe: $(PY)
	@case $@ in fetch-all) $(OPENUA) fetch --all ;; *) $(OPENUA) $@ ;; esac

check-public: $(PY)
	$(PY) scripts/check_public.py --history

docs: $(PY)
	$(PY) scripts/gen_sources_md.py
	$(PY) scripts/gen_licenses_md.py
	$(PY) scripts/facts.py
