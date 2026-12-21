"""During a call: joining it, what the caller replies, and the requested image. Offline."""

from __future__ import annotations

import asyncio
import json
import random
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from types import SimpleNamespace

import pytest
from livekit import api

from Utilities import call_flow, config, dialogue
from Utilities.call_flow import run_attempt, same_image
from Utilities.config import sms_number_problem
from Utilities.dialogue import REPLY_LIMIT, first_fit
from Utilities.helpers import last10, mask, redact, wait_until
from Utilities.livekit import Call, SessionError, page_session
from Utilities.tools import LogTail

pytestmark = pytest.mark.setup_checks


# ---------------------------------------------------------------------------
# Getting a session, and a call that breaks down
# ---------------------------------------------------------------------------

def _speaking_call() -> Call:
    call = Call("wss://unused", "unused")
    call.t0 = call.now()
    call.agent_state = "speaking"
    return call


async def test_a_dropped_connection_is_named_at_once_not_as_a_stuck_agent():
    call = _speaking_call()
    waiting = asyncio.ensure_future(call.wait_listening(60))
    await asyncio.sleep(0)
    call.dropped_at = call.agent_left_at = call.now()
    call._end()
    with pytest.raises(AssertionError, match="connection lost"):
        await asyncio.wait_for(waiting, 1)  # far sooner than the 60 s it may wait


async def test_an_agent_that_leaves_on_its_own_is_not_a_lost_connection():
    call = _speaking_call()
    call.dropped_at, call.agent_left_at = call.now() - 100, call.now()  # an old drop, long recovered
    call._end()
    with pytest.raises(AssertionError, match="^the agent left the call$"):
        await call.wait_listening(60)


async def test_an_agent_that_never_stops_speaking_is_still_reported_as_stuck():
    with pytest.raises(AssertionError, match="stuck in state 'speaking'"):
        await _speaking_call().wait_listening(0.01)


# --- the product page's session ---------------------------------------------

PAGE_CALLER = {"serial": "K7174", "name": "Dale", "company": "Fielder", "phone": "+14805550142"}


@pytest.fixture
def page(monkeypatch):
    """A local stand-in for the page's backend: set `reply` to (status, body); `seen` is what it was sent."""
    state = SimpleNamespace(reply=(200, {}), seen=None)

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            state.seen = (self.path, json.loads(self.rfile.read(int(self.headers["Content-Length"]))))
            status, body = state.reply
            self.send_response(status)
            self.end_headers()
            self.wfile.write(json.dumps(body).encode())

        def log_message(self, *args):
            pass

    server = HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    monkeypatch.setenv("APP_BASE_URL", f"http://127.0.0.1:{server.server_port}/")
    monkeypatch.setenv("ORG_SLUG", "e")
    monkeypatch.setenv("PRODUCT_SLUG", "chip-spreader")
    yield state
    server.shutdown()
    server.server_close()


def test_the_session_is_asked_for_as_the_page_does_and_names_its_room(page):
    token = api.AccessToken("key", "secret" * 6).with_identity("visitor").with_grants(api.VideoGrants(room_join=True, room="product-1-abc")).to_jwt()
    page.reply = 200, {"server_url": "wss://livekit", "participant_token": token}
    assert page_session(PAGE_CALLER) == ("wss://livekit", token, "product-1-abc")
    assert page.seen == ("/api/v1/public/organizations/e/products/chip-spreader/assistant-session",
                         {"serial_number": "K7174", "customer_name": "Dale", "company_name": "Fielder", "phone": "+14805550142"})


@pytest.mark.parametrize(("reply", "message"), [
    ((400, {"detail": "phone must be a valid phone number"}), "answered 400.*valid phone number"),
    ((200, {}), "usable session"),
    ((200, {"server_url": "wss://livekit", "participant_token": "not-a-jwt"}), "usable session"),
])
def test_a_refused_or_broken_session_says_why(page, reply, message):
    page.reply = reply
    with pytest.raises(SessionError, match=message):
        page_session(PAGE_CALLER)


async def test_without_a_session_the_attempt_fails_and_is_still_reported(page):
    page.reply = 400, {"detail": "phone must be a valid phone number"}
    attempt = await run_attempt(1, config.choose(1), PAGE_CALLER, random.Random(1), "2125550100")
    assert "valid phone number" in attempt.error and not attempt.passed
    assert attempt.as_dict()["checkpoints"][0]["passed"] is False


# ---------------------------------------------------------------------------
# Which reply the caller gives to which agent turn
# ---------------------------------------------------------------------------

SMS, CALLER = "6025550199", "4805550142"


def test_only_a_short_let_me_check_is_a_holding_turn():
    assert dialogue.is_holding("Let me check.")
    assert not dialogue.is_holding("Let me check. Set the Park/Drive switch to PARK, then put the joystick in neutral.")


