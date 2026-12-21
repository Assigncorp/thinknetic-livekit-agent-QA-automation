"""
The KB-steps smoke call: one live call to the deployed agent, seventeen timed checkpoints.
It asks the one question of the assistant's smoke.yaml and checks the answer and the texted steps for
that file's keywords, and with ANSWER_CHECK=keywords+llm also with the LLM judge (settings.answer_check).

    call_started  greeted  question_asked  answer_received  answer_valid  image_triggered
    image_requested  text_asked  text_triggered  callback_asked  callback_task_created  thanks_sent
    feedback_asked  feedback_answered  call_closed  text_valid  call_log_complete

What is said, and which reply goes with which agent turn, is in dialogue.py. The checkpoints that
must not rest on the agent's word alone (images, text, callback task, call log) are judged from its
own logs (Utilities/tools.py), followed for the whole call.

The caller declines the text, declines the offer to put the steps on screen, asks for the
complete procedure including cautions, says "done, what's next?" after every step, and stops
collecting as soon as the answer holds every keyword - or the turn limit hits, after reading
the agent's reply to its last "what's next?". Agent turns left unread before a new request (text,
callback, thanks) are dropped, so they are never taken as its reply.
"""

from __future__ import annotations

import asyncio
import random
import re
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Any

from Utilities import dialogue, settings
from Utilities.answer_check import Evaluation, Keyword, LLMJudgeError, OpenAIError, Validation, evaluate, validate
from Utilities.config import Selection
from Utilities.dialogue import Rule, asks, first_fit, is_holding, is_idle_check, says
from Utilities.helpers import counts_text, last10, mask, mmss, redact, wait_until
from Utilities.livekit import Call, SessionError, page_session
from Utilities.settings import REPORT_INTERNAL, ROOT
from Utilities.tools import LogTail, accepted, render, unavailable_reason

AGENT_JOIN_TIMEOUT_S = 15
GREETING_TIMEOUT_S = 30
TURN_TIMEOUT_S = 75  # a KB search can take a while; the agent fills after 5 s
QUIET_S = 8  # after a statement that asks nothing, how long before the caller speaks
FEEDBACK_TIMEOUT_S = 60
CLOSE_TIMEOUT_S = 30
TEXT_LOG_WAIT_S = 25  # how long to wait for the text to show in the agent's logs
IMAGE_LOG_WAIT_S = 5  # images ride along with the steps, so their pushes are logged by the time the answer ends
CALLBACK_LOG_WAIT_S = 30  # how long to wait for the callback task to show in the agent's logs
CALL_LOG_WAIT_S = 120  # after the call: the record is analysed by an LLM, then POSTed to the webhook
ANSWER_DEADLINE_S = 180  # one step per turn at 15-25 s each, plus the preface and any offers
ATTEMPT_DEADLINE_S = 8 * 60  # only against a hung call; a normal call is far shorter
CALL_TARGET_S = 4 * 60 + 59  # how long a call should take, join to hang-up; reported, never enforced
IMAGE_REQUEST_WAIT_S = 40  # from asking for an image until the agent's image tool must have settled
IMAGE_RECEIVE_WAIT_S = 5  # from the agent's push being logged until the test caller's screen must have it

CHECKPOINTS = {
    "call_started": "Call started",
    "greeted": "Greetings",
    "question_asked": "Question asked",
    "answer_received": "Agent answered",
    "answer_valid": "Answer checked",
    "image_triggered": "Image shown",
    "image_requested": "Requested image shown",
    "text_asked": "Text asked",
    "text_triggered": "Text sent",
    "callback_asked": "Callback asked",
    "callback_task_created": "Callback task created",
    "thanks_sent": "Thanks said",
    "feedback_asked": "Rating asked",
    "feedback_answered": "Rating given",
    "call_closed": "Call ended",
    "text_valid": "Text checked",
    "call_log_complete": "Call log sent",
}
# Checkpoints that are noted but never fail the call: the agent may skip the rating question.
OPTIONAL = frozenset({"feedback_asked", "feedback_answered"})


# ---------------------------------------------------------------------------
# What a call leaves behind
# ---------------------------------------------------------------------------


@dataclass
class Checkpoint:
    name: str
    label: str
    passed: bool | None = None  # None = not reached
    optional: bool = False  # a miss is noted ("not asked"), not failed
    at_ms: int | None = None
    took_ms: int | None = None
    detail: str = ""

    def as_dict(self) -> dict[str, Any]:
        return {"name": self.name, "label": self.label, "passed": self.passed, "optional": self.optional,
                "atMs": self.at_ms, "tookMs": self.took_ms, "detail": self.detail}


def _all_checkpoints() -> dict[str, Checkpoint]:
    return {name: Checkpoint(name, label, optional=name in OPTIONAL) for name, label in CHECKPOINTS.items()}


