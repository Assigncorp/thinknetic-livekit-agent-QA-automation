"""How a call that breaks down is reported. Offline."""

from __future__ import annotations

import asyncio

import pytest

from livekit_qa.livekit_client import Call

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
