"""
Fixtures for the basic LiveKit SDK suite.

One event loop for the whole session (pyproject: asyncio_default_*_loop_scope),
because the LiveKit SDK binds its handles to the loop they were created on.

Settings come from the environment QA_ENV picks and the assistant QA_ASSISTANT picks (Utilities/settings.py).
"""

from __future__ import annotations

import sys

sys.dont_write_bytecode = True

import os

import pytest

from Utilities import settings


def pytest_configure(config: pytest.Config) -> None:
    """Before any test module is imported: some read their settings at import time."""
    try:
        settings.load()
    except settings.SettingsError as exc:
        raise pytest.UsageError(str(exc)) from exc


@pytest.fixture(scope="session")
def caller() -> dict[str, str]:
    return {
        # The serial is set per call from the SERIAL_* settings (config.choose).
        "serial": "",
        "name": os.getenv("TEST_CALLER_NAME", "Dale Hutchins"),
        "company": os.getenv("TEST_CALLER_COMPANY", "Fielder Paving"),
        "phone": os.getenv("TEST_CALLER_PHONE", "+14805550142"),
    }
