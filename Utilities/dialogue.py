"""
The conversation, as data: what the agent says, what the caller says, and which reply goes with which.

The caller reads each FINISHED agent turn and replies to what it asked; nothing is a fixed
script. Each stage of the call has an ordered table of Rules: the first one that fits the turn
decides the caller's reply. To handle new agent wording, add it to a phrase list; to handle a new
situation, add a Rule.

What the agent does, from its own prompt and phrase catalog (thinknetic-livekit-agents,
enterprises-product-support-assistant):

  * Opening: greets, looks the dispatch-metadata serial up by itself and says
    "…pulled up. What can I help you with today?" - or, after a call on the
    same serial within 7 days, recaps it and asks whether to carry on.
  * Procedures: ONE step per turn, waiting for the caller each time. It offers
    to text the steps instead. A hazard tied to a step is said before that step;
    procedure-wide ones as a preface. Numbers are written out as words.
  * "Let me check." is a filler while a slow KB search runs.
  * After the caller is all set: asks for a 1-10 rating, then says
    "Thank you so much for calling … Take care, and have a great one" and
    deletes the room straight away.
  * After 15 s of caller silence: "Are you still there?".
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass

from Utilities.helpers import digits, straight_quotes

# ---------------------------------------------------------------------------
# What the agent says
# ---------------------------------------------------------------------------


def _phrases(*patterns: str) -> re.Pattern[str]:
    """Any of these wordings, in one compiled pattern."""
    return re.compile("|".join(f"(?:{p})" for p in patterns), re.IGNORECASE)


READ_BACK = _phrases(r"read that back", r"is that right", r"is that correct", r"did i get that right")
NOT_FOUND = _phrases(r"couldn'?t find a product", r"can'?t find a product", r"still can'?t find")
MULTIPLE = _phrases(r"matches a few products", r"which one is yours")
WANTS_SERIAL = _phrases(r"serial number", r"read it (out )?(to|for) me")
RECAP = _phrases(r"carry on", r"pick (things )?up where", r"last time", r"continue (with|working on) that")
READY = _phrases(r"what can i help you with", r"how can i help", r"help you with today", r"pulled up",
                 r"what (do you need|would you like) help with", r"tell me what you'?d like help with")
IDLE = _phrases(r"are you still there", r"still here whenever you'?re ready")
TEXT_OFFER = _phrases(r"\btext (you|it|them|that|those)\b", r"send (you )?the (full )?(list of )?steps",
                      r"send you the", r"full list of steps", r"steps for the troubleshooting",
                      r"so you have them in front of you")
SCREEN_OFFER = _phrases(r"on (your|the) screen", r"show (you|them) on")
PHONE_ASK = _phrases(r"best number to text", r"number (should|can) i text", r"what'?s the best number")
TRANSFER = _phrases(r"connect you", r"someone in the office", r"transfer you", r"put you through")
ANYTHING_ELSE = _phrases(r"anything else", r"something else i can help", r"any other question",
                         r"help (you )?with anything else")
RESOLVED_ASK = _phrases(r"did (that|this) (fix|resolve|solve|sort|help)", r"(has|is) (that|it) (fixed|resolved|working)",
                        r"resolved the issue", r"is it working now")
NO_INFO = _phrases(r"don'?t have that information")
FEEDBACK_ASK = _phrases(r"\b(1|one) to (10|ten)\b", r"scale of", r"on a scale", r"\brate (the|this|your|our)\b",
                        r"how (was|would you rate) your experience", r"how your experience was", r"how did i do",
                        r"out of (10|ten)")
TEXT_PHONE = _phrases(r"phone number", r"your number", r"mobile", r"number .{0,30}text")
TEXT_SENT = _phrases(r"\bsent\b", r"on its way", r"texted (it|them|that|you)", r"just texted",
                     r"you should (see|get|receive)")
TEXT_FAILED = _phrases(r"didn'?t go through", r"couldn'?t (send|text)", r"landline", r"wasn'?t able to",
                       r"unable to (send|text)", r"can'?t receive texts")
CALLBACK_DONE = _phrases(r"callback (is|has been|was) (arranged|requested|set|scheduled|created|logged)",
                         r"(arranged|scheduled|requested|logged) (the|your|a) call ?back",
                         r"someone .{0,40}will (call|reach)", r"\bwill (call|reach out to) you")
CLOSING = _phrases(r"thank you so much for calling", r"take care", r"have a great (one|day)", r"goodbye")
WAITS_FOR_CALLER = _phrases(r"let me know", r"once you'?ve", r"when you'?re (done|ready)")
HOLDING = _phrases(r"let me (check|look|pull|find|get that|log|send|set)", r"one moment", r"just a moment",
                   r"give me a (moment|second)", r"hold on", r"bear with me")


def says(turn: str, *phrases: re.Pattern[str]) -> bool:
    """The turn holds any of the phrases (curly quotes count as straight ones)."""
    text = straight_quotes(turn)
    return any(p.search(text) for p in phrases)


def asks(turn: str) -> bool:
    return turn.rstrip().endswith("?")


def is_holding(turn: str) -> bool:
    """A short 'let me check' turn is the agent still looking, not the answer."""
    return len(turn) <= 60 and says(turn, HOLDING)


def is_idle_check(turn: str) -> bool:
    """Only 'Are you still there?', not a longer turn that happens to say it."""
    return len(turn) < 80 and says(turn, IDLE)


# ---------------------------------------------------------------------------
# What the caller says
# ---------------------------------------------------------------------------

REQUEST_FULL = ("Please walk me through the complete step-by-step procedure, "
                "including any cautions or warnings that go with it.")
NEXT_STEP = "Done. What's the next step?"
THANKS = "Okay, that's it, thank you - I'm all set."
STILL_HERE = "Yes, I'm still here."
GOODBYE = "No, that's all. Goodbye."
CONFIRM = "Yes, that is correct."
ASK_TEXT = ("Could you also text me those steps? Please send me the complete list of steps, "
            "including the cautions or warnings.")
ASK_IMAGE = 'Can you share a picture of the "{description}"?'
CONFIRM_IMAGE = "Yes, please share that picture."
ASK_CALLBACK = ("Actually, can you have someone call me back about this? Please create a callback request. "
                "The callback number is my own number, not the one I gave you for the text: {spoken}.")


def spoken_number(number: str) -> str:
    """6025550199 -> '6 0 2 5 5 5 0 1 9 9', so the agent hears each digit."""
    return " ".join(number)


# ---------------------------------------------------------------------------
# Which reply goes with which turn
# ---------------------------------------------------------------------------

REPLY_LIMIT = 3  # how often the caller gives the same kind of answer before just listening


@dataclass(frozen=True)
class Rule:
    """One row of a reply table. It fits a turn when every condition it sets holds."""

    say: str = ""
    tag: str = ""  # shown next to the caller's line in the report
    heard: tuple[re.Pattern[str], ...] = ()  # any of these phrases; empty = any wording
    question: bool = False  # the turn must end with "?"
    number: str = ""  # these digits must be in the turn, spoken or written
    counts: bool = False  # using it adds one to the stage's counter...
    limited: bool = False  # ...and it no longer fits once that counter reaches REPLY_LIMIT
    result: str | None = None  # set = the stage is over, with this detail for its checkpoint

    def fits(self, turn: str, used: int = 0) -> bool:
        return ((not self.question or asks(turn))
                and (not self.limited or used < REPLY_LIMIT)
                and (not self.number or self.number in digits(turn))
                and (not self.heard or says(turn, *self.heard)))


def first_fit(rules: Iterable[Rule], turn: str, used: int = 0) -> Rule | None:
    """The first rule that fits the turn, or None: a statement on the way to something, so keep listening."""
    return next((r for r in rules if r.fits(turn, used)), None)


_STILL_HERE = Rule(STILL_HERE, heard=(IDLE,))


def intake_rules(turn: str, question: str, serial: str, option: str) -> tuple[Rule, ...]:
    """Before the question: answer whatever the agent asks, then ask the question (the rules with a result)."""
    return (
        Rule(pick_option(turn, option), "pick product", (MULTIPLE,)),
        Rule(CONFIRM, "confirm", (READ_BACK,)),
        Rule("Something else, please. " + question, "question", (RECAP,), question=True,
             result="after the agent's recap of an earlier call"),
        Rule(question, "question", (READY,), result=""),
        Rule(serial, "serial", (WANTS_SERIAL,), question=True),
        _STILL_HERE,
        Rule(question, "question", question=True, result="the agent asked an open question"),
    )


_ANSWER_OFFERS = (
    Rule("Actually, please don't text it. " + REQUEST_FULL, "decline text", (PHONE_ASK,)),
    Rule("No thanks, just walk me through it here. " + REQUEST_FULL, "decline screen", (SCREEN_OFFER,), question=True),
    Rule("No thanks, please don't text it. " + REQUEST_FULL, "decline text", (TEXT_OFFER,), question=True),
    Rule("No thanks, I'd rather keep going here. What's the next step?", "decline transfer", (TRANSFER,), question=True),
    # The agent thinks it is finished: counted, and the second time the caller stops asking.
    Rule("Is that the complete procedure? Please give me any remaining steps, and any cautions or warnings "
         "that go with them.", "ask remaining", (NO_INFO, ANYTHING_ELSE), counts=True),
    Rule("No, that didn't fix it yet. What's the next step?", "next", (RESOLVED_ASK,)),
)
_WAITING_FOR_CALLER = Rule(NEXT_STEP, "next", (WAITS_FOR_CALLER,))

# While the agent answers, one step per turn. A question in its very first turn is about the problem itself.
FIRST_ANSWER_RULES = (
    *_ANSWER_OFFERS,
    Rule("It's happening right now on the machine. " + REQUEST_FULL, "clarify", question=True),
    _WAITING_FOR_CALLER,
)
ANSWER_RULES = (*_ANSWER_OFFERS, Rule(NEXT_STEP, "next", question=True), _WAITING_FOR_CALLER)


def text_rules(sms_number: str, caller_number: str) -> tuple[Rule, ...]:
    """The steps by text, to a DIFFERENT number than the caller's: refuse the caller's own number, give the
    other one, confirm the read-back. A refusal ("that number can't receive texts ... which number?") also
    asks for a number, so it comes first."""
    spoken = spoken_number(sms_number)
    return (
        Rule(heard=(TEXT_FAILED,), result="the agent answered the text request (it could not text this number)"),
        Rule(CONFIRM, "confirm number", question=True, number=sms_number),
        Rule(f"No, that's not the right number. Please text it to a different number: {spoken}", "different number",
             question=True, number=caller_number, counts=True, limited=True),
        Rule(f"Please use this number: {spoken}", "different number", (READ_BACK, PHONE_ASK, TEXT_PHONE),
             question=True, counts=True, limited=True),
        Rule(heard=(TEXT_SENT,), result="the agent answered the text request"),
        _STILL_HERE,
        Rule("Yes, please text the steps to me.", "confirm text", question=True, limited=True),
    )


def callback_rules(caller_number: str) -> tuple[Rule, ...]:
    """A call back on the caller's own number."""
    return (
        Rule(heard=(CALLBACK_DONE,), result="the agent answered the callback request"),
        _STILL_HERE,
        Rule(f"Yes, that's right, my own number, {spoken_number(caller_number)}. Any time today is fine.",
             "confirm callback", question=True, counts=True, limited=True),
    )


# After the thank-you, until the agent asks for a rating.
FEEDBACK_RULES = (
    _STILL_HERE,
    Rule("No, that's everything. Thanks.", "all set", (ANYTHING_ELSE, RESOLVED_ASK)),
    Rule(THANKS, "all set", question=True),
)


def pick_option(turn: str, want: str) -> str:
    """'Option 1, Variable Hopper … Option 2, Fixed Hopper …' -> the option with the model's word in it
    (settings.json, "models"), or the first."""
    for num, desc in re.findall(r"option (\d+)[,:]?\s*([^.]*)", turn, re.IGNORECASE):
        if want.lower() in desc.lower():
            return f"Option {num}."
    return "Option 1."
