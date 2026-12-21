"""Before a call: the settings, and each assistant's question, models and serials. Offline."""

from __future__ import annotations

import json
import os
from pathlib import Path

import pytest
import yaml

from Utilities import config as smoke_inputs
from Utilities import settings

pytestmark = pytest.mark.setup_checks


# ---------------------------------------------------------------------------
# Settings: .env, CI secrets and the assistant's settings.json
# ---------------------------------------------------------------------------

WORKFLOW = settings.ROOT / ".github" / "workflows" / "smoke.yml"


@pytest.fixture
def clean(monkeypatch):
    """No setting in the process environment; the originals come back after the test."""
    for key in (*settings.all_settings(), "SERIAL_M1", "QA_ENV", "QA_ASSISTANT", "KB_SEED", "GITHUB_ACTIONS", "ANSWER_CHECK"):
        monkeypatch.setenv(key, "")
    return monkeypatch


def _dotenv(tmp_path: Path, monkeypatch, body: str) -> None:
    path = tmp_path / ".env"
    path.write_text(body, encoding="utf-8")
    monkeypatch.setattr(settings, "DOTENV", path)


def _assistants(tmp_path: Path, monkeypatch, entries: dict) -> None:
    """Assistants/ with only these, each with one model, M1; the first is the default."""
    for folder, data in entries.items():
        (tmp_path / "Assistants" / folder).mkdir(parents=True)
        (tmp_path / "Assistants" / folder / "settings.json").write_text(json.dumps({"models": {"M1": ""}, **data}), encoding="utf-8")
    monkeypatch.setattr(settings, "ASSISTANTS", tmp_path / "Assistants")
    monkeypatch.setattr(settings, "DEFAULT_ASSISTANT", next(iter(entries)))


@pytest.mark.parametrize(("qa_env", "key", "name"), [
    ("", "LIVEKIT_URL", "LIVEKIT_URL"), ("nonprod", "LIVEKIT_URL", "LIVEKIT_URL"),
    ("NONPROD", "LIVEKIT_URL", "LIVEKIT_URL"), ("prod", "LIVEKIT_URL", "PROD_LIVEKIT_URL"),
    ("prod", "OPENAI_API_KEY", "PROD_OPENAI_API_KEY"),
])
def test_nonprod_names_have_no_prefix_and_prods_start_with_prod(clean, qa_env, key, name):
    clean.setenv("QA_ENV", qa_env)
    assert settings.setting_name(key) == name


def test_nonprod_reads_dotenv_settings(clean, tmp_path, monkeypatch):
    _dotenv(tmp_path, monkeypatch,
            "LIVEKIT_URL=wss://nonprod\nOPENAI_API_KEY=test-key\nKB_SEED=7\nAGENT_NAME=ignored-agent\n")
    origin = settings.load()
    assert os.environ["LIVEKIT_URL"] == "wss://nonprod"
    assert os.environ["OPENAI_API_KEY"] == "test-key"
    assert origin["OPENAI_API_KEY"] == ".env OPENAI_API_KEY"
    assert os.environ["KB_SEED"] == "7"
    assert os.environ["AGENT_NAME"] == "thinknetic-agents-nonprod"
    assert origin["LIVEKIT_URL"] == ".env LIVEKIT_URL"


def test_prod_reads_prod_dotenv_values_and_never_falls_back_to_nonprod(clean, tmp_path, monkeypatch):
    _dotenv(tmp_path, monkeypatch,
            "LIVEKIT_URL=wss://nonprod\nSMS_TEST_PHONE=2125550100\nPROD_LIVEKIT_URL=wss://prod\n")
    clean.setenv("QA_ENV", "prod")
    settings.load()
    assert os.environ["LIVEKIT_URL"] == "wss://prod"
    assert "SMS_TEST_PHONE" in settings.missing()  # PROD_SMS_TEST_PHONE is not set; nonprod's is never used


def test_the_process_environment_wins_over_dotenv(clean, tmp_path, monkeypatch):
    _dotenv(tmp_path, monkeypatch, "LIVEKIT_URL=wss://from-dotenv\n")
    clean.setenv("LIVEKIT_URL", "wss://from-ci")
    assert settings.load()["LIVEKIT_URL"] == "process environment"
    assert os.environ["LIVEKIT_URL"] == "wss://from-ci"


