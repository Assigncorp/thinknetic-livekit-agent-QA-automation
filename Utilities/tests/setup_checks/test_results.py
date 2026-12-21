"""After a call: reading the agent's logs, checking the answer, and the report. Offline."""

from __future__ import annotations

import json

import pytest

from Utilities import answer_check
from Utilities.answer_check import Keyword, normalize, validate
from Utilities.helpers import wait_until
from Utilities.html_report import (call_summary, render_answer_check, render_evaluation, render_expected_steps, render_images,
                                   render_tool_calls)
from Utilities.tools import CallEvents, LogTail, render

pytestmark = pytest.mark.setup_checks


# ---------------------------------------------------------------------------
# The agent's logs. The lines mirror what `lk agent logs` printed for a real call
# ---------------------------------------------------------------------------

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


# ---------------------------------------------------------------------------
# The answer: keywords
# ---------------------------------------------------------------------------

STARTUP = ["park", "neutral", "idle"]


def test_spoken_one_step_per_turn_passes():
    turns = ["Sure. First, make sure the park drive switch is set to park. Let me know when that's done.",
             "Next, check the joystick is centred in neutral.",
             "Then put the throttle switch on idle."]
    v = validate(STARTUP, turns)
    assert v.passed
    assert [i.turn for i in v.items] == [0, 1, 2]
    assert v.items[0].said == "First, make sure the park drive switch is set to park."


def test_order_does_not_matter():
    assert validate(STARTUP, ["Throttle to idle, joystick in neutral, and the switch in park."]).passed


def test_a_missing_keyword_fails_and_is_named():
    v = validate(STARTUP, ["Put the switch in park.", "Set the throttle to idle."])
    assert not v.passed
    assert [i.term for i in v.failures] == ["neutral"]
    assert v.score == pytest.approx(2 / 3)
    assert "NOT SAID] neutral" in v.explain()


def test_keywords_match_whole_words_only():
    assert not validate(["park"], ["Set the parking brake."]).passed
    assert not validate(["idle"], ["It sat idling."]).passed


def test_plurals_count_as_the_keyword():
    assert validate(["idle"], ["The engine idles for a minute."]).passed


def test_case_punctuation_and_markdown_are_ignored():
    assert validate(["idle"], ["**IDLE**"]).passed
    assert validate(["park"], ["the Park/Drive switch"]).passed


def test_a_synonym_counts_for_its_keyword():
    kw = Keyword.parse({"term": "neutral", "synonyms": ["center position"]})
    v = validate([kw], ["Keep the joystick in the center position."])
    assert v.passed and v.items[0].said_as == "center position"


def test_a_phrase_keyword_needs_its_words_together():
    assert validate(["walk-around check"], ["Did you do your walk around checks?"]).passed
    assert not validate(["walk-around check"], ["Walk to the cab and check the gauges."]).passed


def test_a_texted_list_is_read_line_by_line():
    text = "Startup steps:\n1. Park/Drive switch to PARK\n2. Joystick in NEUTRAL\n3. Throttle to IDLE"
    v = validate(STARTUP, [text])
    assert v.passed
    assert v.items[1].said == "2. Joystick in NEUTRAL"


def test_empty_answer_fails_every_keyword():
    v = validate(STARTUP, [])
    assert not v.passed and len(v.failures) == 3


def test_no_keywords_never_passes():
    assert not validate([], ["anything"]).passed


@pytest.mark.parametrize("raw", [True, None, "", "  ", {"term": "idle", "synonyms": [False]}, {"synonyms": ["x"]}])
def test_a_bad_keyword_is_refused(raw):
    with pytest.raises(ValueError):
        Keyword.parse(raw)


