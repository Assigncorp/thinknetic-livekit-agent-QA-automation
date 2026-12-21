"""
The deployed agent worker's own logs for one call, read with the LiveKit CLI.

Two parts:

  * LogTail follows `lk agent logs` for the whole call. The agent runs on LiveKit Cloud; the
    command replays recent history and then keeps streaming, one JSON object per line, each
    carrying the LiveKit room name in "room". There is no room filter and no end of stream, so it
    keeps the lines for our room and stops once the call's closing line has shown up.
  * CallEvents reads what happened out of those lines (texts, callback tasks, images, the call
    record) in one pass: each line goes to the handler registered for the word it starts with.

Needs the `lk` CLI on PATH (brew install livekit-cli) and the same LIVEKIT_URL /
LIVEKIT_API_KEY / LIVEKIT_API_SECRET the test already uses. AGENT_ID pins the
agent; otherwise it is looked up by AGENT_NAME.
"""

from __future__ import annotations

import asyncio
import json
import os
import re
import shutil
from collections import Counter, deque
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from typing import Any

from Utilities.helpers import last10, python_literal, wait_until

# The agent's last words about a call: its record was sent, or could not be. (voice_session_closed
# comes seconds BEFORE the record is analysed and sent, so it is not the end.)
CALL_DONE = ("call_log_delivered", "call_log_failed", "call_log_validation_failed")

LogLine = dict[str, Any]


# ---------------------------------------------------------------------------
# Following the logs
# ---------------------------------------------------------------------------


def unavailable_reason() -> str | None:
    """None when logs can be read, otherwise why not."""
    if not shutil.which("lk"):
        return "the `lk` CLI is not installed (brew install livekit-cli)"
    return None


async def _run(*args: str, timeout: float = 30) -> str:
    proc = await asyncio.create_subprocess_exec(
        "lk", *args, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT)
    try:
        out, _ = await asyncio.wait_for(proc.communicate(), timeout)
    except TimeoutError:
        proc.kill()
        await proc.wait()  # reap it, so no zombie process is left behind
        raise
    return out.decode("utf-8", "replace")


async def agent_id() -> str:
    if os.getenv("AGENT_ID"):
        return os.environ["AGENT_ID"]
    name = os.environ["AGENT_NAME"]
    out = await _run("agent", "list", "--json")
    for agent in json.loads(out[out.index("{"):]).get("agents", []):
        if agent.get("agentName") == name:
            return agent["agentId"]
    raise LookupError(f"no LiveKit Cloud agent named {name!r}")


def parse_line(line: str) -> LogLine | None:
    line = line.strip()
    if not line.startswith("{"):
        return None
    try:
        obj = json.loads(line)
    except ValueError:
        return None
    return obj if isinstance(obj, dict) else None


