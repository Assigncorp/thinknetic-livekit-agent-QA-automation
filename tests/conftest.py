"""
Fixtures for the basic LiveKit SDK suite.

One event loop for the whole session (pyproject: asyncio_default_*_loop_scope),
because the LiveKit SDK binds its handles to the loop they were created on.

Settings come from the environment QA_ENV picks and the assistant QA_ASSISTANT picks (src/livekit_qa/settings.py).
"""

from __future__ import annotations

import sys

sys.dont_write_bytecode = True

import os

import pytest

from livekit_qa import settings


def pytest_configure(config: pytest.Config) -> None:
    """Before any test module is imported: some read their settings at import time."""
    try:
        settings.load()
    except settings.SettingsError as exc:
        raise pytest.UsageError(str(exc)) from exc


@pytest.fixture(scope="session")
def product() -> dict[str, str]:
    """The agent's product context - what the product backend's session endpoint
    puts in the dispatch metadata. Without it the agent joins and never speaks."""
    return {
        "product_name": os.getenv("PRODUCT_NAME", ""),
        "product_brand": os.getenv("PRODUCT_BRAND", ""),
        "organization_id": os.getenv("ORGANIZATION_ID", ""),
        "organization_slug": os.getenv("ORG_SLUG", ""),
        "knowledge_base_id": os.getenv("KNOWLEDGE_BASE_ID", ""),
        "assistant": os.getenv("ASSISTANT", ""),
    }


@pytest.fixture(scope="session")
def caller() -> dict[str, str]:
    return {
        # The serial is set per call from the SERIAL_* settings (smoke_inputs.choose).
        "serial": "",
        "name": os.getenv("TEST_CALLER_NAME", "Dale Hutchins"),
        "company": os.getenv("TEST_CALLER_COMPANY", "Fielder Paving"),
        "phone": os.getenv("TEST_CALLER_PHONE", "4805550142"),
    }
