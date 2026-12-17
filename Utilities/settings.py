"""
Which environment and which assistant a run targets, and their settings.

QA_ENV picks the environment: nonprod (the default) or prod. QA_ASSISTANT picks the assistant: an
entry of test_data/assistants.json (the default is the first one). Settings live in two places:

    test_data/assistants.json    ASSISTANT_SETTINGS: the agent, its product, the test caller and the
                                 serials, under assistant > environment. Committed, so nothing
                                 secret goes in it.
    .env / CI secrets            ENV_SETTINGS: LiveKit credentials, SMS_TEST_PHONE and the OpenAI
                                 key. Use the setting name for nonprod and PROD_ + name for prod.

A value already in the process environment wins over .env or the assistant configuration. CI passes
secrets this way (.github/workflows/smoke.yml). A blank value counts as unset.

A prod run never takes a nonprod value: a missing PROD_ setting, or an assistant with no "prod" block,
stays missing instead of pointing the prod run at nonprod.

Run as a script (make check-env) it shows where each setting comes from, and exits non-zero when
one the live call needs is missing, so CI fails before the call instead of skipping it. Secrets
are shown as "set", never printed.
"""

from __future__ import annotations

import json
import os
import sys
from collections.abc import Iterable
from pathlib import Path

from dotenv import dotenv_values

ROOT = Path(__file__).resolve().parents[1]
REPORT = ROOT / "report"  # published: the call report
REPORT_DATA = REPORT / "data"
REPORT_INTERNAL = ROOT / "report-internal"  # never published: unit checks, call and worker logs
CALL_RESULT = REPORT_DATA / "kb-smoke.json"  # the live call writes it, the report reads it
SMOKE_INPUTS = ROOT / "test_data" / "smoke.yaml"
ASSISTANTS = ROOT / "test_data" / "assistants.json"
DOTENV = ROOT / ".env"
DEFAULT = "nonprod"
# The environment whose settings carry no prefix. The repository's LIVEKIT_URL, LIVEKIT_API_KEY,
# LIVEKIT_API_SECRET and SMS_TEST_PHONE secrets are nonprod's.
UNPREFIXED = "nonprod"

MODELS = ("FHRC28", "FHRC36", "VHRS28", "VHRS36")  # the four classifications (machine models)

CREDENTIALS = ("LIVEKIT_URL", "LIVEKIT_API_KEY", "LIVEKIT_API_SECRET")
# From .env or CI's secrets. SMS_TEST_PHONE is a real number, so it stays out of the repository.
ENV_SETTINGS = (*CREDENTIALS, "SMS_TEST_PHONE", "OPENAI_API_KEY")
# From test_data/assistants.json.
ASSISTANT_REQUIRED = (
    "AGENT_NAME", "APP_BASE_URL", "ORG_SLUG", "PRODUCT_SLUG",
    *(f"SERIAL_{model}" for model in MODELS),
)
# The optional ones: AGENT_ID is looked up from AGENT_NAME, TEST_CALLER_* default in tests/conftest.py.
ASSISTANT_SETTINGS = (*ASSISTANT_REQUIRED, "AGENT_ID", "TEST_CALLER_NAME", "TEST_CALLER_COMPANY", "TEST_CALLER_PHONE")
# What the live call cannot run without.
REQUIRED = (*ENV_SETTINGS, *ASSISTANT_REQUIRED)
ALL = (*ENV_SETTINGS, *ASSISTANT_SETTINGS)
# Never printed.
SECRETS = frozenset({"LIVEKIT_API_KEY", "LIVEKIT_API_SECRET", "SMS_TEST_PHONE", "OPENAI_API_KEY"})


class SettingsError(ValueError):
    pass


def name() -> str:
    return (os.getenv("QA_ENV") or DEFAULT).strip().lower()


def prefix() -> str:
    """'' for nonprod, 'PROD_' for prod."""
    return "" if name() == UNPREFIXED else name().upper() + "_"


def setting_name(key: str) -> str:
    """The name an ENV_SETTINGS setting has for this environment, .env and CI secrets."""
    return prefix() + key


