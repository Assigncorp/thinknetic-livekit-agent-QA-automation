"""The live call's inputs - an assistant's smoke.yaml and serials - and how a run picks from it. Offline."""

from __future__ import annotations

import pytest

from Utilities import config as smoke_inputs
from Utilities import settings

pytestmark = pytest.mark.setup_checks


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