@dataclass
class Attempt:
    number: int
    room: str = ""
    room_sid: str = ""
    agent_identity: str = ""
    started_at: str = ""
    checkpoints: dict[str, Checkpoint] = field(default_factory=_all_checkpoints)
    events: list[dict[str, Any]] = field(default_factory=list)
    answer_turns: list[str] = field(default_factory=list)
    keyword_check: Validation | None = None
    validation: Evaluation | None = None  # the LLM judge's; None when it did not run
    rating: int | None = None
    error: str = ""
    duration_ms: int = 0  # the whole attempt, the post-call log checks included
    call_ms: int = 0  # the call itself, join to hang-up
    call_started_at: str = ""  # wall clock, UTC ISO: when the test joined the room
    call_ended_at: str = ""  # wall clock, UTC ISO: when the room closed (or the test hung up)
    log: list[str] = field(default_factory=list)
    worker_log: list[str] = field(default_factory=list)
    worker_log_note: str = ""
    text_message: str = ""
    text_to: str = ""
    text_delivery: str = ""
    text_keyword_check: Validation | None = None
    text_validation: Evaluation | None = None
    sms_phone: str = ""  # the number the text must go to; never written to the published report
    caller_phone: str = ""
    images: list[dict[str, Any]] = field(default_factory=list)  # the agent's image pushes, from its logs
    images_received: list[dict[str, Any]] = field(default_factory=list)  # what reached the test caller's screen
    image_request: dict[str, Any] = field(default_factory=dict)  # the image asked for, and what came back
    text_tool_trace: list[str] = field(default_factory=list)

    @property
    def passed(self) -> bool:
        return all(c.passed for c in self.checkpoints.values() if not c.optional)

    def _safe(self, text: str) -> str:
        """Text for the published report: the SMS number masked, however it was spoken or written."""
        return redact(text, self.sms_phone)

    def _safe_log(self, text: str) -> str:
        """A log line for the published report: both test numbers masked, and no line longer than 2000 characters."""
        return redact(text, self.sms_phone, self.caller_phone)[:2000]

    def as_dict(self) -> dict[str, Any]:
        return {
            "number": self.number,
            "room": self.room,
            "roomSid": self.room_sid,
            "agentIdentity": self.agent_identity,
            "startedAt": self.started_at,
            "answer": [self._safe(t) for t in self.answer_turns],
            "passed": self.passed,
            "durationMs": self.duration_ms,
            "callMs": self.call_ms,
            "callStartedAt": self.call_started_at,
            "callEndedAt": self.call_ended_at,
            "callTargetMs": CALL_TARGET_S * 1000,
            "error": self.error,
            "rating": self.rating,
            "checkpoints": [{**c.as_dict(), "detail": self._safe(c.detail)} for c in self.checkpoints.values()],
            "events": [{**e, "text": self._safe(e["text"])} for e in self.events],
            "keywordCheck": self.keyword_check.as_dict() if self.keyword_check else None,
            "validation": self.validation.as_dict() if self.validation else None,
            "text": {
                "to": mask(self.text_to) if self.text_to else "",
                "message": self._safe(self.text_message),
                "delivery": self.text_delivery,
                "keywordCheck": self.text_keyword_check.as_dict() if self.text_keyword_check else None,
                "validation": self.text_validation.as_dict() if self.text_validation else None,
            },
            "workerLogLines": len(self.worker_log),
            "images": {"pushes": self.images, "received": self.images_received, "request": self.image_request},
            "textToolTrace": self.text_tool_trace,
            "workerLog": [self._safe_log(x) for x in self.worker_log],
            "workerLogNote": self.worker_log_note,
            "callLog": [self._safe_log(x) for x in self.log],
        }


# ---------------------------------------------------------------------------
# What every stage of the call uses
# ---------------------------------------------------------------------------