@pytest.mark.parametrize(("turn", "tag", "asked"), [
    ("I have it pulled up. What can I help you with today?", "question", True),
    ("Last time we were on the auger. Shall we carry on?", "question", True),
    ("K7174, is that right?", "confirm", False),
    ("What is the serial number?", "serial", False),
    ("That matches a few products. Option 1, Variable Hopper. Option 2, Fixed Hopper.", "pick product", False),
])
def test_intake_answers_the_agent_and_asks_once_it_is_ready(turn, tag, asked):
    rule = first_fit(dialogue.intake_rules(turn, "How do I start it?", "K7174", "fixed"), turn)
    assert rule.tag == tag
    assert (rule.result is not None) == asked


def test_the_caller_picks_the_option_for_its_model():
    turn = "Option 1, Variable Hopper. Option 2, Fixed Hopper."
    assert (dialogue.pick_option(turn, "fixed"), dialogue.pick_option(turn, "variable")) == ("Option 2.", "Option 1.")
    assert dialogue.pick_option(turn, "") == "Option 1."  # an assistant whose models have no such word


@pytest.mark.parametrize(("turn", "tag"), [
    ("Want me to text you the steps?", "decline text"),
    ("Set the switch to PARK. Let me know when you're done.", "next"),
    ("Is there anything else?", "ask remaining"),
])
def test_while_the_agent_answers_the_caller_keeps_it_going(turn, tag):
    assert first_fit(dialogue.ANSWER_RULES, turn).tag == tag


def test_a_question_in_the_first_answer_turn_is_about_the_problem():
    turn = "Is the machine on level ground?"
    assert first_fit(dialogue.FIRST_ANSWER_RULES, turn).tag == "clarify"
    assert first_fit(dialogue.ANSWER_RULES, turn).tag == "next"


def test_a_statement_gets_no_reply():
    assert first_fit(dialogue.ANSWER_RULES, "Set the switch to PARK.") is None


def test_the_text_goes_to_the_sms_number_only():
    rules = dialogue.text_rules(SMS, CALLER)
    assert first_fit(rules, "Should I use 480-555-0142?").say.endswith("6 0 2 5 5 5 0 1 9 9")
    assert first_fit(rules, "That's 602-555-0199, right?").say == dialogue.CONFIRM
    # A refusal that also asks for a number is the result, not a question to answer.
    assert first_fit(rules, "That number can't receive texts. Which phone number should I use?").result


def test_the_caller_stops_repeating_itself_at_the_limit():
    rules = dialogue.callback_rules(CALLER)
    assert first_fit(rules, "What time suits you?", REPLY_LIMIT - 1).tag == "confirm callback"
    assert first_fit(rules, "What time suits you?", REPLY_LIMIT) is None


# ---------------------------------------------------------------------------
# Phone numbers: comparing, checking and masking them
# ---------------------------------------------------------------------------

def test_numbers_compare_by_their_ten_digits():
    assert last10("+1 (602) 555-0199") == last10("+16025550199") == SMS
    assert mask("+16025550199") == "number ending 0199"


@pytest.mark.parametrize(("sms", "fragment"), [
    ("", "is not set"),
    ("   ", "is not set"),
    ("12345", "10-digit"),
    ("+1 480 555 0142", "same as the caller"),
    ("4805550142", "same as the caller"),
])
def test_an_unusable_sms_number_is_rejected_with_a_reason(sms, fragment):
    assert fragment in sms_number_problem(sms, CALLER)


@pytest.mark.parametrize("sms", [SMS, "+16025550199", "(602) 555-0199", "1-602-555-0199"])
def test_a_different_ten_digit_number_is_accepted(sms):
    assert sms_number_problem(sms, CALLER) is None


@pytest.mark.parametrize("spoken", ["6 0 2 5 5 5 0 1 9 9", "602-555-0199", "+1 (602) 555-0199", "6025550199"])
def test_the_published_report_never_carries_the_sms_number(spoken):
    out = redact(f"Please use {spoken}, is that right?", SMS)
    assert "0199" not in out.replace("ending 0199", "") and "[number ending 0199]" in out
    assert redact("no digits here", SMS) == "no digits here"


async def test_waiting_stops_as_soon_as_the_condition_holds_and_gives_up_at_the_timeout():
    seen = []
    assert await wait_until(lambda: seen.append(1) or len(seen) == 3, 5, every_s=0.001)
    assert len(seen) == 3
    assert not await wait_until(lambda: False, 0.01, every_s=0.001)


# ---------------------------------------------------------------------------
# The requested image: how the agent's share is matched to it
# ---------------------------------------------------------------------------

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
