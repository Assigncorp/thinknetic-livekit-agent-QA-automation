"""
Which environment and which assistant a run targets, and their settings.

QA_ENV picks the environment: nonprod (the default) or prod. QA_ASSISTANT picks the assistant: the
name of a folder in Assistants/ (the default is DEFAULT_ASSISTANT). Settings live in two places:

    Assistants/<name>/settings.json   its models, and per environment ASSISTANT_SETTINGS: the agent,
                                      product page, test caller and one serial per model. Committed,
                                      so nothing secret goes in it.
    .env / CI secrets                 ENV_SETTINGS: LiveKit credentials, SMS_TEST_PHONE and the OpenAI
                                      key. Use the setting name for nonprod and PROD_ + name for prod.

ANSWER_CHECK picks how the answer and the texted steps are checked:

    keywords        every keyword of smoke.yaml must be said
    keywords+llm    that, and the OpenAI LLM judge against smoke.yaml's expected_steps
    (unset)         keywords

keywords+llm needs OPENAI_API_KEY; keywords never uses it.

A value already in the process environment wins over .env or the assistant configuration. CI passes
secrets this way (.github/workflows/smoke.yml). A blank value counts as unset.

A prod run never takes a nonprod value: a missing PROD_ setting, or an assistant with no "prod" block,
stays missing instead of pointing the prod run at nonprod.

Run as a script (python main.py check-env) it shows where each setting comes from, and exits non-zero when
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
REPORT_INTERNAL = ROOT / "report-internal"  # never published: call and worker logs
CALL_RESULT = REPORT_DATA / "kb-smoke.json"  # the live call writes it, the report reads it
ASSISTANTS = ROOT / "Assistants"  # one folder per assistant: settings.json and smoke.yaml
DOTENV = ROOT / ".env"
DEFAULT = "nonprod"
DEFAULT_ASSISTANT = "Etnyre"  # what a PR, push or scheduled run calls
# The environment whose settings carry no prefix. The repository's LIVEKIT_URL, LIVEKIT_API_KEY,
# LIVEKIT_API_SECRET and SMS_TEST_PHONE secrets are nonprod's.
UNPREFIXED = "nonprod"

CREDENTIALS = ("LIVEKIT_URL", "LIVEKIT_API_KEY", "LIVEKIT_API_SECRET")
# From .env or CI's secrets. SMS_TEST_PHONE is a real number, so it stays out of the repository.
ENV_SETTINGS = (*CREDENTIALS, "SMS_TEST_PHONE", "OPENAI_API_KEY")
# From the assistant's settings.json, with one SERIAL_<model> for each of its models.
ASSISTANT_REQUIRED = ("AGENT_NAME", "APP_BASE_URL", "ORG_SLUG", "PRODUCT_SLUG")
# AGENT_ID is looked up from AGENT_NAME, TEST_CALLER_* default in conftest.py.
ASSISTANT_OPTIONAL = ("AGENT_ID", "TEST_CALLER_NAME", "TEST_CALLER_COMPANY", "TEST_CALLER_PHONE")
ENVIRONMENTS = ("nonprod", "prod")
KEYWORDS, KEYWORDS_LLM = "keywords", "keywords+llm"
ANSWER_CHECKS = (KEYWORDS, KEYWORDS_LLM)
LLM_ONLY = ("OPENAI_API_KEY",)  # needed only when the LLM judge runs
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


def assistants() -> list[str]:
    """Every assistant: the folders in Assistants/ that have a settings.json."""
    return sorted(p.parent.name for p in ASSISTANTS.glob("*/settings.json"))


def assistant() -> str:
    """The assistant this run uses."""
    picked = (os.getenv("QA_ASSISTANT") or "").strip() or DEFAULT_ASSISTANT
    if picked not in (known := assistants()):
        raise SettingsError(f"QA_ASSISTANT={picked!r} is not a folder in Assistants/; use one of: {', '.join(known)}")
    return picked


def smoke_inputs() -> Path:
    """The assistant's question, expected steps, keywords and image."""
    return ASSISTANTS / assistant() / "smoke.yaml"