class _Flow:
    def __init__(self, call: Call, attempt: Attempt) -> None:
        self.call = call
        self.attempt = attempt
        self.tail: LogTail | None = None  # the agent's logs for this room, followed live
        self.answer_evaluation: asyncio.Task[None] | None = None  # the agent's logs for this room, followed live
        self._last_mark = 0

    def mark(self, name: str, passed: bool, detail: str = "") -> None:
        cp = self.attempt.checkpoints[name]
        now = self.call.ms(self.call.now()) or 0
        cp.passed = None if cp.optional and not passed else passed  # an optional miss is noted, not failed
        cp.at_ms, cp.took_ms, cp.detail = now, now - self._last_mark, detail
        self._last_mark = now
        print(f"[kb] {'PASS' if passed else ('NOTE' if cp.optional else 'FAIL')} {name} @{now / 1000:.1f}s {detail}")

    def logs_for(self, checkpoint: str) -> LogTail | None:
        """The agent's logs, for a checkpoint that is judged from them. Without them it fails."""
        if self.tail is None:
            self.mark(checkpoint, False, self.attempt.worker_log_note or "the agent's logs could not be followed")
        return self.tail

    async def say(self, text: str, tag: str = "") -> None:
        await self.call.wait_listening(TURN_TIMEOUT_S)
        await self.call.say(text, tag)

    async def request(self, text: str, tag: str) -> None:
        """Say something new. Agent turns that arrived during a log wait answer the step before,
        and read now they would be taken as the reply to this one, so they are dropped first."""
        if n := self.call.drop_unread_turns():
            print(f"[kb] dropped {n} late agent turn(s) before the next request")
        await self.say(text, tag)

    async def turn(self, timeout: float | None = None) -> str | None:
        """The agent's next turn, or None when none comes in time."""
        try:
            _, text = await self.call.next_agent_turn(TURN_TIMEOUT_S if timeout is None else timeout)
            return text
        except TimeoutError:
            return None

    async def negotiate(self, checkpoint: str, rules: Sequence[Rule], *, turns: int, result_tag: str,
                        failure: str) -> None:
        """After a request: reply to each agent turn by the rules until one gives a result, or the
        agent goes quiet or runs out of turns. A turn no rule fits ("Sure, I'll send that now.") is a
        statement on the way to the result, so keep listening."""
        used = 0
        for _ in range(turns):
            turn = await self.turn()
            if turn is None:
                break
            if is_holding(turn):
                self.call.tag_last_agent_turn("holding")
                continue
            rule = first_fit(rules, turn, used)
            if rule is None:
                continue
            if rule.result is not None:
                self.call.tag_last_agent_turn(result_tag)
                self.mark(checkpoint, True, rule.result)
                return
            used += rule.counts
            await self.say(rule.say, rule.tag)
        self.mark(checkpoint, False, failure)


# ---------------------------------------------------------------------------
# The call
# ---------------------------------------------------------------------------


async def run_attempt(number: int, selection: Selection, caller: dict[str, str], rng: random.Random,
                      sms_phone: str) -> Attempt:
    """One call in a fresh room. Never raises for a failed call: what went wrong is in the Attempt."""
    attempt = Attempt(number, sms_phone=sms_phone, caller_phone=caller["phone"])
    attempt.started_at = datetime.now(timezone.utc).isoformat()
    try:
        server_url, token, attempt.room = await asyncio.to_thread(page_session, {**caller, "serial": selection.serial})
    except SessionError as exc:
        attempt.error = redact(str(exc), caller["phone"])
        print(f"[kb] attempt {number} error: {attempt.error}")
        attempt.checkpoints["call_started"].detail = "the product page's backend gave no session"
        _close_unreached(attempt)
        return attempt
    call = Call(server_url, token)
    flow = _Flow(call, attempt)
    loop = asyncio.get_running_loop()
    started = loop.time()
    print(f"\n[kb] attempt {number}: room={attempt.room} serial={selection.serial} model={selection.model}")

    try:
        await asyncio.wait_for(_run_call(flow, selection, rng), ATTEMPT_DEADLINE_S)
    except TimeoutError:
        attempt.error = f"the call did not finish within {ATTEMPT_DEADLINE_S // 60} min - stopped"
    except Exception as exc:  # noqa: BLE001 - recorded, the report needs the transcript
        attempt.error = f"{type(exc).__name__}: {exc}"
    finally:
        if attempt.error:
            print(f"[kb] attempt {number} error: {attempt.error}")
        await call.hang_up()
        _record_call_times(flow)
        attempt.log = call.log_lines
        try:
            await _after_the_call(flow, selection)
        except Exception as exc:  # noqa: BLE001 - debugging aid; never hides the call's own result
            attempt.worker_log_note = f"{type(exc).__name__}: {exc}"
            print(f"[kb] worker logs failed: {attempt.worker_log_note}")
            if flow.tail is not None:
                await flow.tail.stop()
        _write_logs(attempt)
        attempt.events = call.events
        attempt.duration_ms = int((loop.time() - started) * 1000)
        _close_unreached(attempt)
    return attempt


async def _run_call(flow: _Flow, selection: Selection, rng: random.Random) -> None:
    """The stages in order. The call stops early only when it never started or the question was never taken."""
    caller_phone, sms_phone = flow.attempt.caller_phone, flow.attempt.sms_phone
    await _follow_logs(flow)
    if not (await _connect(flow) and await _greet_and_ask(flow, selection)):
        return

    await _collect_answer(flow, selection.keywords)
    flow.answer_evaluation = asyncio.create_task(
        _check_answer_content(flow, selection))

    await _check_image_triggered(flow)  # images ride along with the answer, so judge them now
    await _request_image(flow, selection.image)

    # The same steps by text. Whether it was sent is checked before thanks and the feedback step;
    # what it said, at the end.
    sms, own = last10(sms_phone), last10(caller_phone)
    await flow.request(dialogue.ASK_TEXT, "ask text")
    await flow.negotiate("text_asked", dialogue.text_rules(sms, own), turns=10, result_tag="text result",
                         failure="the agent never confirmed the text")
    await _check_text_triggered(flow, sms_phone)

    # A call back. Whether a task was really created is read from the agent's logs, not from what it says.
    await flow.request(dialogue.ASK_CALLBACK.format(spoken=dialogue.spoken_number(own)), "ask callback")
    await flow.negotiate("callback_asked", dialogue.callback_rules(own), turns=6, result_tag="callback result",
                         failure="the agent never confirmed the callback")
    await _check_callback_task(flow, caller_phone)

    await flow.request(dialogue.THANKS, "thanks")
    flow.mark("thanks_sent", True)
    await _feedback(flow, rng)  # optional: if no rating is asked, the rest of the call is still checked
    await _wait_close(flow)


