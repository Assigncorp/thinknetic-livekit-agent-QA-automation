"""The single entrypoint for the QA suite: python main.py [command].

    python main.py                  the whole smoke run, same steps as CI: clean, install, check-env,
                                    setup-checks, agent-call, report
    python main.py test             check-env, setup-checks, agent-call, report (no clean/install)
    python main.py check-env        show settings and sources (.env locally, CI secrets in Actions); fail if missing
    python main.py setup-checks     each assistant's data + mocked LLM checks + log parsing (offline)
    python main.py agent-call       the live LiveKit KB-steps call (KB_SEED / KB_MODEL to pin)
    python main.py report           build report/index.html from the last live call
    python main.py install          uv sync
    python main.py clean            remove report/, report-internal/ and caches

QA_ENV picks the environment (default nonprod): QA_ENV=prod python main.py. Prod's settings start with PROD_.
QA_ASSISTANT picks the assistant, a folder in Assistants/ (default: Etnyre).

Standard library only, so any python3 can start it; the packages are run through uv.
"""

from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent


def run(*cmd: str) -> bool:
    return subprocess.run(cmd, cwd=ROOT, check=False).returncode == 0


def clean() -> bool:
    for name in ("report", "report-internal"):
        shutil.rmtree(ROOT / name, ignore_errors=True)
    for pattern in ("__pycache__", ".pytest_cache"):
        for path in ROOT.rglob(pattern):
            if ".venv" not in path.parts and path.is_dir():
                shutil.rmtree(path, ignore_errors=True)
    (ROOT / "report" / "data").mkdir(parents=True, exist_ok=True)
    print("== clean: previous report and caches removed", flush=True)
    return True


def install() -> bool:
    return run("uv", "sync")


def check_env() -> bool:
    return run("uv", "run", "python", "-m", "Utilities.settings")


def setup_checks() -> bool:
    print("== setup-checks: each assistant's data, mocked LLM checks, log parsing", flush=True)
    return run("uv", "run", "pytest", "-m", "setup_checks")


def agent_call() -> bool:
    print(f"== agent-call: live LiveKit KB-steps call on {os.environ['QA_ENV']}", flush=True)
    (ROOT / "report" / "data").mkdir(parents=True, exist_ok=True)
    return run("uv", "run", "pytest", "-m", "agent_call", "--junitxml=report/data/junit-agent-call.xml")


def report() -> bool:
    return run("uv", "run", "python", "-m", "Utilities.html_report")


def sequence(prepare: bool) -> bool:
    """A missing setting or a failed setup check stops the run before the live call; the report is
    always built, pass or fail, and the result is the run's verdict."""
    os.environ.setdefault("SMOKE_STARTED_AT", datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"))
    ok = (not prepare or (clean() and install())) and check_env() and setup_checks() and agent_call()
    report()
    return ok


def smoke() -> bool:
    ok = sequence(prepare=True)
    print("== smoke PASSED" if ok else "== smoke FAILED", flush=True)
    return ok


COMMANDS = {
    "smoke": smoke,
    "test": lambda: sequence(prepare=False),
    "check-env": check_env,
    "setup-checks": setup_checks,
    "agent-call": agent_call,
    "report": report,
    "install": install,
    "clean": clean,
}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("command", nargs="?", default="smoke", choices=COMMANDS)
    command = parser.parse_args(argv).command

    os.chdir(ROOT)
    os.environ["PYTHONDONTWRITEBYTECODE"] = "1"
    os.environ.setdefault("QA_ENV", "nonprod")
    return 0 if COMMANDS[command]() else 1


if __name__ == "__main__":
    sys.exit(main())