def _settings_file() -> dict:
    """The assistant's settings.json, checked."""
    where = f"Assistants/{assistant()}/settings.json"
    try:
        data = json.loads((ASSISTANTS / assistant() / "settings.json").read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise SettingsError(f"{where} is not valid JSON: {exc}") from exc
    data = data if isinstance(data, dict) else {}
    if unknown := [k for k in data if k not in ("models", "random_models", *ENVIRONMENTS)]:
        raise SettingsError(f"{where}: unknown {', '.join(unknown)}; use models, random_models, {', '.join(ENVIRONMENTS)}")
    models = data.get("models")
    if not isinstance(models, dict) or not models or not all(isinstance(v, str) for v in models.values()):
        raise SettingsError(f'{where}: "models" must give each model the word that names it, or "" if it has none')
    picks = data.get("random_models", list(models))
    if not isinstance(picks, list) or not picks or any(m not in models for m in picks):
        raise SettingsError(f'{where}: "random_models" must list one or more of: {", ".join(models)}')
    return data


def models() -> dict[str, str]:
    """The assistant's models -> the word in the agent's options that names each ("fixed", "variable")."""
    return _settings_file()["models"]


def random_models() -> list[str]:
    """The models a run picks from when KB_MODEL does not pin one; all of them unless the file lists some."""
    data = _settings_file()
    return data.get("random_models", list(data["models"]))


def answer_check() -> str:
    """keywords or keywords+llm: ANSWER_CHECK; keywords when it is unset."""
    picked = (os.getenv("ANSWER_CHECK") or "").strip().lower()
    if not picked:
        return KEYWORDS
    if picked not in ANSWER_CHECKS:
        raise SettingsError(f"ANSWER_CHECK={picked!r} is not one of: {', '.join(ANSWER_CHECKS)}")
    return picked


def uses_llm() -> bool:
    return answer_check() == KEYWORDS_LLM


def answer_check_source() -> str:
    """Why this run checks answers the way it does, for check-env and the report."""
    if (os.getenv("ANSWER_CHECK") or "").strip():
        return "ANSWER_CHECK"
    return "ANSWER_CHECK unset: the default"


def assistant_required() -> tuple[str, ...]:
    return (*ASSISTANT_REQUIRED, *(f"SERIAL_{model}" for model in models()))


def required() -> tuple[str, ...]:
    """What the live call cannot run without. The OpenAI key only when the LLM judge runs."""
    env = ENV_SETTINGS if uses_llm() else tuple(k for k in ENV_SETTINGS if k not in LLM_ONLY)
    return (*env, *assistant_required())


def all_settings() -> tuple[str, ...]:
    return (*ENV_SETTINGS, *assistant_required(), *ASSISTANT_OPTIONAL)


def _assistant_settings() -> dict[str, str]:
    """The assistant's settings for this environment; none if it has no block for it."""
    values = _settings_file().get(name(), {})
    where, known = f"Assistants/{assistant()}/settings.json, {name()}", (*assistant_required(), *ASSISTANT_OPTIONAL)
    if unknown := [k for k in values if k not in known]:
        raise SettingsError(f"{where}: {', '.join(unknown)} is not an assistant setting; use {', '.join(known)}")
    if not_text := [k for k, v in values.items() if not isinstance(v, str)]:
        raise SettingsError(f"{where}: {', '.join(not_text)} must be text in double quotes")
    return values


def _dotenv() -> dict[str, str | None]:
    return dotenv_values(DOTENV) if not in_ci() and DOTENV.is_file() else {}


def load() -> dict[str, str]:
    """Load process, .env, and assistant settings without overwriting process values."""
    os.environ["QA_ENV"] = name()
    dotenv = _dotenv()
    os.environ["QA_ASSISTANT"] = assistant()
    candidates = {
        key: (dotenv.get(setting_name(key)), f".env {setting_name(key)}")
        for key in ENV_SETTINGS
    }
    candidates |= {
        key: (dotenv.get(key), ".env")
        for key in ("KB_SEED", "KB_MODEL", "KB_RETRIES", "ANSWER_CHECK")
    }
    candidates |= {k: (v, "settings.json") for k, v in _assistant_settings().items()}
    known = all_settings()
    origin = {key: "process environment" for key in known if os.getenv(key)}
    for key, (value, source) in candidates.items():
        if os.getenv(key):
            origin[key] = "process environment"
        elif value:
            os.environ[key] = value
            origin[key] = source
    return {k: v for k, v in origin.items() if k in known}


def missing(keys: Iterable[str] | None = None) -> list[str]:
    return [k for k in (required() if keys is None else keys) if not os.getenv(k)]


def in_ci() -> bool:
    """A GitHub Actions run: ENV_SETTINGS come from repository secrets, not .env."""
    return os.getenv("GITHUB_ACTIONS") == "true"


def how_to_set(keys: list[str]) -> str:
    """Where to set missing settings for this run: settings.json, CI secrets, or .env."""
    steps = []
    if names := ", ".join(setting_name(k) for k in keys if k in ENV_SETTINGS):
        steps.append(f"set the repository secret(s) {names} (Settings > Secrets and variables > Actions)" if in_ci()
                     else f"set {names} in .env")
    if names := ", ".join(k for k in keys if k not in ENV_SETTINGS):
        steps.append(f"set {names} in Assistants/{assistant()}/settings.json under {name()}")
    return "; ".join(steps)


def main() -> int:
    """python main.py check-env: each setting, its value and where it came from."""
    try:
        origin = load()
    except SettingsError as exc:
        print(f"== env: {exc}")
        return 1
    env, ci = name(), in_ci()
    print(f"== env: {env}, assistant: {os.environ['QA_ASSISTANT']}")
    try:
        print(f"== answer check: {answer_check()} ({answer_check_source()})")
    except SettingsError as exc:
        print(f"== env: {exc}")
        return 1
    for key in all_settings():
        value = os.getenv(key, "")
        shown = "set" if value and key in SECRETS else (value or "-")
        source = origin.get(key) or "process environment"
        if ci and source == "process environment" and key in ENV_SETTINGS:
            source = f"secret {setting_name(key)}"
        where = source if value else ("MISSING" if key in required() else "")
        print(f"   {key:<20} {shown:<45} {where}")
    if absent := missing():
        print(f"== env: {len(absent)} setting(s) missing for {env}: {how_to_set(absent)}")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