async def _follow_logs(flow: _Flow) -> None:
    """Start reading the agent's logs before the call. Without them the call still runs, and the
    checkpoints judged from them say why they failed."""
    if why := unavailable_reason():
        flow.attempt.worker_log_note = f"worker logs not read: {why}"
        return
    try:
        flow.tail = LogTail(flow.attempt.room)
        await flow.tail.start()
    except Exception as exc:  # noqa: BLE001 - reported on the text checks; the call still runs
        flow.tail = None
        flow.attempt.worker_log_note = f"could not follow the agent's logs: {type(exc).__name__}: {exc}"


async def _connect(flow: _Flow) -> bool:
    call, attempt = flow.call, flow.attempt
    try:
        await call.connect(AGENT_JOIN_TIMEOUT_S)
    except AssertionError as exc:
        attempt.room_sid = call.room_sid
        flow.mark("call_started", False, str(exc))
        return False
    attempt.room_sid, attempt.agent_identity = call.room_sid, call.agent_identity or ""
    print(f"[kb] room sid={call.room_sid or '-'} agent={call.agent_identity}")
    flow.mark("call_started", True, f"agent joined after {call.ms(call.agent_joined_at)} ms")
    return True


async def _greet_and_ask(flow: _Flow, selection: Selection) -> bool:
    greeting = await flow.turn(GREETING_TIMEOUT_S)
    if greeting is None:
        flow.mark("greeted", False, f"no greeting within {GREETING_TIMEOUT_S}s")
        return False
    flow.call.tag_last_agent_turn("greeting")
    flow.mark("greeted", True)
    return await _intake(flow, greeting, selection)


async def _intake(flow: _Flow, turn: str, selection: Selection) -> bool:
    """Answer whatever the agent asks until it is ready for the question, then ask it."""
    for _ in range(8):
        if says(turn, dialogue.NOT_FOUND):
            flow.mark("question_asked", False, f"the agent could not find serial {selection.serial}")
            return False
        rule = first_fit(dialogue.intake_rules(turn, selection.question, selection.serial, selection.option), turn)
        if rule is not None:
            if rule.tag == "serial" and (nxt := await flow.turn(QUIET_S)) is not None:
                # The agent looks the metadata serial up by itself right after the
                # greeting; it gets that moment before the caller reads the serial out.
                turn = nxt
                continue
            await flow.say(rule.say, rule.tag)
            if rule.result is not None:
                flow.mark("question_asked", True, rule.result)
                return True
        nxt = await flow.turn(TURN_TIMEOUT_S if asks(turn) else QUIET_S)
        if nxt is None:
            if flow.call.agent_waiting:
                await flow.say(selection.question, "question")
                flow.mark("question_asked", True, "the agent went quiet after its greeting")
                return True
            nxt = await flow.turn()
            if nxt is None:
                break
        turn = nxt
    flow.mark("question_asked", False, "the agent never got to the point of taking a question")
    return False


def _keep_answer(flow: _Flow, turn: str) -> None:
    flow.attempt.answer_turns.append(turn)
    flow.call.tag_last_agent_turn("answer")


def _unsaid(keywords: tuple[Keyword, ...], turns: list[str]) -> list[str]:
    """The keywords not yet said."""
    return [i.term for i in validate(keywords, turns).failures]


