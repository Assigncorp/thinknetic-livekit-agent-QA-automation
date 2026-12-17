"""How a call gets its session, and how one that breaks down is reported. Offline."""

from __future__ import annotations

import asyncio
import json
import random
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from types import SimpleNamespace

import pytest
from livekit import api

from Assistants.Etnyre import config
from Assistants.Etnyre.livekit import Call, SessionError, page_session
from Assistants.Etnyre.main import run_attempt

pytestmark = pytest.mark.offline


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

CALLER = {"serial": "K7174", "name": "Dale", "company": "Fielder", "phone": "+14805550142"}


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
    assert page_session(CALLER) == ("wss://livekit", token, "product-1-abc")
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
        page_session(CALLER)


async def test_without_a_session_the_attempt_fails_and_is_still_reported(page):
    page.reply = 400, {"detail": "phone must be a valid phone number"}
    attempt = await run_attempt(1, config.choose(1), CALLER, random.Random(1), "2125550100")
    assert "valid phone number" in attempt.error and not attempt.passed
    assert attempt.as_dict()["checkpoints"][0]["passed"] is False
