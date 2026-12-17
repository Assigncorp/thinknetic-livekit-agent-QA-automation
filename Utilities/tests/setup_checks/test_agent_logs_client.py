"""Reading what happened on a call out of the agent's worker logs. Offline.

The lines mirror what `lk agent logs` printed for a real call on the deployed agent.
"""

from __future__ import annotations

import pytest

from Utilities.helpers import wait_until
from Utilities.keyword_validator import validate
from Utilities.tools import CallEvents, LogTail, render

pytestmark = pytest.mark.setup_checks

BODY = "1. Jack the machine up.\n2. Disconnect the 50-pin connector.\nCAUTION: Do not crank engine with gate valve closed."


def line(message: str, room: str = "qa-kb-1", name: str = "tool.external-actions") -> dict:
    return {"message": message, "level": "INFO", "name": name, "room": room, "timestamp": "2026-10-08T06:00:43.989+00:00"}


def test_the_text_body_is_read_back_exactly():
    logged = f"sending_text to=+14805550142 from=+18185729960 message={BODY!r}"
    [sent] = CallEvents.read([line("phone_number_confirmed to=+14805550142"), line(logged)]).texts
    assert sent["to"] == "+14805550142"
    assert sent["message"] == BODY


def test_no_text_means_no_entries():
    assert CallEvents.read([line("call_started"), line("images_shown")]).texts == []


def test_a_rejected_text_reports_why():
    lines = [line("sms_send_rejected to=+14805550142 code=21614 chars=1066 parts=1 reason=that number can't receive texts - it looks like a landline"),
             line("text_failed to=+14805550142 reason=that number can't receive texts - it looks like a landline error=SmsSendError Traceback ...")]
    assert CallEvents.read(lines).text_failures == ["that number can't receive texts - it looks like a landline"] * 2
    assert CallEvents.read([line("sending_text to=+1 from=+1 message='x'")]).text_failures == []


def test_render_is_one_readable_line_each():
    [out] = render([line("hello")])
    assert out.startswith("2026-10-08T06:00:43.989 INFO") and out.endswith("tool.external-actions: hello")


def test_a_logged_text_is_validated_like_a_spoken_answer():
    body = "1. Park/Drive switch to PARK\n2. Joystick in NEUTRAL"
    [sent] = CallEvents.read([line(f"sending_text to=+14805550142 from=+18185729960 message={body!r}")]).texts
    v = validate(["park", "neutral", "idle"], [sent["message"]])
    assert [i.term for i in v.failures] == ["idle"]  # two of the three keywords only
    assert not v.passed


async def test_the_tail_keeps_only_this_rooms_lines_and_knows_when_the_call_is_done(tmp_path, monkeypatch):
    """A stand-in `lk` prints what `lk agent logs` prints: JSON lines for many rooms."""
    import json
    import stat

    rows = [
        {"message": "call_started", "room": "qa-kb-other", "name": "call"},
        {"message": "sending_text to=+16025550199 from=+1 message='1. Jack it up.'", "room": "qa-kb-mine", "name": "tool.external-actions"},
        {"message": "call_log_delivered status=200", "room": "qa-kb-mine", "name": "call-log"},
        {"message": "call_log_delivered status=200", "room": "qa-kb-other", "name": "call-log"},
    ]
    fake = tmp_path / "lk"
    fake.write_text("#!/bin/sh\ncat <<'EOF'\nUsing agent [CA_x]\n" + "\n".join(json.dumps(r) for r in rows) + "\nEOF\nsleep 30\n")
    fake.chmod(fake.stat().st_mode | stat.S_IEXEC)
    monkeypatch.setenv("PATH", f"{tmp_path}:/usr/bin:/bin")
    monkeypatch.setenv("AGENT_ID", "CA_x")

    tail = LogTail("qa-kb-mine")
    await tail.start()
    try:
        assert await tail.wait_for(lambda events: events.texts_to("6025550199"), 5)
        lines = await tail.finish(5)
    finally:
        await tail.stop()
    assert {o["room"] for o in lines} == {"qa-kb-mine"}
    assert tail.done_seen and len(lines) == 2
    assert "streamed 4 line(s)" in tail.diagnosis() and "stopped by itself" not in tail.diagnosis()