async def _collect_answer(flow: _Flow, keywords: tuple[Keyword, ...]) -> None:
    call, answer = flow.call, flow.attempt.answer_turns
    loop = asyncio.get_running_loop()
    deadline = loop.time() + ANSWER_DEADLINE_S
    endings = 0  # how often the agent said it was finished
    timeout = TURN_TIMEOUT_S
    timed_out = False
    for _ in range(3 * len(keywords) + 3):
        if loop.time() > deadline:
            break
        turn = await flow.turn(timeout)
        if turn is None and call.closed:
            print("[kb] the agent left the call during the answer")
            break
        if turn is None:
            if timeout == QUIET_S and call.agent_waiting:
                await flow.say(dialogue.NEXT_STEP, "next")
                timeout = TURN_TIMEOUT_S
                continue
            timed_out = True
            break
        timeout = TURN_TIMEOUT_S
        if is_holding(turn):
            call.tag_last_agent_turn("holding")
            continue
        if is_idle_check(turn):
            call.tag_last_agent_turn("idle")
            await flow.say(dialogue.STILL_HERE)
            continue

        _keep_answer(flow, turn)
        first = len(answer) == 1
        if first:
            flow.mark("answer_received", True)
        if not _unsaid(keywords, answer):
            break  # every keyword has been said

        rule = first_fit(dialogue.FIRST_ANSWER_RULES if first else dialogue.ANSWER_RULES, turn)
        if rule is None:
            timeout = QUIET_S  # a statement: it may go on by itself
            continue
        await flow.say(rule.say, rule.tag)
        endings += rule.counts
        if endings >= 2:
            break
    # Stopped on the deadline or turn limit right after asking for more: the agent's reply to that
    # is still part of the answer, and left unread it would be taken as the reply to the text request.
    if not timed_out and not call.closed and call.caller_spoke_last:
        await _read_owed_reply(flow)
    if not answer:
        flow.mark("answer_received", False, "no answer after the question")
    if unsaid := _unsaid(keywords, answer):
        print(f"[kb] stopped collecting with {len(unsaid)} keyword(s) still not said: {', '.join(unsaid)}")


async def _read_owed_reply(flow: _Flow) -> None:
    """Wait for the agent's reply to the caller's last message and keep it as answer text."""
    for _ in range(3):
        turn = await flow.turn()
        if turn is None:
            return
        if is_holding(turn):
            flow.call.tag_last_agent_turn("holding")
            continue
        if is_idle_check(turn):
            flow.call.tag_last_agent_turn("idle")
        else:
            _keep_answer(flow, turn)
        return


async def _feedback(flow: _Flow, rng: random.Random) -> None:
    call = flow.call
    loop = asyncio.get_running_loop()
    deadline = loop.time() + FEEDBACK_TIMEOUT_S
    while loop.time() < deadline:
        turn = await flow.turn(max(1.0, deadline - loop.time()))
        if turn is None:
            break
        if is_holding(turn):
            continue
        if says(turn, dialogue.FEEDBACK_ASK):
            call.tag_last_agent_turn("feedback ask")
            flow.mark("feedback_asked", True)
            rating = flow.attempt.rating = rng.randint(1, 10)
            await flow.say(str(rating), "rating")
            flow.mark("feedback_answered", True, f"rated {rating}")
            return
        if rule := first_fit(dialogue.FEEDBACK_RULES, turn):
            await flow.say(rule.say, rule.tag)
        if call.closed:
            break
    flow.mark("feedback_asked", False,
              "the agent closed the call without asking for a rating" if call.closed
              else f"no rating request within {FEEDBACK_TIMEOUT_S}s of the thank-you")


async def _wait_close(flow: _Flow) -> None:
    call = flow.call
    loop = asyncio.get_running_loop()
    deadline = loop.time() + CLOSE_TIMEOUT_S
    while not call.closed and loop.time() < deadline:
        turn = await flow.turn(min(2.0, max(0.1, deadline - loop.time())))
        if turn and says(turn, dialogue.CLOSING):
            call.tag_last_agent_turn("closing")
        elif turn and asks(turn) and not call.closed:
            await flow.say(dialogue.GOODBYE, "goodbye")
    if await call.wait_closed(max(0.0, deadline - loop.time())):
        flow.mark("call_closed", True, f"the agent left and closed the room; the call took {mmss(_call_ms(call) / 1000)} "
                  f"(target under {mmss(CALL_TARGET_S)})")
    else:
        flow.mark("call_closed", False, f"the agent did not end the call within {CLOSE_TIMEOUT_S}s of the rating")


# ---------------------------------------------------------------------------
# Checks on the agent's logs, during the call
# ---------------------------------------------------------------------------


def _listed(descriptions: Sequence[str]) -> str:
    return ", ".join(f'"{d}"' for d in descriptions) or "-"


def _received(images: list[dict[str, Any]]) -> str:
    return _listed([i["description"] for i in images])


