"""Where a run's settings come from: test_data/assistants.json, and .env or CI's secrets. Offline."""

from __future__ import annotations

import json
import os
from pathlib import Path

import pytest
import yaml

from livekit_qa import settings

pytestmark = pytest.mark.offline

WORKFLOW = settings.ROOT / ".github" / "workflows" / "smoke.yml"


@pytest.fixture
def clean(monkeypatch):
    """No setting in the process environment; the originals come back after the test."""
    for key in (*settings.ALL, "QA_ENV", "QA_ASSISTANT", "KB_SEED", "GITHUB_ACTIONS"):
        monkeypatch.setenv(key, "")
    return monkeypatch


def _dotenv(tmp_path: Path, monkeypatch, body: str) -> None:
    path = tmp_path / ".env"
    path.write_text(body, encoding="utf-8")
    monkeypatch.setattr(settings, "DOTENV", path)


def _assistants(tmp_path: Path, monkeypatch, entries: dict) -> None:
    path = tmp_path / "assistants.json"
    path.write_text(json.dumps(entries), encoding="utf-8")
    monkeypatch.setattr(settings, "ASSISTANTS", path)


@pytest.mark.parametrize(("qa_env", "name"), [("", "LIVEKIT_URL"), ("nonprod", "LIVEKIT_URL"),
                                              ("NONPROD", "LIVEKIT_URL"), ("prod", "PROD_LIVEKIT_URL")])
def test_nonprod_names_have_no_prefix_and_prods_start_with_prod(clean, qa_env, name):
    clean.setenv("QA_ENV", qa_env)
    assert settings.setting_name("LIVEKIT_URL") == name


def test_nonprod_reads_the_unprefixed_lines(clean, tmp_path):
    _dotenv(tmp_path, clean, "LIVEKIT_URL=wss://nonprod\nPROD_LIVEKIT_URL=wss://prod\nKB_SEED=7\n")
    origin = settings.load()
    assert (os.environ["LIVEKIT_URL"], os.environ["KB_SEED"]) == ("wss://nonprod", "7")
    assert origin["LIVEKIT_URL"] == ".env LIVEKIT_URL"


def test_prod_reads_prod_lines_and_never_falls_back_to_nonprod(clean, tmp_path):
    _dotenv(tmp_path, clean, "LIVEKIT_URL=wss://nonprod\nSMS_TEST_PHONE=2125550100\nPROD_LIVEKIT_URL=wss://prod\n")
    clean.setenv("QA_ENV", "prod")
    settings.load()
    assert os.environ["LIVEKIT_URL"] == "wss://prod"
    assert "SMS_TEST_PHONE" in settings.missing()  # PROD_SMS_TEST_PHONE is not set; nonprod's is never used


def test_the_process_environment_wins_over_env(clean, tmp_path):
    _dotenv(tmp_path, clean, "LIVEKIT_URL=wss://from-dotenv\n")
    clean.setenv("LIVEKIT_URL", "wss://from-ci")
    assert settings.load()["LIVEKIT_URL"] == "process environment"
    assert os.environ["LIVEKIT_URL"] == "wss://from-ci"


@pytest.mark.parametrize(("qa_env", "ci", "expected"), [
    ("nonprod", "", "set SMS_TEST_PHONE in .env; set ORG_SLUG in test_data/assistants.json under one > nonprod"),
    ("prod", "", "set PROD_SMS_TEST_PHONE in .env; set ORG_SLUG in test_data/assistants.json under one > prod"),
    ("nonprod", "true", "set the repository secret(s) SMS_TEST_PHONE (Settings"),
    ("prod", "true", "set the repository secret(s) PROD_SMS_TEST_PHONE (Settings"),
])
def test_a_missing_setting_is_named_where_it_is_set(clean, tmp_path, qa_env, ci, expected):
    _assistants(tmp_path, clean, {"one": {}})
    clean.setenv("QA_ENV", qa_env)
    clean.setenv("GITHUB_ACTIONS", ci)
    assert settings.how_to_set(["SMS_TEST_PHONE", "ORG_SLUG"]).startswith(expected)


def _settings_step() -> dict:
    steps = yaml.safe_load(WORKFLOW.read_text(encoding="utf-8"))["jobs"]["qa"]["steps"]
    return next(s for s in steps if s.get("name", "").startswith("Read the environment's settings"))


def test_ci_reads_every_setting_by_its_name():
    step = _settings_step()
    assert set(step["env"]) == set(settings.ENV_SETTINGS)
    for key, expr in step["env"].items():
        assert expr == f"${{{{ secrets[format('{{0}}{key}', env.QA_PREFIX)] }}}}"
    loop = step["run"].split("for name in", 1)[1].split("; do", 1)[0].replace("\\", " ").split()
    assert sorted(loop) == sorted(settings.ENV_SETTINGS)  # and every one is passed on to the later steps