def test_as_dict_carries_what_the_report_shows():
    d = validate(STARTUP, ["Switch to park."]).as_dict()
    assert d["passed"] is False and d["score"] == pytest.approx(0.3333)
    assert d["items"][0] == {"term": "park", "synonyms": [], "passed": True, "saidAs": "park",
                             "said": "Switch to park.", "turn": 0}
    assert d["items"][1]["passed"] is False and d["items"][1]["said"] == ""


@pytest.mark.parametrize(
    ("spoken", "written"),
    [
        ("forty to sixty P S I", "40–60 PSI"),
        ("forty through sixty pounds per square inch", "40-60 psi"),
        ("thirty seconds", "30 seconds"),
        ("two thousand two hundred R P M", "2,200 RPM"),
        ("twenty two hundred RPM", "2200 rpm"),
        ("three hundred feet per minute", "300 FPM"),
        ("one sixteenth of an inch", '1/16"'),
        ("zero point nine amps", "0.900 amps"),
        ("five volts DC", "5.0 VDC"),
        ("four inches", "4.00 inches"),
        ("the Park/Drive switch", "the park drive switch"),
        ("“IDLE” position", '"idle" positions'),
    ],
)
def test_normalisation_makes_spoken_and_written_forms_equal(spoken, written):
    assert normalize(spoken) == normalize(written)


def test_a_value_keyword_matches_however_it_is_spoken():
    assert validate(["40-60 PSI"], ["Crank until you see forty to sixty P S I."]).passed


# ---------------------------------------------------------------------------
# The answer: the LLM judge
# ---------------------------------------------------------------------------

class _Completions:
    def __init__(self, content: str):
        self.content = content
        self.request = None

    async def create(self, **request):
        self.request = request
        return type("Response", (), {
            "choices": [type("Choice", (), {
                "message": type("Message", (), {"content": self.content})(),
            })()],
        })()


class _Client:
    def __init__(self, content: str):
        self.chat = type("Chat", (), {"completions": _Completions(content)})()

    async def __aenter__(self):
        return self

    async def __aexit__(self, *_):
        return None


async def test_evaluate_sends_question_expected_concepts_and_answer(monkeypatch):
    client = _Client(json.dumps({"passed": True, "reason": "All concepts are accurate.", "issues": []}))
    monkeypatch.setenv("OPENAI_API_KEY", "test-key-not-a-secret")
    monkeypatch.setattr(answer_check, "AsyncOpenAI", lambda **_: client)

    result = await answer_check.evaluate(
        "How do I start?",
        ("Put the Park/Drive switch in PARK.", "Put the joystick in neutral.", "Set the throttle to IDLE."),
        ["Put the switch in park.", "Center the joystick and set throttle to idle."],
    )

    assert result.as_dict() == {
        "passed": True,
        "reason": "All concepts are accurate.",
        "issues": [],
        "model": answer_check.MODEL,
    }
    request = client.chat.completions.request
    assert request["model"] == answer_check.MODEL
    assert request["response_format"]["type"] == "json_schema"
    payload = json.loads(request["messages"][1]["content"])
    assert payload["question"] == "How do I start?"
    assert payload["expected_steps"][1] == "Put the joystick in neutral."
    assert payload["answer_turns"][0] == "Put the switch in park."


async def test_evaluate_rejects_an_invalid_model_response(monkeypatch):
    client = _Client('{"passed": "yes", "reason": "unclear", "issues": []}')
    monkeypatch.setenv("OPENAI_API_KEY", "test-key-not-a-secret")
    monkeypatch.setattr(answer_check, "AsyncOpenAI", lambda **_: client)

    with pytest.raises(answer_check.LLMJudgeError, match="invalid shape"):
        await answer_check.evaluate("Question?", ("Set the switch to PARK.",), ["Answer."])