async def _check_image_triggered(flow: _Flow) -> None:
    """Did the agent show a picture while it talked the caller through the steps? Both halves must
    hold, and a miss always fails - never skipped:
      * its image tool fired: it searched its image store, picked a picture and pushed it to the
        caller's screen (`pushing_images` in its logs);
      * the test caller's screen received it (the agent's `display_images` call reached it)."""
    attempt = flow.attempt
    if (tail := flow.logs_for("image_triggered")) is None:
        return
    await tail.wait_for(lambda events: events.image_pushes, IMAGE_LOG_WAIT_S)
    events = tail.events()
    pushes = attempt.images = events.image_pushes
    attempt.images_received = list(flow.call.images)
    if not pushes:
        seen = events.image_outcomes
        why = counts_text(seen, "no image activity at all")
        if seen["searches"] and not seen["searches_with_candidates"]:
            flow.mark("image_triggered", False, f"the image tool searched {seen['searches']} time(s) but found no "
                      f"image for this topic in this model's image store ({why})")
        else:
            flow.mark("image_triggered", False, f"the agent never pushed an image to the caller ({why})")
        return
    await wait_until(lambda: flow.call.images, IMAGE_RECEIVE_WAIT_S)
    attempt.images_received = list(flow.call.images)
    shown = sum(p["images"] for p in pushes)
    queries = "; ".join(sorted({p["query"] for p in pushes if p["query"]}))
    flow.mark("image_triggered", bool(attempt.images_received),
              f"the image tool pushed {shown} image(s) in {len(pushes)} push(es), for: {queries or '-'}; "
              "the test caller's screen received "
              + (_received(attempt.images_received) if attempt.images_received else "none"))


def same_image(received: str, wanted: str) -> bool:
    """The agent sends the stored description with each image, so that is what identifies it."""
    def words(text: str) -> list[str]:
        return re.findall(r"[a-z0-9]+", text.lower())
    return words(received) == words(wanted)


async def _request_image(flow: _Flow, image: str) -> None:
    """Ask for one knowledge-base image by its description. Both halves must hold:
      * the image tool call: the agent's `share_images` tool runs for the request and settles with
        that image picked and shared (`discarded` - the same picture was shared just before - counts);
      * the image received: the test caller's screen gets that image (matched on its description;
        after a `discarded`, the earlier delivery counts)."""
    call, attempt = flow.call, flow.attempt
    request = attempt.image_request = {
        "description": image, "tool": None, "matched": False, "received": False, "receivedImages": [],
    }
    if (tail := flow.logs_for("image_requested")) is None:
        return
    log_from, screen_from = len(tail.lines), len(call.images)
    await flow.request(dialogue.ASK_IMAGE.format(description=image), "ask image")
    await _hear_image_reply(flow, lambda: any(r["status"] for r in tail.events(log_from).image_requests))

    events = tail.events(log_from)
    wanted = f'"{image}"'
    if not events.image_requests:
        why = counts_text(events.image_outcomes, "no image activity in its logs")
        flow.mark("image_requested", False, f"asked for {wanted}; the agent never called its image tool ({why})")
        return
    shared = ("shared", "discarded")
    hit = next((r for r in events.image_requests if r["status"] in shared
                and any(same_image(d, image) for d in r["descriptions"])), None)
    used = hit or events.image_requests[-1]
    request["tool"] = {"query": used["query"], "status": used["status"], "picked": used["descriptions"]}
    tool = f'share_images query="{used["query"]}" settled {used["status"] or "-"}'
    if hit:
        request["matched"] = True
        since = 0 if hit["status"] == "discarded" else screen_from  # discarded: it reached the screen earlier
        request["received"] = await wait_until(
            lambda: any(same_image(i["description"], image) for i in call.images[since:]), IMAGE_RECEIVE_WAIT_S)
        request["receivedImages"] = [
            item for item in call.images[since:] if same_image(item["description"], image)
        ]
        detail = (f"{wanted} shared by the image tool ({tool}) and received by the test caller's screen"
                  if request["received"] else
                  f"{wanted} shared by the image tool ({tool}), but the test caller's screen did not receive it "
                  f"(received: {_received(call.images[since:])})")
    elif used["status"] in shared:
        detail = f"asked for {wanted} but the image tool shared: {_listed(used['descriptions'])} ({tool})"
    elif used["status"] is None:
        detail = f"asked for {wanted}; the image tool had not finished within {IMAGE_REQUEST_WAIT_S}s ({tool})"
    else:
        detail = f"asked for {wanted}; the image tool did not share it ({tool})"
    flow.mark("image_requested", request["received"], detail)


async def _hear_image_reply(flow: _Flow, settled: Any) -> None:
    """Until the image tool has settled AND the agent has said how it went: left unread, that reply
    ("I don't have a picture of that... would you like me to describe it?") would be taken as its
    answer to the text request that comes next."""
    call = flow.call
    loop = asyncio.get_running_loop()
    deadline = loop.time() + IMAGE_REQUEST_WAIT_S
    confirmed, answered = 0, False
    while loop.time() < deadline and not (answered and settled()):
        turn = await flow.turn(min(2.0, max(0.1, deadline - loop.time())))
        if turn is None:
            if call.closed:
                return
            continue
        if is_holding(turn):
            call.tag_last_agent_turn("holding")
            continue
        call.tag_last_agent_turn("image reply")
        if says(turn, dialogue.IDLE):
            await flow.say(dialogue.STILL_HERE)
            continue
        answered = True
        if asks(turn) and confirmed < 2 and not settled():
            confirmed += 1
            answered = False  # it asked to confirm; its answer comes after the caller's yes
            await flow.say(dialogue.CONFIRM_IMAGE, "confirm image")


