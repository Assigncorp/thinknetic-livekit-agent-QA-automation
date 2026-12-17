"""
The live call's fixed inputs and how one run picks from them.

The assistant's smoke.yaml holds the one question every call asks, its ordered expected answer steps,
the keywords used only while collecting the answer, and the one image every call asks to see. Its
settings.json holds the models and one serial per model (SERIAL_<model>, loaded by settings.load).
Each run picks one of its random_models, and so that model's serial; the question and the image
never change. The seed is logged so a run can be repeated:

    KB_SEED=1234      reproduce a run's model
    KB_MODEL=VHRS28   pin the model, any of the assistant's (its serial is used)
"""

from __future__ import annotations

import os
import random
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml

from Utilities import settings
from Utilities.helpers import digits, last10
from Utilities.keyword_validator import Keyword


class ConfigError(ValueError):
    pass


@dataclass(frozen=True)
class Config:
    serials: dict[str, str]  # model -> serial
    question: str
    expected_steps: tuple[str, ...]
    keywords: tuple[Keyword, ...]
    image: str  # the description of the one knowledge-base image every call asks to see


def _read_serials(problems: list[str]) -> dict[str, str]:
    models = settings.models()
    serials = {m: serial for m in models if (serial := os.getenv(f"SERIAL_{m}", "").strip().upper())}
    if missing := [f"SERIAL_{m}" for m in models if m not in serials]:
        problems.append(f"no serial for {', '.join(missing)}; each model needs one")
    first_with: dict[str, str] = {}  # serial -> the first model that has it
    for model, serial in serials.items():
        if (first := first_with.setdefault(serial, model)) != model:
            problems.append(f"{serial} is given for both {first} and {model}")
    return serials


def _read_keywords(listed: Any, problems: list[str]) -> tuple[Keyword, ...]:
    if not isinstance(listed, list) or not listed:
        problems.append("'keywords' must list at least one keyword")
        return ()
    keywords: dict[str, Keyword] = {}  # normalised term -> keyword, in the file's order
    for item in listed:
        try:
            keyword = Keyword.parse(item)
        except (ValueError, AttributeError, TypeError) as exc:
            problems.append(f"keyword {exc}")
            continue
        if keywords.setdefault(keyword.forms()[0], keyword) is not keyword:
            problems.append(f"keyword {keyword.term!r} is listed twice")
    return tuple(keywords.values())


def _read_expected_steps(listed: Any, problems: list[str]) -> tuple[str, ...]:
    if not isinstance(listed, list) or not listed:
        problems.append("'expected_steps' must list the ordered answer steps")
        return ()
    steps = []
    for index, value in enumerate(listed, start=1):
        if not isinstance(value, str) or not value.strip():
            problems.append(f"expected step {index} must be non-empty text")
        else:
            steps.append(" ".join(value.split()))
    return tuple(steps)


def _read_text(value: Any, problem: str, problems: list[str]) -> str:
    if isinstance(value, str) and value.strip():
        return value.strip()
    problems.append(problem)
    return ""


def load(path: Path | None = None) -> Config:
    """The assistant's smoke.yaml and serials, checked. Raises ConfigError naming every problem at once,
    so a typo stops the run before a call is placed."""
    path = path or settings.smoke_inputs()
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    data = data if isinstance(data, dict) else {}
    problems: list[str] = []
    config = Config(
        serials=_read_serials(problems),
        question=_read_text(data.get("question"), "'question' is empty", problems),
        expected_steps=_read_expected_steps(data.get("expected_steps"), problems),
        keywords=_read_keywords(data.get("keywords"), problems),
        image=" ".join(_read_text(data.get("image"), "'image' must give the description of one knowledge-base image",
                                  problems).split()),
    )
    if problems:
        raise ConfigError(f"the call's inputs of {settings.assistant()} ({path.name}, settings.json) are not valid:\n  " + "\n  ".join(problems))
    return config


@dataclass
class Selection:
    seed: int
    model: str
    serial: str
    question: str
    expected_steps: tuple[str, ...]
    keywords: tuple[Keyword, ...]
    pinned: str  # "KB_MODEL" or ""
    image: str  # the description of the knowledge-base image the caller asks to see
    option: str = ""  # the word that names the model when the agent lists several products
    random_from: tuple[str, ...] = ()  # the models the pick was made from

    def as_dict(self) -> dict[str, Any]:
        return {
            "seed": self.seed,
            "pinned": self.pinned,
            "randomFrom": list(self.random_from),
            "model": self.model,
            "serial": self.serial,
            "question": self.question,
            "expectedSteps": list(self.expected_steps),
            "keywords": [{"term": k.term, "synonyms": list(k.synonyms)} for k in self.keywords],
            "image": self.image,
        }


def choose(seed: int | None = None, config: Config | None = None) -> Selection:
    """Check the inputs, then pick the model (and so the serial)."""
    config = config or load()  # raises before any call if an input is malformed
    if seed is None:
        seed = int(os.getenv("KB_SEED") or random.SystemRandom().randrange(1, 10**9))
    pin = os.getenv("KB_MODEL", "").strip().upper()
    picks = tuple(settings.random_models())
    if pin:
        if pin not in config.serials:
            raise LookupError(f"KB_MODEL={pin!r} is not one of {', '.join(config.serials)}")
        model = pin
    else:
        model = random.Random(seed).choice(picks)
    return Selection(seed=seed, model=model, serial=config.serials[model], question=config.question,
                     expected_steps=config.expected_steps, keywords=config.keywords,
                     pinned="KB_MODEL" if pin else "", image=config.image,
                     option=settings.models()[model], random_from=picks)


def sms_number_problem(sms_phone: str, caller_phone: str) -> str | None:
    """Why SMS_TEST_PHONE cannot be used, or None. Checked before the call is made."""
    if not sms_phone.strip():
        return (f"SMS_TEST_PHONE is not set: {settings.how_to_set(['SMS_TEST_PHONE'])}, to the number that should "
                "receive the test text. It must differ from TEST_CALLER_PHONE.")
    if len(digits(sms_phone)) not in (10, 11):
        return "SMS_TEST_PHONE must be a 10-digit number (an optional leading 1 is fine)."
    if last10(sms_phone) == last10(caller_phone):
        return "SMS_TEST_PHONE is the same as the caller's number (TEST_CALLER_PHONE); the text must go to a different one."
    return None
