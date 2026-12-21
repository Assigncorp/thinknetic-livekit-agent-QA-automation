"""These checks of the shared code use the default assistant with fixed serials, so they don't depend on
the QA_ENV and QA_ASSISTANT of the run."""

from __future__ import annotations

import pytest

from Utilities import settings


@pytest.fixture(autouse=True)
def fixed_assistant(monkeypatch):
    monkeypatch.setenv("QA_ASSISTANT", settings.DEFAULT_ASSISTANT)
    for model, serial in {"FHRC28": "K7174", "FHRC36": "K6758", "VHRS28": "K7170", "VHRS36": "K6757"}.items():
        monkeypatch.setenv(f"SERIAL_{model}", serial)