async def _check_text_triggered(flow: _Flow, sms_phone: str) -> None:
    """Did the agent send the text to the SMS number? Judged from its logs right after the text
    request, so it comes before the call moves on to thanks and feedback."""
    attempt = flow.attempt
    if (tail := flow.logs_for("text_triggered")) is None:
        return
    await tail.wait_for(lambda events: events.texts_to(sms_phone), TEXT_LOG_WAIT_S)
    events = tail.events()
    if not events.texts:
        flow.mark("text_triggered", False, f"no text appeared in the agent's logs within {TEXT_LOG_WAIT_S}s")
        return
    mine = events.texts_to(sms_phone)
    if not mine:
        flow.mark("text_triggered", False, "the agent texted " + ", ".join(sorted({mask(t["to"]) for t in events.texts}))
                  + f", not the {mask(sms_phone)} it was given")
        return
    # The trigger is what is tested. A refused delivery is recorded but never fails the call.
    attempt.text_delivery = events.text_delivery
    attempt.text_tool_trace = events.text_tool_trace
    flow.mark("text_triggered", True, f"text sent to the {mask(mine[-1]['to'])} (delivery: {attempt.text_delivery}); "
              f"tool trace: {' > '.join(attempt.text_tool_trace)}")


async def _check_callback_task(flow: _Flow, caller_phone: str) -> None:
    """Did the agent create the callback task, for the caller's number? Judged from its logs:
    the `request_callback` tool call and an accepted (2xx) reply from the task service."""
    if (tail := flow.logs_for("callback_task_created")) is None:
        return
    await tail.wait_for(lambda events: events.callback_created, CALLBACK_LOG_WAIT_S)
    events = tail.events()
    made = events.callback_created
    if not events.callback_tasks:
        passed, detail = False, f"no request_callback call in the agent's logs within {CALLBACK_LOG_WAIT_S}s"
    elif made is None:
        status = events.callback_tasks[-1]["status"]
        reply = f"HTTP {status}" if status is not None else "no reply logged"
        passed, detail = False, f"the task service did not accept the task ({reply})"
    elif last10(made["phone"]) != last10(caller_phone):
        passed, detail = False, f"the task was made for the {mask(made['phone'])}, not the caller's {mask(caller_phone)}"
    else:
        passed, detail = True, f"task created (HTTP {made['status']}) for the {mask(made['phone'])}: {made['reason']}"
    flow.mark("callback_task_created", passed, detail)


# ---------------------------------------------------------------------------
# After the call
# ---------------------------------------------------------------------------


def _call_ms(call: Call) -> int:
    """The call itself, join to hang-up."""
    return call.ms(call.room_closed_at or call.agent_left_at or call.now()) or 0


def _record_call_times(flow: _Flow) -> None:
    call, attempt = flow.call, flow.attempt
    attempt.call_ms = _call_ms(call)
    if call.started_at:
        ended = call.started_at + timedelta(milliseconds=attempt.call_ms)
        attempt.call_started_at = call.started_at.isoformat(timespec="milliseconds")
        attempt.call_ended_at = ended.isoformat(timespec="milliseconds")
    if attempt.call_ms > CALL_TARGET_S * 1000:
        print(f"[kb] NOTE the call took {mmss(attempt.call_ms / 1000)}, over the {mmss(CALL_TARGET_S)} target")


async def _after_the_call(flow: _Flow, selection: Selection) -> None:
    """Take the agent's logs to the end, print them, and check the call record and text."""
    attempt, tail = flow.attempt, flow.tail
    if tail is not None:
        lines = await tail.finish(CALL_LOG_WAIT_S)
        attempt.worker_log = render(lines)
        if not lines:
            attempt.worker_log_note = f"the agent's logs had no lines for this room ({tail.diagnosis()})"
    print(f"[kb] worker logs for {attempt.room}: {len(attempt.worker_log)} line(s)" +
          (f" - {attempt.worker_log_note}" if attempt.worker_log_note else ""))
    for line in attempt.worker_log:
        print(f"  [worker] {line}")
    if flow.answer_evaluation is not None:
        await flow.answer_evaluation
    if attempt.checkpoints["call_started"].passed:
        _check_call_log(flow)
    if attempt.checkpoints["text_asked"].passed is not None:  # None: the call never got as far as asking
        await _check_text_content(flow, selection)


