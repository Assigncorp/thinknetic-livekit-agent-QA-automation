"""The image request: the one image test_data/smoke.yaml names, and how the agent's share is matched to it. Offline."""

from __future__ import annotations

import pytest

from Assistants.Etnyre import config
from Assistants.Etnyre import main as call_flow
from Assistants.Etnyre.main import same_image
from Utilities.tools import LogTail

pytestmark = pytest.mark.offline


@pytest.fixture(autouse=True)
def no_pins(monkeypatch):
    for name in ("KB_SEED", "KB_MODEL"):
        monkeypatch.delenv(name, raising=False)


def test_every_call_asks_for_the_one_image_in_the_file(monkeypatch):
    image = config.load().image
    assert image.strip()
    assert {config.choose(seed).image for seed in range(20)} == {image}
    monkeypatch.setenv("KB_MODEL", "VHRS28")
    assert config.choose(1).image == image


def test_received_image_matches_on_description():
    wanted = "Pressure over-ride (POR) adjustment"
    assert same_image("pressure over-ride (POR) adjustment ", wanted)
    assert not same_image("Charge pressure adjustment", wanted)
    assert not same_image("", wanted)


# The "image shown" check, run on recorded log lines and a stand-in for the caller's screen.

class _Screen:
    """The bits of livekit_client.Call the image check uses: the clock and what reached the screen."""
    def __init__(self, images=()):
        self.images = list(images)

    def now(self):
        return 0

    def ms(self, _):
        return 0


class _Logs(LogTail):
    """The agent's logs with nothing to follow: every line is already there."""
    def __init__(self, messages):
        super().__init__("qa-kb-1")
        self.lines = [{"message": m, "timestamp": "2026-11-13T09:00:00+00:00"} for m in messages]


def _triggered(messages, received=()):
    attempt = call_flow.Attempt(1)
    flow = call_flow._Flow(_Screen(received), attempt)
    flow.tail = _Logs(messages)
    return flow, attempt.checkpoints["image_triggered"]


SEARCH_NOTHING = ["searching_images kb_id=k scope={} query='joystick calibration'",
                  "image_search candidates=0 with_url=0 cutoff=0.50 query='joystick calibration' | -"]
PUSH = ["searching_images kb_id=k scope={} query='operator console'",
        "pushing_images to=qa-caller-1 images=1 chat_id=None bytes=410", "images_delivered ack=ok"]


@pytest.fixture
def quick(monkeypatch):
    monkeypatch.setattr(call_flow, "IMAGE_LOG_WAIT_S", 0)
    monkeypatch.setattr(call_flow, "IMAGE_RECEIVE_WAIT_S", 0)


async def test_no_image_for_the_topic_fails_and_is_never_skipped(quick):
    flow, cp = _triggered(SEARCH_NOTHING)
    await call_flow._check_image_triggered(flow)
    assert (cp.passed, cp.optional) == (False, False)
    assert "found no image for this topic" in cp.detail
    assert not flow.attempt.passed


async def test_a_push_the_screen_never_received_fails(quick):
    flow, cp = _triggered(PUSH)
    await call_flow._check_image_triggered(flow)
    assert cp.passed is False
    assert "received none" in cp.detail


async def test_a_push_the_screen_received_passes(quick):
    flow, cp = _triggered(PUSH, received=[{"description": "Operator control panel or console", "urls": []}])
    await call_flow._check_image_triggered(flow)
    assert cp.passed is True
    assert '"Operator control panel or console"' in cp.detail