def test_ci_does_not_read_local_dotenv(clean, tmp_path, monkeypatch):
    _dotenv(tmp_path, monkeypatch, "LIVEKIT_URL=wss://local-file\n")
    clean.setenv("GITHUB_ACTIONS", "true")
    assert settings._dotenv() == {}


@pytest.mark.parametrize(("qa_env", "ci", "expected"), [
    ("nonprod", "", "set SMS_TEST_PHONE in .env; set ORG_SLUG in Assistants/one/settings.json under nonprod"),
    ("prod", "", "set PROD_SMS_TEST_PHONE in .env; set ORG_SLUG in Assistants/one/settings.json under prod"),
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


def test_the_ci_dropdown_lists_every_assistant():
    workflow = yaml.load(WORKFLOW.read_text(encoding="utf-8"), Loader=yaml.BaseLoader)  # keeps "on" a string
    dropdown = workflow["on"]["workflow_dispatch"]["inputs"]["assistant"]
    assert dropdown["options"] == settings.assistants()
    assert dropdown["default"] == settings.DEFAULT_ASSISTANT  # what a PR, push or scheduled run uses


@pytest.mark.parametrize("picked", settings.assistants())
def test_every_assistant_is_complete(clean, tmp_path, picked):
    """A new folder in Assistants/ is checked here without adding a test."""
    _dotenv(tmp_path, clean, "")
    environments = [e for e in settings.ENVIRONMENTS
                    if e in json.loads((settings.ASSISTANTS / picked / "settings.json").read_text(encoding="utf-8"))]
    assert environments
    clean.setenv("QA_ASSISTANT", picked)
    for env in environments:
        for key in settings.all_settings():
            clean.setenv(key, "")
        clean.setenv("QA_ENV", env)
        clean.setenv("ANSWER_CHECK", "keywords+llm")  # every ENV_SETTINGS setting is then required
        settings.load()
        assert settings.missing() == list(settings.ENV_SETTINGS), env
        smoke_inputs.load()  # its smoke.yaml is valid and each model has its own serial


@pytest.mark.parametrize(("answer_check", "key", "mode", "needs_key"), [
    ("", "", "keywords", False),                      # the default: keywords only
    ("", "sk-test", "keywords", False),               # a key alone never turns the judge on
    ("keywords", "sk-test", "keywords", False),       # chosen: keywords only, the key is not used
    ("KEYWORDS+LLM", "", "keywords+llm", True),       # chosen without a key: check-env names it
])
def test_answer_check_is_keywords_unless_the_llm_is_chosen(clean, answer_check, key, mode, needs_key):
    clean.setenv("ANSWER_CHECK", answer_check)
    clean.setenv("OPENAI_API_KEY", key)
    assert settings.answer_check() == mode
    assert settings.uses_llm() is (mode == "keywords+llm")
    assert ("OPENAI_API_KEY" in settings.required()) is needs_key
    assert ("OPENAI_API_KEY" in settings.missing()) is (needs_key and not key)


def test_answer_check_rejects_an_unknown_choice(clean):
    clean.setenv("ANSWER_CHECK", "llm")
    with pytest.raises(settings.SettingsError, match="keywords, keywords\\+llm"):
        settings.answer_check()


def test_answer_check_is_read_from_dotenv(clean, tmp_path, monkeypatch):
    _dotenv(tmp_path, monkeypatch, "OPENAI_API_KEY=sk-test\nANSWER_CHECK=keywords\n")
    settings.load()
    assert settings.answer_check() == "keywords"


def test_the_workflow_offers_every_answer_check():
    workflow = yaml.load(WORKFLOW.read_text(encoding="utf-8"), Loader=yaml.BaseLoader)
    dropdown = workflow["on"]["workflow_dispatch"]["inputs"]["answer_check"]
    assert set(dropdown["options"]) == set(settings.ANSWER_CHECKS)
    assert workflow["jobs"]["qa"]["env"]["ANSWER_CHECK"] == "${{ inputs.answer_check }}"


def test_qa_assistant_picks_the_folder_and_there_is_a_default(clean, tmp_path):
    _dotenv(tmp_path, clean, "")
    _assistants(tmp_path, clean, {"one": {"nonprod": {"AGENT_NAME": "agent-1"}}, "two": {"nonprod": {"AGENT_NAME": "agent-2"}}})
    assert settings.load()["AGENT_NAME"] == "settings.json"
    assert (os.environ["QA_ASSISTANT"], os.environ["AGENT_NAME"]) == ("one", "agent-1")
    clean.setenv("AGENT_NAME", "")
    clean.setenv("QA_ASSISTANT", "two")
    settings.load()
    assert os.environ["AGENT_NAME"] == "agent-2"


def test_assistant_config_is_used_for_agent_and_serial(clean, tmp_path):
    _dotenv(tmp_path, clean, "")
    _assistants(tmp_path, clean, {"one": {"nonprod": {"AGENT_NAME": "agent-1", "SERIAL_M1": "K2"}}})
    settings.load()
    assert (os.environ["AGENT_NAME"], os.environ["SERIAL_M1"]) == ("agent-1", "K2")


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
    assert set(settings.missing()) == set(settings.required())


@pytest.mark.parametrize(("picked", "block", "message"), [
    ("three", {}, "QA_ASSISTANT='three' is not a folder in Assistants/; use one of: one"),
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


@pytest.mark.parametrize(("data", "message"), [
    ({"models": {}}, '"models" must give each model'),
    ({"random_models": ["M2"]}, '"random_models" must list one or more of: M1'),
    ({"staging": {}}, "unknown staging"),
])
def test_a_bad_settings_file_stops_the_run(clean, tmp_path, data, message):
    _dotenv(tmp_path, clean, "")
    _assistants(tmp_path, clean, {"one": data})
    with pytest.raises(settings.SettingsError, match=message):
        settings.load()


def test_a_run_picks_from_all_models_unless_some_are_listed(clean, tmp_path):
    _assistants(tmp_path, clean, {"one": {"models": {"A": "", "B": ""}}, "two": {"models": {"A": "", "B": ""}, "random_models": ["B"]}})
    assert settings.random_models() == ["A", "B"]
    clean.setenv("QA_ASSISTANT", "two")
    assert settings.random_models() == ["B"]


# ---------------------------------------------------------------------------
# The assistant's smoke.yaml and serials, and how a run picks from them
# ---------------------------------------------------------------------------

@pytest.fixture(autouse=True)
def no_pins(monkeypatch):
    for name in ("KB_SEED", "KB_MODEL"):
        monkeypatch.delenv(name, raising=False)


def write(tmp_path, body: str):
    path = tmp_path / "smoke.yaml"
    path.write_text(body, encoding="utf-8")
    return path


IMAGE = "image: Operator controls\n"
EXPECTED = ("Put the Park/Drive switch in PARK.", "Put the joystick in neutral.",
            "Set the Throttle Run/Idle switch to IDLE.")
REST = ("question: How do I start it?\nexpected_steps:\n  - Put the Park/Drive switch in PARK.\n"
        "  - Put the joystick in neutral.\n  - Set the Throttle Run/Idle switch to IDLE.\n"
        "keywords: [park, neutral, idle]\n" + IMAGE)


def test_the_committed_file_is_valid():
    config = smoke_inputs.load()
    assert set(config.serials) == set(settings.models())
    assert len(set(config.serials.values())) == 4
    assert config.question.strip()
    assert config.expected_steps == EXPECTED
    assert config.keywords
    assert config.image


def test_a_minimal_file_loads(tmp_path):
    config = smoke_inputs.load(write(tmp_path, REST))
    assert config.serials == {"FHRC28": "K7174", "FHRC36": "K6758", "VHRS28": "K7170", "VHRS36": "K6757"}
    assert config.question == "How do I start it?"
    assert config.expected_steps == EXPECTED
    assert [k.term for k in config.keywords] == ["park", "neutral", "idle"]
    assert config.image == "Operator controls"


def test_serials_are_normalised(tmp_path, monkeypatch):
    monkeypatch.setenv("SERIAL_FHRC28", " k7174 ")
    assert smoke_inputs.load(write(tmp_path, REST)).serials["FHRC28"] == "K7174"


@pytest.mark.parametrize(("key", "value", "message"), [
    ("SERIAL_VHRS36", "", "no serial for SERIAL_VHRS36"),
    ("SERIAL_FHRC36", "K7174", "K7174 is given for both FHRC28 and FHRC36"),
])
def test_a_bad_serial_fails_before_any_call(monkeypatch, key, value, message):
    monkeypatch.setenv(key, value)
    with pytest.raises(smoke_inputs.ConfigError, match=message):
        smoke_inputs.load()


def test_keywords_can_carry_synonyms(tmp_path):
    body = (IMAGE + "question: Q?\nexpected_steps: [step]\nkeywords:\n  - park\n"
            "  - term: neutral\n    synonyms: [center position]\n")
    kw = smoke_inputs.load(write(tmp_path, body)).keywords[1]
    assert (kw.term, kw.synonyms) == ("neutral", ("center position",))


@pytest.mark.parametrize(("body", "message"), [
    (IMAGE + "keywords: [park]\n", "'question' is empty"),
    (IMAGE + "question: Q?\nkeywords: []\n", "'keywords' must list at least one keyword"),
    (IMAGE + "question: Q?\n", "'keywords' must list at least one keyword"),
    (IMAGE + "question: Q?\nkeywords: [park, on]\n", "YAML read a keyword as True; quote it"),
    (IMAGE + "question: Q?\nkeywords: [park, PARK]\n", "'PARK' is listed twice"),
    (IMAGE + "question: Q?\nkeywords: [park]\n", "'expected_steps' must list the ordered answer steps"),
    (REST.replace("  - Put the joystick in neutral.\n", "  - ''\n"), "expected step 2 must be non-empty text"),
    (REST.replace(IMAGE, ""), "'image' must give the description of one knowledge-base image"),
    (REST.replace(IMAGE, "image: ''\n"), "'image' must give the description"),
    (REST.replace(IMAGE, "image: [Air oiler, Air system]\n"), "'image' must give the description"),
])
def test_a_bad_file_fails_before_any_call(tmp_path, body, message):
    with pytest.raises(smoke_inputs.ConfigError, match=message):
        smoke_inputs.load(write(tmp_path, body))


def test_every_problem_is_reported_at_once(tmp_path, monkeypatch):
    for model, serial in {"FHRC28": "K1", "FHRC36": "K1", "VHRS28": "", "VHRS36": ""}.items():
        monkeypatch.setenv(f"SERIAL_{model}", serial)
    with pytest.raises(smoke_inputs.ConfigError) as err:
        smoke_inputs.load(write(tmp_path, "question: ''\nkeywords: []\n"))
    text = str(err.value)
    for part in ("SERIAL_VHRS28, SERIAL_VHRS36", "K1 is given for both", "'question' is empty", "'keywords'", "'image'"):
        assert part in text


def test_a_run_uses_one_of_the_random_models_and_its_serial():
    config = smoke_inputs.load()
    for seed in range(40):
        s = smoke_inputs.choose(seed)
        assert s.model in settings.random_models()
        assert s.serial == config.serials[s.model]
        assert (s.question, s.expected_steps, s.keywords, s.image, s.pinned) == (
            config.question, config.expected_steps, config.keywords, config.image, "")


def test_runs_use_every_random_model():
    assert {smoke_inputs.choose(seed).model for seed in range(40)} == set(settings.random_models())


def test_same_seed_same_selection():
    assert smoke_inputs.choose(7).as_dict() == smoke_inputs.choose(7).as_dict()


def test_kb_seed_is_used_when_no_seed_is_given(monkeypatch):
    monkeypatch.setenv("KB_SEED", "1234")
    assert smoke_inputs.choose().seed == 1234


def test_kb_model_pin_uses_that_models_serial(monkeypatch):
    monkeypatch.setenv("KB_MODEL", " vhrs36 ")
    s = smoke_inputs.choose(3)
    assert (s.model, s.serial, s.pinned) == ("VHRS36", smoke_inputs.load().serials["VHRS36"], "KB_MODEL")


def test_kb_model_must_be_one_of_the_assistants(monkeypatch):
    monkeypatch.setenv("KB_MODEL", "FHRC26")
    with pytest.raises(LookupError, match="KB_MODEL='FHRC26' is not one of"):
        smoke_inputs.choose(1)


def test_selection_as_dict_is_what_the_report_reads():
    d = smoke_inputs.choose(5).as_dict()
    assert set(d) == {"seed", "pinned", "randomFrom", "model", "serial", "question", "expectedSteps", "keywords", "image"}
    assert d["expectedSteps"] == list(EXPECTED)
    assert d["keywords"] and all(set(k) == {"term", "synonyms"} for k in d["keywords"])
