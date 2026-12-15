SHELL := /bin/bash
export PYTHONDONTWRITEBYTECODE := 1

# The package is run from src/, not installed.
PY := PYTHONPATH=src uv run python

# The environment the live call targets: nonprod (settings without a prefix in .env) or prod (PROD_...).
export QA_ENV ?= nonprod

.PHONY: help smoke test install clean check-env unit kb report

help:
	@echo "make smoke       - the whole smoke run, same steps as CI: clean, install, check-env, unit, kb, report"
	@echo "make test        - check-env, unit, kb, report (no clean/install)"
	@echo "make check-env   - show the environment's settings and where each comes from; fails if one is missing"
	@echo "make unit        - test_data/smoke.yaml + keyword check + log parsing (offline); results go to report-internal/"
	@echo "make kb          - the live LiveKit KB-steps call (KB_SEED / KB_MODEL to pin)"
	@echo "make report      - build report/index.html (management) and report-internal/index.html (unit checks)"
	@echo ""
	@echo "QA_ENV picks the environment (default nonprod): QA_ENV=prod make smoke. Prod's settings start with PROD_."
	@echo "QA_ASSISTANT picks the assistant, an entry of test_data/assistants.json (default: the first)."

# The sequence. A missing setting or a unit failure stops the run before the live call;
# the report is always built, pass or fail, and the exit code is the run's verdict.
smoke:
	@export SMOKE_STARTED_AT=$$(date -u +%Y-%m-%dT%H:%M:%SZ); status=0; \
	$(MAKE) --no-print-directory clean && $(MAKE) --no-print-directory install \
		&& $(MAKE) --no-print-directory check-env || status=1; \
	if [ $$status -eq 0 ]; then $(MAKE) --no-print-directory unit || status=1; fi; \
	if [ $$status -eq 0 ]; then $(MAKE) --no-print-directory kb || status=1; fi; \
	$(MAKE) --no-print-directory report; \
	if [ $$status -eq 0 ]; then echo "== smoke PASSED"; else echo "== smoke FAILED"; fi; exit $$status

test:
	@export SMOKE_STARTED_AT=$$(date -u +%Y-%m-%dT%H:%M:%SZ); status=0; \
	$(MAKE) --no-print-directory check-env || status=1; \
	if [ $$status -eq 0 ]; then $(MAKE) --no-print-directory unit || status=1; fi; \
	if [ $$status -eq 0 ]; then $(MAKE) --no-print-directory kb || status=1; fi; \
	$(MAKE) --no-print-directory report; exit $$status

clean:
	@rm -rf report report-internal; \
	find . -type d \( -name __pycache__ -o -name .pytest_cache \) -not -path "*/.venv/*" -prune -exec rm -rf {} + 2>/dev/null; \
	mkdir -p report/data; echo "== clean: previous report and caches removed"

install:
	uv sync

check-env:
	@$(PY) -m livekit_qa.settings

unit:
	@echo "== unit: test_data/smoke.yaml, keyword check, log parsing"
	@mkdir -p report-internal
	uv run pytest -m offline --junitxml=report-internal/junit-unit.xml

kb:
	@echo "== kb: live LiveKit KB-steps call on $(QA_ENV)"
	@mkdir -p report/data
	uv run pytest -m live --junitxml=report/data/junit-kb.xml

report:
	@$(PY) -m livekit_qa.html_report
