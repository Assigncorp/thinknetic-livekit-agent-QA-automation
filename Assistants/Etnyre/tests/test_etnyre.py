"""What is Etnyre's own: its models and its keywords. The shared code is checked in Utilities/tests. Offline."""

from __future__ import annotations

import pytest

from Utilities import config, settings
from Utilities.dialogue import pick_option
from Utilities.keyword_validator import validate

pytestmark = pytest.mark.setup_checks


@pytest.fixture(autouse=True)
def etnyre(monkeypatch):
    monkeypatch.setenv("QA_ASSISTANT", "Etnyre")
    for number, model in enumerate(settings.models()):
        monkeypatch.setenv(f"SERIAL_{model}", f"K{number}")


# Each model's first start-up steps, worded the way its manual puts them. Whichever serial a call
# uses, an answer like these must pass on the keywords in smoke.yaml.
MANUALS = {
    "VHRS28": ["Verify Park/Drive switch (item 2 on panel) is in the **PARK** position.",
               "Verify the Speed/Direction joystick (item 9) is in the **neutral** position.",
               "Turn the Throttle Run/Idle switch (item 37) to the **IDLE** position."],
    "FHRC28": ["Place the **Park/Drive switch** in the **Park** position.",
               "Verify the **control joystick** is in the **neutral** (center) position.",
               "Place the **Throttle Run/Idle switch** in the **Idle** position."],
    "VHRS36": ["Place **Park/Drive switch** in **PARK** position.",
               "Place **joystick** in **NEUTRAL** position.",
               "Place **Throttle Run/Idle switch** in **IDLE** position."],
    "FHRC36": ["Set Throttle: Place the Throttle Run/Idle switch (Ref 32) in the **IDLE** position.",
               "Set Mode: Confirm Park/Drive switch (Ref 2) is in **PARK**.",
               "Confirm Joystick Neutral: Verify the Speed/Direction Control Handle (Ref 9) is in neutral."],
}


@pytest.mark.parametrize("model", MANUALS)
def test_each_models_wording_passes_the_committed_keywords(model):
    v = validate(config.load().keywords, MANUALS[model])
    assert v.passed, v.explain()


def test_a_run_picks_only_fixed_hopper_models():
    assert settings.random_models() == ["FHRC28", "FHRC36"]


@pytest.mark.parametrize(("model", "option"), [("FHRC28", "Option 2."), ("VHRS28", "Option 1.")])
def test_the_caller_picks_the_hopper_of_its_model(model, option):
    turn = "Option 1, Variable Hopper. Option 2, Fixed Hopper."
    assert pick_option(turn, settings.models()[model]) == option