def test_ci_prefix_matches_the_names_in_env():
    qa_env = yaml.safe_load(WORKFLOW.read_text(encoding="utf-8"))["jobs"]["qa"]["env"]
    assert qa_env["QA_PREFIX"] == "${{ inputs.environment == 'PROD' && 'PROD_' || '' }}"


def test_the_ci_dropdown_lists_the_assistants_of_the_json():
    workflow = yaml.load(WORKFLOW.read_text(encoding="utf-8"), Loader=yaml.BaseLoader)  # keeps "on" a string
    dropdown = workflow["on"]["workflow_dispatch"]["inputs"]["assistant"]
    assert dropdown["options"] == list(settings.assistants())
    assert dropdown["default"] == dropdown["options"][0]  # what a PR, push or scheduled run uses


def test_every_committed_assistant_is_complete(clean, tmp_path):
    _dotenv(tmp_path, clean, "")
    for picked, environments in settings.assistants().items():
        assert environments and set(environments) <= {"nonprod", "prod"}, picked
        for env in environments:
            for key in settings.ALL:
                clean.setenv(key, "")
            clean.setenv("QA_ASSISTANT", picked)
            clean.setenv("QA_ENV", env)
            settings.load()
            assert settings.missing() == list(settings.ENV_SETTINGS), f"{picked} > {env}"
            assert len({os.environ[f"SERIAL_{m}"] for m in settings.MODELS}) == len(settings.MODELS)


def test_qa_assistant_picks_the_entry_and_the_first_is_the_default(clean, tmp_path):
    _dotenv(tmp_path, clean, "")
    _assistants(tmp_path, clean, {"one": {"nonprod": {"AGENT_NAME": "agent-1"}}, "two": {"nonprod": {"AGENT_NAME": "agent-2"}}})
    assert settings.load()["AGENT_NAME"] == "assistants.json"
    assert (os.environ["QA_ASSISTANT"], os.environ["AGENT_NAME"]) == ("one", "agent-1")
    clean.setenv("AGENT_NAME", "")
    clean.setenv("QA_ASSISTANT", "two")
    settings.load()
    assert os.environ["AGENT_NAME"] == "agent-2"


def test_an_assistant_setting_in_env_is_ignored(clean, tmp_path):
    _dotenv(tmp_path, clean, "AGENT_NAME=old-agent\nSERIAL_FHRC28=K1\n")
    _assistants(tmp_path, clean, {"one": {"nonprod": {"AGENT_NAME": "agent-1", "SERIAL_FHRC28": "K2"}}})
    settings.load()
    assert (os.environ["AGENT_NAME"], os.environ["SERIAL_FHRC28"]) == ("agent-1", "K2")


def test_the_process_environment_wins_over_the_json(clean, tmp_path):
    _dotenv(tmp_path, clean, "")
    clean.setenv("AGENT_NAME", "agent-for-one-run")
    settings.load()
    assert os.environ["AGENT_NAME"] == "agent-for-one-run"


def test_prod_never_uses_an_assistants_nonprod_block(clean, tmp_path):
    _dotenv(tmp_path, clean, "")
    _assistants(tmp_path, clean, {"one": {"nonprod": {"AGENT_NAME": "agent-1"}}})
    clean.setenv("QA_ENV", "prod")
    settings.load()
    assert set(settings.missing()) == set(settings.REQUIRED)


@pytest.mark.parametrize(("picked", "block", "message"), [
    ("three", {}, "QA_ASSISTANT='three' is not in assistants.json; use one of: one"),
    ("one", {"AGENT_NAEM": "x"}, "AGENT_NAEM is not an assistant setting"),
    ("one", {"LIVEKIT_API_KEY": "x"}, "LIVEKIT_API_KEY is not an assistant setting"),  # a secret never goes in the JSON
    ("one", {"TEST_CALLER_PHONE": 4805550142}, "TEST_CALLER_PHONE must be text in double quotes"),
])
def test_a_bad_entry_stops_the_run(clean, tmp_path, picked, block, message):
    _dotenv(tmp_path, clean, "")
    _assistants(tmp_path, clean, {"one": {"nonprod": block}})
    clean.setenv("QA_ASSISTANT", picked)
    with pytest.raises(settings.SettingsError, match=message):
        settings.load()


def test_no_ci_script_has_an_input_pasted_into_it():
    steps = yaml.safe_load(WORKFLOW.read_text(encoding="utf-8"))["jobs"]["qa"]["steps"]
    assert [s.get("name") for s in steps if "inputs." in s.get("run", "")] == []
