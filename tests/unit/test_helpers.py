"""Phone numbers: comparing, checking and masking them. Offline."""

from __future__ import annotations

import pytest

from livekit_qa.helpers import last10, mask, redact, wait_until
from livekit_qa.smoke_inputs import sms_number_problem

pytestmark = pytest.mark.offline

CALLER = "4805550142"
SMS = "6025550199"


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
