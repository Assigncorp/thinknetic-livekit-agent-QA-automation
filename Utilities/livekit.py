"""
One call to the deployed agent, driven over the LiveKit SDK.

We get the token the way the product page does, from its backend's session endpoint. The token
dispatches the agent, so the agent joins the moment we do. On the wire:

  * the agent is a kind=AGENT participant;
  * each agent turn is one text stream on `lk.transcription`;
  * `lk.agent.state` walks listening -> thinking -> speaking -> listening, and a
    message sent while the agent is not listening is dropped;
  * the caller types on `lk.chat`.
"""

from __future__ import annotations

import asyncio
import base64
import json
import os
import ssl
import urllib.error
import urllib.request
from datetime import datetime, timezone
from typing import Any

AGENT_KIND = 4
SESSION_TIMEOUT_S = 20  # for the page's backend to answer
RECONNECTING = 2  # rtc.ConnectionState.CONN_RECONNECTING
DROP_WINDOW_S = 15  # the agent leaving this soon after our connection dropped is put down to the drop


class SessionError(RuntimeError):
    """The product page's backend did not give a session, so there is no call to join."""


def page_session(caller: dict[str, str]) -> tuple[str, str, str]:
    """(LiveKit URL, token, room name) from the product page's own session endpoint, as when a visitor
    fills in the page's form. The backend picks the agent and its product context; the token dispatches
    the agent into a fresh room. Blocking: call it in a thread."""
    _use_certifi()
    url = (f"{os.environ['APP_BASE_URL'].rstrip('/')}/api/v1/public/organizations/{os.environ['ORG_SLUG']}"
           f"/products/{os.environ['PRODUCT_SLUG']}/assistant-session")
    form = {"serial_number": caller["serial"], "customer_name": caller["name"],
            "company_name": caller["company"], "phone": caller["phone"]}
    request = urllib.request.Request(url, data=json.dumps(form).encode(), method="POST",
                                     headers={"Content-Type": "application/json", "Accept": "application/json"})
    try:
        with urllib.request.urlopen(request, timeout=SESSION_TIMEOUT_S) as response:
            body = json.load(response)
        server_url, token = body["server_url"], body["participant_token"]
        return server_url, token, _room_name(token)
    except urllib.error.HTTPError as exc:
        raise SessionError(f"POST {url} answered {exc.code}: {exc.read()[:300].decode('utf-8', 'replace')}") from exc
    except OSError as exc:  # URLError and timeouts
        raise SessionError(f"POST {url} failed: {exc}") from exc
    except (ValueError, KeyError, TypeError) as exc:
        raise SessionError(f"POST {url} did not return a usable session ({type(exc).__name__})") from exc


def _room_name(token: str) -> str:
    """The room the token is for. The agent's logs are followed by this name, before the call joins."""
    payload = token.split(".")[1] if token.count(".") == 2 else ""
    return json.loads(base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4)))["video"]["room"]


def _use_certifi() -> None:
    try:
        import certifi

        os.environ.setdefault("SSL_CERT_FILE", certifi.where())
        ssl._create_default_https_context = lambda: ssl.create_default_context(cafile=certifi.where())  # noqa: SLF001
    except ImportError:  # pragma: no cover
        pass


class AgentNeverJoined(AssertionError):
    pass


