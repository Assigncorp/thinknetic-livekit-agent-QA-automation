SHELL := /bin/bash
export PYTHONDONTWRITEBYTECODE := 1

# The source folders are namespace packages at the repository root.
PY := PYTHONPATH=. uv run python

# The environment the live call targets: nonprod or prod (PROD_...).
export QA_ENV ?= nonprod

.PHONY: help smoke test install clean check-env setup-checks agent-call report

help:
	@echo "make smoke        - the whole smoke run, same steps as CI: clean, install, check-env, setup-checks, agent-call, report"
	@echo "make test         - check-env, setup-checks, agent-call, report (no clean/install)"
	@echo "make check-env    - show settings and sources (.env locally, CI secrets in Actions); fail if missing"
	@echo "make setup-checks - each assistant's data + mocked LLM checks + log parsing (offline); results show here only"
	@echo "make agent-call   - the live LiveKit KB-steps call (KB_SEED / KB_MODEL to pin)"
	@echo "make report       - build report/index.html from the last live call"
	@echo ""
	@echo "QA_ENV picks the environment (default nonprod): QA_ENV=prod make smoke. Prod's settings start with PROD_."
	@echo "QA_ASSISTANT picks the assistant, a folder in Assistants/ (default: Etnyre)."

# The sequence. A missing setting or a failed setup check stops the run before the live call;
# the report is always built, pass or fail, and the exit code is the run's verdict.
smoke:
	@export SMOKE_STARTED_AT=$$(date -u +%Y-%m-%dT%H:%M:%SZ); status=0; \
	$(MAKE) --no-print-directory clean && $(MAKE) --no-print-directory install \
		&& $(MAKE) --no-print-directory check-env || status=1; \
	if [ $$status -eq 0 ]; then $(MAKE) --no-print-directory setup-checks || status=1; fi; \
	if [ $$status -eq 0 ]; then $(MAKE) --no-print-directory agent-call || status=1; fi; \
	$(MAKE) --no-print-directory report; \
	if [ $$status -eq 0 ]; then echo "== smoke PASSED"; else echo "== smoke FAILED"; fi; exit $$status

test:
	@export SMOKE_STARTED_AT=$$(date -u +%Y-%m-%dT%H:%M:%SZ); status=0; \
	$(MAKE) --no-print-directory check-env || status=1; \
	if [ $$status -eq 0 ]; then $(MAKE) --no-print-directory setup-checks || status=1; fi; \
	if [ $$status -eq 0 ]; then $(MAKE) --no-print-directory agent-call || status=1; fi; \
	$(MAKE) --no-print-directory report; exit $$status

clean:
	@rm -rf report report-internal; \
	find . -type d \( -name __pycache__ -o -name .pytest_cache \) -not -path "*/.venv/*" -prune -exec rm -rf {} + 2>/dev/null; \
	mkdir -p report/data; echo "== clean: previous report and caches removed"

install:
	uv sync

check-env:
	@$(PY) -m Utilities.settings

setup-checks:
	@echo "== setup-checks: each assistant's data, mocked LLM checks, log parsing"
	uv run pytest -m setup_checks

agent-call:
	@echo "== agent-call: live LiveKit KB-steps call on $(QA_ENV)"
	@mkdir -p report/data
	uv run pytest -m agent_call --junitxml=report/data/junit-agent-call.xml

report:
	@$(PY) -m Utilities.html_report