async def test_evaluate_preserves_a_failed_judgment(monkeypatch):
    client = _Client(json.dumps({
        "passed": False,
        "reason": "The steps were out of order.",
        "issues": ["Neutral was given before PARK."],
    }))
    monkeypatch.setenv("OPENAI_API_KEY", "test-key-not-a-secret")
    monkeypatch.setattr(answer_check, "AsyncOpenAI", lambda **_: client)

    result = await answer_check.evaluate(
        "How do I start?",
        ("Set PARK.", "Set neutral."),
        ["Set neutral.", "Set PARK."],
    )

    assert result.passed is False
    assert result.reason == "The steps were out of order."
    assert result.issues == ("Neutral was given before PARK.",)


async def test_evaluate_requires_a_key(monkeypatch):
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)

    with pytest.raises(answer_check.LLMJudgeError, match="OPENAI_API_KEY"):
        await answer_check.evaluate("Question?", ("Set the switch to PARK.",), ["Answer."])


# ---------------------------------------------------------------------------
# The report
# ---------------------------------------------------------------------------

def test_report_separates_requested_image_from_failed_automatic_display():
    attempt = {
        "events": [],
        "checkpoints": [
            {"name": "answer_valid", "label": "Answer valid", "passed": True},
            {"name": "image_triggered", "label": "Image shown", "passed": False,
             "detail": "the agent never pushed an image during the explanation"},
            {"name": "image_requested", "label": "Requested image shown", "passed": True,
             "detail": "requested image received"},
        ],
        "images": {
            # Older saved reports can contain the requested-image push in these arrays.
            "pushes": [{"timestamp": "2026-12-17T12:20:00Z", "query": "panel", "images": 1,
                        "to": "caller", "delivered": True}],
            "received": [{"description": "Operator control panel or console", "urls": ["https://example.invalid/panel.jpg"]}],
            "request": {"description": "Operator control panel or console", "received": True,
                        "tool": {"status": "shared", "query": "panel", "picked": ["Operator control panel or console"]}},
        },
        "textToolTrace": [],
    }

    summary = call_summary({"passed": False}, attempt, overall=False)
    images = render_images(attempt)
    tool_calls = render_tool_calls(attempt)

    assert "Image shown: the agent never pushed an image during the explanation" in summary
    assert "spoken answer passed its check" in summary
    assert ("Images pushed during the explanation</h3><p class=\"reason\">"
            "the agent never pushed an image during the explanation</p>" in images)
    assert images.index("Images pushed during the explanation") < images.index("Image requested by name")
    assert "Operator control panel or console" in images
    assert "1 push(es)" not in tool_calls


def test_llm_evaluation_report_shows_ordered_rubric_and_escapes_model_text():
    evaluation = {
        "passed": False,
        "model": "gpt-4o-mini",
        "reason": "Step 2 was omitted.",
        "issues": ["<script>"],
    }

    rendered = render_evaluation(evaluation)
    steps = render_expected_steps(["Set PARK.", "Set neutral."])

    assert "gpt-4o-mini" in rendered
    assert "Step 2 was omitted." in rendered
    assert "&lt;script&gt;" in rendered
    assert "<script>" not in rendered
    assert "<li>Set PARK.</li><li>Set neutral.</li>" in steps


def test_answer_check_report_shows_the_llm_verdict_only_when_the_judge_ran():
    keywords = validate(["park", "idle"], ["Put it in park."]).as_dict()
    evaluation = {"passed": True, "model": "gpt-4o-mini", "reason": "All steps given.", "issues": []}

    keywords_only = render_answer_check(keywords, None, llm=False)
    both = render_answer_check(keywords, evaluation, llm=True)

    assert "1 of 2 keywords said" in keywords_only and "LLM" not in keywords_only
    assert "1 of 2 keywords said" in both and "All steps given." in both
    assert "No LLM evaluation was recorded" in render_answer_check(keywords, None, llm=True)


def test_call_summary_names_the_answer_check_used():
    assert "and the LLM judged them correct" in call_summary({"answerCheck": "keywords+llm"}, None, overall=True)
    assert "LLM" not in call_summary({"answerCheck": "keywords"}, None, overall=True)