def _check_call_log(flow: _Flow) -> None:
    """Did the agent write the call record with everything, and deliver it? The record's content
    itself goes to the webhook, so what its logs can show is that the transcript was analysed
    (turns), the summary and notes were extracted, and the record was accepted (2xx)."""
    attempt = flow.attempt
    if (tail := flow.logs_for("call_log_complete")) is None:
        return
    rec = tail.events().call_record
    delivered, turns = rec["delivered"], rec["turns"]
    if attempt.error and delivered is None:
        # The call broke down before its record was sent: that failure is already reported by the
        # checkpoint that broke, so this one is "not reached" rather than a second failure.
        attempt.checkpoints["call_log_complete"].detail = (
            f"not checked: the call ended early ({attempt.error[:90]}), so no call log was sent")
        return
    spoke = sum(e["role"] == "caller" for e in flow.call.events)
    checks = (
        (bool(rec["failure"]), rec["failure"]),
        (delivered is None, "the call log was never delivered to the webhook"),
        (delivered is not None and not accepted(delivered), f"the webhook answered {delivered}"),
        (turns is None, "the transcript was never analysed"),
        (turns == 0, f"the transcript was empty, the caller spoke {spoke} times"),
        *((name not in rec["fields"], f"no {name} extracted") for name in ("call_summary", "notes")),
    )
    problems = [problem for failed, problem in checks if failed]
    flow.mark("call_log_complete", not problems, "; ".join(problems) or (
        f"delivered {delivered}, {turns} transcript turns (the caller spoke {spoke} times), "
        f"fields {rec['fields']}, summary from {rec['summary_source'] or '-'}"))


async def _judge(selection: Selection, answer: list[str], what: str) -> tuple[Evaluation | None, bool, str]:
    """The LLM judge's verdict on an answer, or why there is none. Called only with ANSWER_CHECK=keywords+llm."""
    try:
        result = await evaluate(selection.question, selection.expected_steps, answer)
    except (LLMJudgeError, OpenAIError) as exc:
        detail = f"LLM evaluation failed ({type(exc).__name__}): {str(exc)[:300]}"
        print(f"[kb] {what} {detail}")
        return None, False, detail
    print(f"[kb] {what} LLM evaluation ({result.model}): {'PASS' if result.passed else 'FAIL'} - {result.reason}")
    return result, result.passed, f"LLM: {result.reason}"


async def _check(flow: _Flow, selection: Selection, name: str, answer: list[str], what: str) -> tuple[Validation, Evaluation | None]:
    """The keywords, always; the LLM judge too with ANSWER_CHECK=keywords+llm. Both must pass."""
    v = validate(selection.keywords, answer)
    print(f"[kb] {what} keywords:\n" + v.explain())
    passed, details = v.passed, [f"keywords: {keyword_detail(v)}"]
    result = None
    if settings.uses_llm():
        result, llm_passed, detail = await _judge(selection, answer, what)
        passed = passed and llm_passed
        details.append(detail)
    flow.mark(name, passed, "; ".join(details))
    return v, result


async def _check_answer_content(flow: _Flow, selection: Selection) -> None:
    attempt = flow.attempt
    attempt.keyword_check, attempt.validation = await _check(
        flow, selection, "answer_valid", attempt.answer_turns, "answer")


async def _check_text_content(flow: _Flow, selection: Selection) -> None:
    """The texted steps get the same check as the spoken answer."""
    attempt = flow.attempt
    events = flow.tail.events() if flow.tail is not None else None
    mine = events.texts_to(attempt.sms_phone) if events else []
    if not mine:
        flow.mark("text_valid", False, "no text to the SMS number to check")
        return
    attempt.text_to, attempt.text_message = mine[-1]["to"], mine[-1]["message"]
    attempt.text_delivery = events.text_delivery
    attempt.text_keyword_check, attempt.text_validation = await _check(
        flow, selection, "text_valid", [attempt.text_message], "text")


def keyword_detail(v: Validation) -> str:
    """One line for a keyword check: what was said, and what was not."""
    said = ", ".join(i.term for i in v.items if i.passed) or "none"
    if v.passed:
        return f"every keyword said: {said}"
    return (f"{len(v.items) - len(v.failures)} of {len(v.items)} keywords said ({said}); "
            "never said: " + ", ".join(i.term for i in v.failures))


def _close_unreached(attempt: Attempt) -> None:
    """A checkpoint the call never got to fails, unless it is optional."""
    for cp in attempt.checkpoints.values():
        if cp.passed is None:
            cp.detail = cp.detail or ("not asked" if cp.optional else "not reached")
            cp.passed = None if cp.optional else False


def _write_logs(attempt: Attempt) -> None:
    """Everything the room and the agent's worker logged, for engineers: report-internal/*-log-attempt-N.txt.
    Not part of the management report."""
    REPORT_INTERNAL.mkdir(parents=True, exist_ok=True)
    head = f"room={attempt.room} sid={attempt.room_sid or '-'} agent={attempt.agent_identity or '-'}"
    note = [attempt.worker_log_note] if attempt.worker_log_note else []
    for kind, lines in (("call", attempt.log), ("worker", note + attempt.worker_log)):
        path = REPORT_INTERNAL / f"{kind}-log-attempt-{attempt.number}.txt"
        path.write_text("\n".join([head, *lines]) + "\n", encoding="utf-8")
        print(f"[kb] {kind} log -> {path.relative_to(ROOT)}")