def assistants() -> dict[str, dict[str, dict[str, str]]]:
    """test_data/assistants.json: assistant -> environment -> settings."""
    try:
        entries = json.loads(ASSISTANTS.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise SettingsError(f"{ASSISTANTS.name} is not valid JSON: {exc}") from exc
    if not isinstance(entries, dict) or not entries:
        raise SettingsError(f"{ASSISTANTS.name} must have at least one assistant")
    return entries


def assistant() -> str:
    """The entry of test_data/assistants.json this run uses."""
    entries = assistants()
    picked = (os.getenv("QA_ASSISTANT") or "").strip() or next(iter(entries))
    if picked not in entries:
        raise SettingsError(f"QA_ASSISTANT={picked!r} is not in {ASSISTANTS.name}; use one of: {', '.join(entries)}")
    return picked


def _assistant_settings(picked: str) -> dict[str, str]:
    """The picked assistant's settings for this environment; none if it has no block for it."""
    values = assistants()[picked].get(name(), {})
    where = f"{ASSISTANTS.name}, {picked} > {name()}"
    if unknown := [k for k in values if k not in ASSISTANT_SETTINGS]:
        raise SettingsError(f"{where}: {', '.join(unknown)} is not an assistant setting; use {', '.join(ASSISTANT_SETTINGS)}")
    if not_text := [k for k, v in values.items() if not isinstance(v, str)]:
        raise SettingsError(f"{where}: {', '.join(not_text)} must be text in double quotes")
    return values


def _dotenv() -> dict[str, str | None]:
    return dotenv_values(DOTENV) if not in_ci() and DOTENV.is_file() else {}


def load() -> dict[str, str]:
    """Load process, .env, and assistant settings without overwriting process values."""
    os.environ["QA_ENV"] = name()
    dotenv = _dotenv()
    picked = os.environ["QA_ASSISTANT"] = assistant()
    candidates = {
        key: (dotenv.get(setting_name(key)), f".env {setting_name(key)}")
        for key in ENV_SETTINGS
    }
    candidates |= {
        key: (dotenv.get(key), ".env")
        for key in ("KB_SEED", "KB_MODEL", "KB_RETRIES")
    }
    candidates |= {k: (v, ASSISTANTS.name) for k, v in _assistant_settings(picked).items()}
    origin = {key: "process environment" for key in ALL if os.getenv(key)}
    for key, (value, source) in candidates.items():
        if os.getenv(key):
            origin[key] = "process environment"
        elif value:
            os.environ[key] = value
            origin[key] = source
    return {k: v for k, v in origin.items() if k in ALL}


def missing(keys: Iterable[str] = REQUIRED) -> list[str]:
    return [k for k in keys if not os.getenv(k)]


def in_ci() -> bool:
    """A GitHub Actions run: ENV_SETTINGS come from repository secrets, not .env."""
    return os.getenv("GITHUB_ACTIONS") == "true"


def how_to_set(keys: list[str]) -> str:
    """Where to set missing settings for this run: assistants.json, CI secrets, or .env."""
    steps = []
    if names := ", ".join(setting_name(k) for k in keys if k in ENV_SETTINGS):
        steps.append(f"set the repository secret(s) {names} (Settings > Secrets and variables > Actions)" if in_ci()
                     else f"set {names} in .env")
    if names := ", ".join(k for k in keys if k in ASSISTANT_SETTINGS):
        steps.append(f"set {names} in test_data/{ASSISTANTS.name} under {assistant()} > {name()}")
    return "; ".join(steps)


def main() -> int:
    """make check-env: each setting, its value and where it came from."""
    try:
        origin = load()
    except SettingsError as exc:
        print(f"== env: {exc}")
        return 1
    env, ci = name(), in_ci()
    print(f"== env: {env}, assistant: {os.environ['QA_ASSISTANT']}")
    for key in ALL:
        value = os.getenv(key, "")
        shown = "set" if value and key in SECRETS else (value or "-")
        source = origin.get(key) or "process environment"
        if ci and source == "process environment" and key in ENV_SETTINGS:
            source = f"secret {setting_name(key)}"
        where = source if value else ("MISSING" if key in REQUIRED else "")
        print(f"   {key:<20} {shown:<45} {where}")
    if absent := missing():
        print(f"== env: {len(absent)} setting(s) missing for {env}: {how_to_set(absent)}")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