class LogTail:
    """`lk agent logs` running for the whole call, keeping only the lines for our room.

    Started before the call so the trigger of a text is already there when the call
    reaches it, with no waiting on a fresh replay of the history mid-call. The stream
    replays recent history first, then follows live."""

    def __init__(self, room: str) -> None:
        self.room = room
        self.lines: list[LogLine] = []
        self.done_seen = False
        self.agent = ""
        self.streamed = 0  # log lines lk printed, for every room
        self.stderr: deque[str] = deque(maxlen=20)  # the last lines lk printed on stderr
        self.ended_by_itself = False  # lk stopped before we stopped it
        self._stopping = False
        self._proc: asyncio.subprocess.Process | None = None
        self._tasks: list[asyncio.Task] = []

    async def start(self) -> None:
        self.agent = await agent_id()
        self._proc = await asyncio.create_subprocess_exec(
            "lk", "agent", "logs", "--id", self.agent, limit=1 << 22,  # tracebacks make long lines
            stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
        self._tasks = [asyncio.create_task(self._pump()), asyncio.create_task(self._pump_stderr())]

    async def _pump(self) -> None:
        assert self._proc is not None and self._proc.stdout is not None
        while raw := await self._proc.stdout.readline():
            obj = parse_line(raw.decode("utf-8", "replace"))
            if obj is None:
                continue
            self.streamed += 1
            if obj.get("room") == self.room:
                self.lines.append(obj)
                if any(k in str(obj.get("message", "")) for k in CALL_DONE):
                    self.done_seen = True
        self.ended_by_itself = not self._stopping

    async def _pump_stderr(self) -> None:
        assert self._proc is not None and self._proc.stderr is not None
        while raw := await self._proc.stderr.readline():
            if line := raw.decode("utf-8", "replace").strip():
                self.stderr.append(line[:300])

    def diagnosis(self) -> str:
        """What the log stream did, for when it had nothing for our room: which agent it read,
        how much it streamed, and whether lk stopped on its own and why."""
        parts = [f"lk agent logs --id {self.agent or '-'} streamed {self.streamed} line(s) for any room"]
        if self.ended_by_itself:
            code = self._proc.returncode if self._proc is not None else None
            parts.append(f"lk stopped by itself (exit code {code})")
        if self.stderr:
            parts.append("lk said: " + " | ".join(list(self.stderr)[-3:]))
        return "; ".join(parts)

    def events(self, since: int = 0) -> CallEvents:
        """What the lines so far say happened; `since` skips the lines before that index."""
        return CallEvents.read(self.lines[since:])

    async def wait_for(self, condition: Callable[[CallEvents], Any], timeout_s: float) -> bool:
        """True once condition(events so far) holds, False at the timeout."""
        return await wait_until(lambda: condition(self.events()), timeout_s, every_s=0.5)

    async def finish(self, timeout_s: float) -> list[LogLine]:
        """Wait for the call's closing lines (the agent writes them after the room is gone), then stop."""
        await wait_until(lambda: self.done_seen, timeout_s, every_s=0.5)
        await self.stop()
        return self.lines

    async def stop(self) -> None:
        self._stopping = True
        if self._proc is not None and self._proc.returncode is None:
            self._proc.kill()
        for task in self._tasks:
            task.cancel()
        if self._proc is not None:
            await self._proc.wait()


def render(lines: list[LogLine]) -> list[str]:
    """One readable line each: '2026-10-08T03:00:24 INFO call: message'."""
    return [f"{str(o.get('timestamp', ''))[:23]} {o.get('level', ''):<7} {o.get('name', '')}: {o.get('message', '')}"
            for o in lines]


# ---------------------------------------------------------------------------
# Reading what happened
# ---------------------------------------------------------------------------

_EVENT_WORD = re.compile(r"\w+")
_SENDING_TEXT = re.compile(r"sending_text to=(\S+) from=\S+ message=(.*)\Z", re.S)
_FAILURE_REASON = re.compile(r"reason=(.*?)(?: error=|\Z)", re.S)
_CALLBACK_ARGS = re.compile(r"args=(\{.*\})\s*\Z", re.S)
_STATUS = re.compile(r"status=(\d+)")
_SEARCH_QUERY = re.compile(r"query=('(?:[^'\\]|\\.)*'|\"(?:[^\"\\]|\\.)*\")\s*\Z")
_PUSHING_IMAGES = re.compile(r"pushing_images to=(\S+) images=(\d+)")
_IMAGE_REQUESTED = re.compile(r"image_requested query=(.*?) query_context=")
_DESCRIPTION = re.compile(r" description=(.*)\Z")
_SETTLED = re.compile(r"image_request_settled status=(\S+)")
_CANDIDATES = re.compile(r"candidates=(\d+)")
_STATUS_WORD = re.compile(r"status=(\w+)")
_REASON_WORD = re.compile(r"reason=(\w+)")
_TURNS = re.compile(r"turns=(\d+)")
_FIELDS = re.compile(r"fields=(\[.*?\])")
_RAW = re.compile(r"raw=(.*)\Z", re.S)

_TEXT_TOOL_STEPS = frozenset({"text_requested", "phone_number_confirmed", "sending_text", "sms_accepted",
                              "text_sent", "text_failed", "sms_send_rejected"})


def _group(pattern: re.Pattern[str], text: str, default: str = "") -> str:
    """The pattern's first group, or `default` when it is not in the text."""
    m = pattern.search(text)
    return m.group(1) if m else default


def accepted(status: int | None) -> bool:
    """An HTTP 2xx."""
    return status is not None and 200 <= status < 300


def _new_record() -> dict[str, Any]:
    return {"turns": None, "fields": [], "summary_source": "", "analysis": "", "delivered": None, "failure": ""}


@dataclass
class CallEvents:
    """What the agent logged about one call. Every list is oldest first."""

    # The texts it tried to send: {"to", "message", "timestamp"}.
    texts: list[dict[str, str]] = field(default_factory=list)
    # Why the SMS provider refused a text, one entry per failure.
    text_failures: list[str] = field(default_factory=list)
    # The steps of its send-text tool in order, repeats dropped (phone numbers left out):
    # text_requested -> phone_number_confirmed -> sending_text -> sms_accepted -> text_sent.
    text_tool_trace: list[str] = field(default_factory=list)
    # The callback tasks it tried to create: {"phone", "reason", "status", "timestamp"}; status is the
    # HTTP status of the tasks call that followed, None when no reply was logged.
    callback_tasks: list[dict[str, Any]] = field(default_factory=list)
    # The images it pushed to the caller's screen: {"query", "images", "to", "delivered", "timestamp"};
    # delivered is True/False, None when neither was logged.
    image_pushes: list[dict[str, Any]] = field(default_factory=list)
    # Its image tool calls (`share_images`, run when the caller asks for a picture): {"query", "status",
    # "descriptions", "timestamp"}; status is None while the call has not settled.
    image_requests: list[dict[str, Any]] = field(default_factory=list)
    # How its image searches ended, counted: {"searches": 4, "failed": 2, ...}. Says why no image was shown.
    image_outcomes: Counter[str] = field(default_factory=Counter)
    # The call's record: turns (transcript turns analysed, None if never logged), fields (the structured
    # fields extracted), summary_source, analysis (the preview the agent logs, cut at 160 characters),
    # delivered (HTTP status of the webhook POST, None if not delivered), failure ("" if nothing went wrong).
    call_record: dict[str, Any] = field(default_factory=_new_record)
    _image_query: str = ""  # the latest image search, which the next push belongs to

    @classmethod
    def read(cls, lines: Iterable[LogLine]) -> CallEvents:
        events = cls()
        for line in lines:
            msg = str(line.get("message", ""))
            word = _EVENT_WORD.match(msg)
            if word and (handler := _HANDLERS.get(word.group())):
                handler(events, msg, str(line.get("timestamp", "")))
        return events

    def texts_to(self, phone: str) -> list[dict[str, str]]:
        """The sent texts whose destination is `phone`."""
        return [t for t in self.texts if last10(t["to"]) == last10(phone)]

    @property
    def text_delivery(self) -> str:
        return "not delivered: " + "; ".join(self.text_failures) if self.text_failures else "accepted by the SMS provider"

    @property
    def callback_created(self) -> dict[str, Any] | None:
        """The latest callback task the task service accepted (HTTP 2xx), or None."""
        return next((t for t in reversed(self.callback_tasks) if accepted(t["status"])), None)

    # --- texts: `sending_text to=+1... from=+1... message='<body>'` comes just before the SMS provider gets it ---

    def _text_step(self, msg: str, _at: str) -> None:
        word = msg.split(" ", 1)[0]
        if word in _TEXT_TOOL_STEPS and self.text_tool_trace[-1:] != [word]:
            self.text_tool_trace.append(word)

    def _sending_text(self, msg: str, at: str) -> None:
        self._text_step(msg, at)
        if m := _SENDING_TEXT.match(msg):
            body = m.group(2).strip()  # logged as a Python string literal
            self.texts.append({"to": m.group(1), "message": str(python_literal(body, body)), "timestamp": at})

    def _text_refused(self, msg: str, at: str) -> None:
        self._text_step(msg, at)
        self.text_failures.append(_group(_FAILURE_REASON, msg, msg[:200]).strip())

    # --- callback: `api_call_requested tool=request_callback args={...}`, then a POST to .../locations/<id>/tasks
    # whose reply is logged as `api_responded <url> status=201` ---

    def _callback_requested(self, msg: str, at: str) -> None:
        if "tool=request_callback" in msg:
            args = python_literal(_group(_CALLBACK_ARGS, msg, "{}"), {})
            self.callback_tasks.append({"phone": str(args.get("phone_number", "")), "reason": str(args.get("reason", "")),
                                        "status": None, "timestamp": at})

    def _api_responded(self, msg: str, _at: str) -> None:
        if self.callback_tasks and self.callback_tasks[-1]["status"] is None and "/tasks " in msg + " ":
            if status := _group(_STATUS, msg):
                self.callback_tasks[-1]["status"] = int(status)

    # --- images shown with the steps: `searching_images ... query='auger'`, `image_search candidates=3 ...`,
    # `pushing_images to=<caller> images=1 ...`, then `images_delivered` or `image_push_failed` ---

    def _searching_images(self, msg: str, _at: str) -> None:
        self.image_outcomes["searches"] += 1
        query = _group(_SEARCH_QUERY, msg)
        self._image_query = str(python_literal(query, query))

    def _image_search(self, msg: str, _at: str) -> None:
        if msg.startswith("image_search candidates=") and int(_group(_CANDIDATES, msg, "0")) > 0:
            self.image_outcomes["searches_with_candidates"] += 1

    def _image_check_skipped(self, msg: str, _at: str) -> None:
        if reason := _group(_REASON_WORD, msg):
            self.image_outcomes[f"skipped:{reason}"] += 1

    def _pushing_images(self, msg: str, at: str) -> None:
        if m := _PUSHING_IMAGES.match(msg):
            self.image_pushes.append({"query": self._image_query, "images": int(m.group(2)), "to": m.group(1),
                                      "delivered": None, "timestamp": at})

    def _push_ended(self, delivered: bool) -> None:
        if self.image_pushes and self.image_pushes[-1]["delivered"] is None:
            self.image_pushes[-1]["delivered"] = delivered

    # --- the image asked for by name: `image_requested query=... query_context=...` opens a tool call,
    # `image_outcome_noted ... description=<what was picked>` follows, and `image_request_settled
    # status=shared|discarded|not_found|failed|unavailable` closes it (discarded: the same picture was shared
    # just before). One turned away early logs image_request_declined or no_screen_for_images instead ---

    @property
    def _open_request(self) -> dict[str, Any] | None:
        last = self.image_requests[-1] if self.image_requests else None
        return last if last and last["status"] is None else None

    def _image_requested(self, msg: str, at: str) -> None:
        if msg.startswith("image_requested "):
            self.image_requests.append({"query": _group(_IMAGE_REQUESTED, msg), "status": None, "descriptions": [],
                                        "timestamp": at})

    def _image_outcome(self, msg: str, _at: str) -> None:
        if status := _group(_STATUS_WORD, msg):
            self.image_outcomes[status] += 1
        picked = _group(_DESCRIPTION, msg).strip()
        if picked not in ("", "-") and (request := self._open_request):
            request["descriptions"].append(picked)

    def _request_ended(self, status: str) -> None:
        if request := self._open_request:
            request["status"] = status

    # --- the call's record: analysed by an LLM after the call, then POSTed to the webhook ---

    def _transcript_analyzed(self, msg: str, _at: str) -> None:
        if turns := _group(_TURNS, msg):
            self.call_record["turns"] = int(turns)

    def _call_summary(self, msg: str, _at: str) -> None:
        if msg.startswith("call_summary source="):
            self.call_record["summary_source"] = msg.split("source=", 1)[1].split()[0]

    def _structured_output(self, msg: str, _at: str) -> None:
        # `... name=call_analysis by=openai:gpt-4o-mini fields=['call_summary', ...] in 2805ms raw={...}`
        if msg.startswith("structured_output name=call_analysis"):
            self.call_record["fields"] = list(python_literal(_group(_FIELDS, msg, "[]"), []))
            self.call_record["analysis"] = _group(_RAW, msg)

    def _record_delivered(self, msg: str, _at: str) -> None:
        self.call_record["delivered"] = int(_group(_STATUS, msg, "0"))

    def _record_failed(self, msg: str, _at: str) -> None:
        self.call_record["failure"] = msg[:200]


# The word a log message starts with -> what to do with it. To read a new kind of line, add it here.
_HANDLERS: dict[str, Callable[[CallEvents, str, str], None]] = {
    "text_requested": CallEvents._text_step,
    "phone_number_confirmed": CallEvents._text_step,
    "sms_accepted": CallEvents._text_step,
    "text_sent": CallEvents._text_step,
    "sending_text": CallEvents._sending_text,
    "text_failed": CallEvents._text_refused,
    "sms_send_rejected": CallEvents._text_refused,
    "api_call_requested": CallEvents._callback_requested,
    "api_responded": CallEvents._api_responded,
    "searching_images": CallEvents._searching_images,
    "image_search": CallEvents._image_search,
    "image_check_skipped": CallEvents._image_check_skipped,
    "pushing_images": CallEvents._pushing_images,
    "images_delivered": lambda events, _msg, _at: events._push_ended(True),
    "image_push_failed": lambda events, _msg, _at: events._push_ended(False),
    "image_requested": CallEvents._image_requested,
    "image_outcome_noted": CallEvents._image_outcome,
    "image_request_settled": lambda events, msg, _at: events._request_ended(_group(_SETTLED, msg, "-")),
    "image_request_declined": lambda events, _msg, _at: events._request_ended("declined"),
    "no_screen_for_images": lambda events, _msg, _at: events._request_ended("no_screen"),
    "transcript_analyzed": CallEvents._transcript_analyzed,
    "call_summary": CallEvents._call_summary,
    "structured_output": CallEvents._structured_output,
    "call_log_delivered": CallEvents._record_delivered,
    "call_log_failed": CallEvents._record_failed,
    "call_log_validation_failed": CallEvents._record_failed,
}