async def test_when_lk_fails_the_tail_says_why(tmp_path, monkeypatch):
    """A stand-in `lk` that refuses, the way a CI run with no access to the agent's logs might."""
    import stat

    fake = tmp_path / "lk"
    fake.write_text("#!/bin/sh\necho 'Error: unauthorized: no access to agent logs' >&2\nexit 1\n")
    fake.chmod(fake.stat().st_mode | stat.S_IEXEC)
    monkeypatch.setenv("PATH", f"{tmp_path}:/usr/bin:/bin")
    monkeypatch.setenv("AGENT_ID", "CA_x")

    tail = LogTail("qa-kb-mine")
    await tail.start()
    # As long as it takes to exit: a busy machine can need more than a second to start it.
    assert await wait_until(lambda: tail.ended_by_itself and tail.stderr and tail._proc.returncode is not None, 30)
    lines = await tail.finish(0)
    why = tail.diagnosis()
    assert lines == []
    assert "--id CA_x streamed 0 line(s)" in why and "exit code 1" in why and "unauthorized" in why


# What the deployed agent logged for a real callback request (shortened).
CB_ARGS = "api_call_requested tool=request_callback args={'phone_number': '4805550142', 'reason': 'Caller wants a call back about the engine start.'}"
CB_POST = "calling_api POST https://etnyre-dev.thinknetic.app/api/v1/organizations/1/locations/90001/tasks query=[] body={'title': 'Callback requested'}"
CB_OK = "api_responded https://etnyre-dev.thinknetic.app/api/v1/organizations/1/locations/90001/tasks status=201 chars=1315 in 1370ms"


def test_a_created_callback_task_is_read_from_the_logs():
    lines = [line(CB_ARGS, name="tool.http-request"), line(CB_POST, name="http-request"), line(CB_OK, name="http-request")]
    [task] = CallEvents.read(lines).callback_tasks
    assert task["phone"] == "4805550142" and task["status"] == 201 and "engine start" in task["reason"]
    assert CallEvents.read(lines).callback_created == task


def test_no_callback_call_means_no_task():
    assert CallEvents.read([line("call_started"), line(CB_OK, name="http-request")]).callback_tasks == []
    assert CallEvents.read([]).callback_created is None


def test_a_callback_the_task_service_refused_is_not_created():
    refused = CB_OK.replace("status=201", "status=500")
    lines = [line(CB_ARGS), line(refused)]
    assert CallEvents.read(lines).callback_tasks[0]["status"] == 500
    assert CallEvents.read(lines).callback_created is None


def test_a_callback_with_no_logged_reply_is_not_created():
    assert CallEvents.read([line(CB_ARGS)]).callback_created is None


def test_another_apis_reply_is_not_taken_for_the_task_reply():
    other = "api_responded https://x.example/api/v1/lookup status=200 chars=3 in 10ms"
    assert CallEvents.read([line(CB_ARGS), line(other)]).callback_created is None


def _rows(*msgs):
    return [{"message": m, "room": "r", "name": "call"} for m in msgs]


def test_call_record_reads_what_the_agent_logged_about_the_record():
    rec = CallEvents.read(_rows(
        "voice_session_closed reason=CloseReason.USER_INITIATED",
        "structured_output name=call_analysis by=openai:gpt-4o-mini fields=['call_summary', 'notes'] in 2805ms raw={'call_summary': 'Caller asked', 'notes': ['amber falcon']}",
        "transcript_analyzed turns=31 chars=4000 analyses=['call_analysis'] fields=['call_analysis']",
        "call_summary source=structured_data",
        "call_log_delivered status=200")).call_record
    assert rec["turns"] == 31 and rec["fields"] == ["call_summary", "notes"]
    assert rec["summary_source"] == "structured_data" and rec["delivered"] == 200 and not rec["failure"]
    assert "amber falcon" in rec["analysis"]


def test_call_record_reports_a_failed_delivery_and_an_empty_extraction():
    rec = CallEvents.read(_rows("transcript_analyzed turns=0 chars=0 analyses=[] fields=-", "call_log_failed status=500")).call_record
    assert rec["turns"] == 0 and rec["fields"] == [] and rec["delivered"] is None and "500" in rec["failure"]