class Call:
    def __init__(self, url: str, token: str) -> None:
        self.url = url
        self.token = token
        self.room: Any = None
        self.room_sid = ""  # LiveKit's room ID (RM_...), the reference to look the call up by
        self.agent_identity: str | None = None
        self.agent_state: str | None = None
        # Every turn, in order: {"role": "agent"|"caller", "text", "atMs", "openedMs", "tag"}.
        # Times are ms since connect() started.
        self.events: list[dict[str, Any]] = []
        self.t0 = 0.0
        self.started_at: datetime | None = None
        self.agent_joined_at: float | None = None
        self.agent_left_at: float | None = None
        self.room_closed_at: float | None = None
        self.dropped_at: float | None = None  # when our own connection to LiveKit last dropped
        self._closed = asyncio.Event()
        self._agent_joined = asyncio.Event()
        self._state_changed = asyncio.Event()
        self._turns: asyncio.Queue[tuple[float, str]] = asyncio.Queue()  # (opened, text)
        # Everything the room delivered, in order, for debugging: "12.3s  state  speaking".
        self.log_lines: list[str] = []
        self.images: list[dict[str, Any]] = []  # what the agent pushed to this caller's screen (display_images RPC)
        self.open_streams = 0
        self._tasks: set[asyncio.Task] = set()

    async def connect(self, agent_join_timeout_s: float) -> None:
        from livekit import rtc

        _use_certifi()
        self.room = rtc.Room()
        room = self.room

        @room.on("participant_connected")
        def _joined(p: Any) -> None:
            self.note("participant", f"joined {p.identity} kind={int(p.kind)} name={p.name!r}")
            self._maybe_agent(p)

        @room.on("participant_disconnected")
        def _left(p: Any) -> None:
            self.note("participant", f"left {p.identity}")
            if p.identity == self.agent_identity and self.agent_left_at is None:
                self.agent_left_at = self.now()
                self._end()

        @room.on("disconnected")
        def _gone(*args: Any) -> None:
            self.note("room", f"disconnected {' '.join(str(a) for a in args)}".strip())
            if self.room_closed_at is None:
                self.room_closed_at = self.now()
            self._end()

        @room.on("participant_attributes_changed")
        def _attrs(changed: dict[str, str], p: Any) -> None:
            self.note("attributes", f"{p.identity} {changed}")
            if p.identity == self.agent_identity and "lk.agent.state" in changed:
                self.agent_state = changed["lk.agent.state"]
                self._state_changed.set()

        def _transcription(reader: Any, sender: str) -> None:
            task = asyncio.create_task(self._read_turn(reader, sender))
            self._tasks.add(task)
            task.add_done_callback(self._tasks.discard)

        room.register_text_stream_handler("lk.transcription", _transcription)

        @room.on("data_received")
        def _data(packet: Any) -> None:
            who = getattr(getattr(packet, "participant", None), "identity", "?")
            raw = bytes(getattr(packet, "data", b""))
            self.note("data", f"from {who} topic={getattr(packet, 'topic', None)!r} "
                              f"{raw[:500].decode('utf-8', 'replace')!r}")

        @room.on("transcription_received")
        def _legacy_transcription(segments: Any, p: Any, track: Any) -> None:
            for seg in segments:
                if getattr(seg, "final", False):
                    self.note("transcription", f"{getattr(p, 'identity', '?')}: {seg.text}")

        @room.on("participant_metadata_changed")
        def _meta(p: Any, _old: Any, new: Any) -> None:
            self.note("metadata", f"{p.identity} {str(new)[:300]}")

        @room.on("track_published")
        def _published(pub: Any, p: Any) -> None:
            self.note("track", f"{p.identity} published {getattr(pub, 'kind', '')} {getattr(pub, 'name', '')}")

        @room.on("connection_state_changed")
        def _conn(state: Any) -> None:
            self.note("connection", str(state))
            if int(state) == RECONNECTING:
                self.dropped_at = self.now()

        self.t0 = asyncio.get_running_loop().time()
        self.started_at = datetime.now(timezone.utc)  # wall clock at t0: the call's start
        await room.connect(self.url, self.token)
        try:
            self.room_sid = await asyncio.wait_for(room.sid, 5)
        except Exception:  # noqa: BLE001 - the room name still identifies the call
            pass
        self._register_image_receiver()
        for p in room.remote_participants.values():
            self._maybe_agent(p)
        try:
            await asyncio.wait_for(self._agent_joined.wait(), agent_join_timeout_s)
        except TimeoutError as exc:
            raise AgentNeverJoined(
                f"connected but no agent joined within {agent_join_timeout_s:.0f}s - "
                f"check that the agent the page's backend dispatches is running"
            ) from exc

    def _register_image_receiver(self) -> None:
        """Act as the caller's screen: the agent shows images by an RPC call, and without a handler
        that push fails with 'Method not supported at destination' whatever the agent did right."""
        async def display_images(data: Any) -> str:
            try:
                body = json.loads(data.payload)
            except ValueError:
                body = {}
            images = body.get("images") if isinstance(body, dict) else None
            for img in images or []:
                self.images.append({"description": str(img.get("description", "")), "urls": list(img.get("urls") or [])})
            self.note("images", f"received {len(images or [])} image(s): "
                                + ", ".join(str(i.get("description", "?")) for i in images or []))
            return "ok"

        try:
            self.room.local_participant.register_rpc_method("display_images", display_images)
        except Exception as exc:  # noqa: BLE001 - the pushes then fail on the agent's side; the check says so
            self.note("images", f"could not register the image receiver: {exc}")

    def _maybe_agent(self, p: Any) -> None:
        if int(p.kind) == AGENT_KIND and self.agent_identity is None:
            self.agent_identity = p.identity
            self.agent_state = p.attributes.get("lk.agent.state")
            self.agent_joined_at = self.now()
            self._agent_joined.set()

    def now(self) -> float:
        return asyncio.get_running_loop().time()

    def ms(self, t: float | None) -> int | None:
        return None if t is None else int((t - self.t0) * 1000)

    async def _read_turn(self, reader: Any, sender: str) -> None:
        opened = self.now()
        text = ""
        self.open_streams += 1
        try:
            async for chunk in reader:
                text += chunk
        except Exception:  # noqa: BLE001 - a stream cut off by hang-up
            return
        finally:
            self.open_streams -= 1
        text = text.strip()
        if not text or sender == self.room.local_participant.identity:
            return
        self.events.append({"role": "agent", "text": text, "openedMs": self.ms(opened),
                            "atMs": self.ms(self.now()), "tag": ""})
        self._log("AGENT ", text)
        await self._turns.put((opened, text))

    def note(self, kind: str, text: str) -> None:
        """One line of what the room delivered, printed as it arrives and kept for the call log."""
        try:
            at = (self.ms(self.now()) or 0) / 1000
        except RuntimeError:  # no running loop (late callback during teardown)
            at = 0.0
        line = f"{at:6.1f}s  {kind:<13} {text}"
        self.log_lines.append(line)
        print(f"  [room] {line}", flush=True)

    def _log(self, who: str, text: str) -> None:
        """Each turn as it happens, in full, so a long call shows progress instead of looking hung."""
        at = (self.ms(self.now()) or 0) / 1000  # once, so the printed line and the log line agree
        print(f"  [call {at:6.1f}s] {who}: {text}", flush=True)
        self.log_lines.append(f"{at:6.1f}s  {who.strip().lower():<13} {text}")

    async def next_agent_turn(self, timeout_s: float) -> tuple[float, str]:
        """(when the turn started streaming, its text). Gives up at once - with
        TimeoutError - when the agent has left and nothing is left to read."""
        if not self._turns.empty():
            return self._turns.get_nowait()
        get = asyncio.ensure_future(self._turns.get())
        closed = asyncio.ensure_future(self._closed.wait())
        try:
            done, _ = await asyncio.wait({get, closed}, timeout=timeout_s, return_when=asyncio.FIRST_COMPLETED)
        finally:
            closed.cancel()
            if not get.done():
                get.cancel()
        if get in done:
            return get.result()
        raise TimeoutError

    def drop_unread_turns(self) -> int:
        """Forget agent turns that arrived while nobody was reading (they stay in the call log).
        Returns how many were dropped."""
        dropped = 0
        while not self._turns.empty():
            self._turns.get_nowait()
            dropped += 1
        return dropped

    @property
    def caller_spoke_last(self) -> bool:
        """The caller's last message has had no agent turn after it yet."""
        return bool(self.events) and self.events[-1]["role"] == "caller"

    @property
    def agent_waiting(self) -> bool:
        """Nothing streaming and the agent listening: it is the caller's turn."""
        return self.open_streams == 0 and self.agent_state in (None, "listening")

    def _end(self) -> None:
        """The agent is gone or the room is: wake whoever is waiting for either."""
        self._closed.set()
        self._state_changed.set()

    def _end_reason(self) -> str:
        """Why the call is over. After a dropped connection LiveKit may put a new agent in the room;
        it knows nothing of this call, so the call cannot go on with it."""
        ended = self.agent_left_at or self.room_closed_at
        if self.dropped_at is not None and ended is not None and 0 <= ended - self.dropped_at <= DROP_WINDOW_S:
            return (f"connection lost: the test caller's connection to LiveKit dropped at "
                    f"{(self.ms(self.dropped_at) or 0) / 1000:.1f}s and the agent left the call")
        return "the agent left the call"

    async def wait_listening(self, timeout_s: float) -> None:
        """Messages sent while the agent is thinking or speaking are dropped."""
        loop = asyncio.get_running_loop()
        deadline = loop.time() + timeout_s
        while self.agent_state not in (None, "listening"):
            if self.closed:
                raise AssertionError(self._end_reason())  # its last state never changes again
            self._state_changed.clear()
            remaining = deadline - loop.time()
            if remaining <= 0:
                raise AssertionError(f"agent stuck in state {self.agent_state!r}")
            try:
                await asyncio.wait_for(self._state_changed.wait(), remaining)
            except TimeoutError:
                pass

    async def say(self, text: str, tag: str = "") -> None:
        if self.closed:
            raise AssertionError(f"{self._end_reason()} before the caller could say: {text!r}")
        at = self.ms(self.now())
        self.events.append({"role": "caller", "text": text, "openedMs": at, "atMs": at, "tag": tag})
        self._log("CALLER", text)
        await asyncio.wait_for(self.room.local_participant.send_text(text, topic="lk.chat"), 15)

    def tag_last_agent_turn(self, tag: str) -> None:
        for e in reversed(self.events):
            if e["role"] == "agent":
                e["tag"] = e["tag"] or tag
                return

    @property
    def closed(self) -> bool:
        return self._closed.is_set()

    async def wait_closed(self, timeout_s: float) -> bool:
        """True once the agent has left or the room is gone (the agent deletes
        the room right after its closing line)."""
        try:
            await asyncio.wait_for(self._closed.wait(), timeout_s)
            return True
        except TimeoutError:
            return False

    async def hang_up(self) -> None:
        """Always safe: never leave a room open, even if it is already gone."""
        if self.room is not None and self.room_closed_at is None:
            try:
                await asyncio.wait_for(self.room.disconnect(), 10)
            except Exception:  # noqa: BLE001 - already closed by the agent
                pass
        for task in list(self._tasks):
            task.cancel()
