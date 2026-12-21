"""
The LiveKit KB-steps smoke call - one live call to the deployed agent.

The same test for every assistant; QA_ASSISTANT picks which. It picks one of the assistant's models at
random (seed logged; KB_SEED / KB_MODEL reproduce or pin it) and calls with that model's serial. It
asks the one question of the assistant's smoke.yaml, checks the answer for its keywords (and with the
LLM judge against its expected steps when ANSWER_CHECK is keywords+llm),
then asks to see its one image and checks that exact image is shown. A failed call is retried once in
a fresh room; both attempts land in the report.

Results: report/data/kb-smoke.json -> Utilities.html_report -> report/index.html.
"""

from __future__ import annotations

import json
import os
import random
from datetime import datetime, timezone

import pytest

from Utilities import settings
from Utilities.call_flow import run_attempt
from Utilities.config import choose, sms_number_problem
from Utilities.dialogue import FEEDBACK_ASK, says

pytestmark = pytest.mark.agent_call

RESULT = settings.CALL_RESULT
RETRIES = int(os.getenv("KB_RETRIES") or 1)


async def test_kb_steps_call(caller):
    if missing := settings.missing(settings.CREDENTIALS):
        pytest.skip(f"LiveKit credentials missing: {settings.how_to_set(missing)} (QA_ENV={settings.name()})")
    if missing := settings.missing():
        pytest.fail(f"settings missing: {settings.how_to_set(missing)} (QA_ENV={settings.name()})", pytrace=False)

    sms_phone = os.getenv("SMS_TEST_PHONE", "")
    if problem := sms_number_problem(sms_phone, caller["phone"]):
        pytest.fail(problem, pytrace=False)  # before any call: text coverage must not silently disappear

    started = datetime.now(timezone.utc)
    selection = choose()
    print(f"\n[kb] env={settings.name()} assistant={settings.assistant()} agent={os.environ['AGENT_NAME']} "
          f"seed={selection.seed} (KB_SEED={selection.seed} reproduces this run) "
          f"model={selection.model} serial={selection.serial} "
          f"answer_check={settings.answer_check()} ({settings.answer_check_source()}) "
          f"keywords={', '.join(k.term for k in selection.keywords)} "
          f"image={selection.image!r}")
    rng = random.Random(selection.seed)

    attempts = []
    for number in range(1, RETRIES + 2):
        attempt = await run_attempt(number, selection, caller, rng, sms_phone)
        attempts.append(attempt)
        if attempt.passed:
            break
        if number <= RETRIES:
            print(f"[kb] attempt {number} failed - retrying once in a fresh room")
    final = attempts[-1]

    RESULT.parent.mkdir(parents=True, exist_ok=True)
    RESULT.write_text(json.dumps({
        "environment": settings.name(),
        "assistant": settings.assistant(),
        "startedAt": started.isoformat(),
        "finishedAt": datetime.now(timezone.utc).isoformat(),
        "passed": final.passed,
        "retried": len(attempts) > 1,
        "answerCheck": settings.answer_check(),
        "selection": selection.as_dict(),
        "attempts": [a.as_dict() for a in attempts],
    }, indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"[kb] result -> {RESULT.relative_to(settings.ROOT)}")

    failed = [f"{c.name}: {c.detail}" for c in final.checkpoints.values() if not c.passed and not c.optional]
    if final.error:
        failed.append(f"error: {final.error}")
    # The recorded transcript must agree with the checkpoints: the agent spoke first, and asked for the rating.
    if final.checkpoints["greeted"].passed:
        assert final.events and final.events[0]["role"] == "agent", "the first turn of the call is not the agent's"
    if final.checkpoints["feedback_asked"].passed:
        assert any(e["role"] == "agent" and says(e["text"], FEEDBACK_ASK) for e in final.events), "no rating request in the transcript"
    if final.validation and not final.validation.passed:
        failed.append(f"  spoken answer: {final.validation.reason}")
        failed += [f"  issue: {issue}" for issue in final.validation.issues]
    if final.text_validation and not final.text_validation.passed:
        failed.append(f"  texted answer: {final.text_validation.reason}")
        failed += [f"  text issue: {issue}" for issue in final.text_validation.issues]
    rooms = "; ".join(f"attempt {a.number}: room {a.room} (sid {a.room_sid or '-'})" for a in attempts)
    assert not failed, (
        f"KB-steps call failed ({len(attempts)} attempt(s); KB_SEED={selection.seed}; {rooms}):\n  "
        + "\n  ".join(failed))