def test_image_pushes_are_read_with_their_query_and_delivery():
    lines = [
        line("searching_images kb_id=1 scope={'product_id': 2} query='auger'", name="image-sharing"),
        line("pushing_images to=qa-caller-1 images=1 chat_id='got it' bytes=376", name="image-sharing"),
        line("image_push_failed to=qa-caller-1 error=RpcError\nTraceback ...", name="image-sharing"),
        line("searching_images kb_id=1 scope={} query='auger speed setting adjustment'", name="image-sharing"),
        line("pushing_images to=qa-caller-1 images=2 chat_id='step 2' bytes=405", name="image-sharing"),
        line("images_delivered ack='ok'", name="image-sharing"),
    ]
    first, second = CallEvents.read(lines).image_pushes
    assert (first["query"], first["images"], first["delivered"]) == ("auger", 1, False)
    assert (second["query"], second["images"], second["delivered"]) == ("auger speed setting adjustment", 2, True)


def test_no_image_push_and_the_reasons_why():
    lines = [line("searching_images kb_id=1 query='auger'"), line("image_outcome_noted status=not_found query='auger'"),
             line("image_check_skipped reason=product_not_resolved product_id=-")]
    assert CallEvents.read(lines).image_pushes == []
    assert CallEvents.read(lines).image_outcomes == {"searches": 1, "not_found": 1, "skipped:product_not_resolved": 1}


def test_text_tool_trace_keeps_the_order_and_drops_repeats():
    lines = [line(m) for m in ("text_requested settling the number (chars=10)", "phone_number_confirmed to=+1",
                               "sending_text to=+1 from=+1 message='x'", "sms_accepted to=+1", "sms_accepted again",
                               "text_sent to=+1 parts=1")]
    assert CallEvents.read(lines).text_tool_trace == ["text_requested", "phone_number_confirmed", "sending_text",
                                                "sms_accepted", "text_sent"]


def test_image_tool_call_is_read_with_what_it_shared():
    lines = [
        line("image_requested query=Air oiler query_context=-", name="product-kb-tools"),
        line("searching_images kb_id=k scope={} query='Air oiler'", name="image-sharing"),
        line("pushing_images to=qa-caller-1 images=1 chat_id=None bytes=376", name="image-sharing"),
        line("images_delivered ack='ok'", name="image-sharing"),
        line("image_outcome_noted status=shared query='Air oiler' description=Air oiler", name="image-sharing"),
        line("image_request_settled status=shared query=Air oiler", name="product-kb-tools"),
    ]
    [call] = CallEvents.read(lines).image_requests
    assert (call["query"], call["status"], call["descriptions"]) == ("Air oiler", "shared", ["Air oiler"])


def test_image_tool_call_not_found_or_unsettled():
    found_nothing = [line("image_requested query=Gate valve query_context=hopper"),
                     line("image_outcome_noted status=not_found query='Gate valve' description=-"),
                     line("image_request_settled status=not_found query=Gate valve")]
    assert CallEvents.read(found_nothing).image_requests[0] | {"timestamp": ""} == {
        "query": "Gate valve", "status": "not_found", "descriptions": [], "timestamp": ""}
    assert CallEvents.read([line("image_requested query=Pumps query_context=-")]).image_requests[0]["status"] is None
    assert CallEvents.read([line("image_requested query=Pumps query_context=-"),
                                     line("no_screen_for_images reason=no_screen_participant")]).image_requests[0]["status"] == "no_screen"


def test_side_channel_outcomes_outside_a_tool_call_are_ignored():
    assert CallEvents.read([line("image_outcome_noted status=shared query='x' description=Air oiler")]).image_requests == []


def test_one_pass_reads_a_whole_call():
    events = CallEvents.read([line("sending_text to=+16025550199 from=+1 message='x'"), line(CB_ARGS), line(CB_OK),
                              line("searching_images query='auger'"), line("pushing_images to=c images=1"), line("unknown_event a=1"),
                              line("call_log_delivered status=200")])
    assert len(events.texts) == len(events.callback_tasks) == len(events.image_pushes) == 1
    assert events.call_record["delivered"] == 200


def test_only_texts_to_the_asked_number_count():
    events = CallEvents.read([line("sending_text to=+14805550142 from=+1 message='a'"),
                              line("sending_text to=+16025550199 from=+1 message='b'")])
    assert [t["message"] for t in events.texts_to("6025550199")] == ["b"]
    assert events.texts_to("6025550100") == []
