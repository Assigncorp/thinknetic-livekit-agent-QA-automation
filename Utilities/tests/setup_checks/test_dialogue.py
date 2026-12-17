"""Which reply the caller gives to which agent turn. Offline."""

from __future__ import annotations

import pytest

from Utilities import dialogue
from Utilities.dialogue import REPLY_LIMIT, first_fit

pytestmark = pytest.mark.setup_checks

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
