"""Small helpers shared by the whole package: phone numbers, waiting, text and time."""

from __future__ import annotations

import ast
import asyncio
import re
from collections.abc import Callable, Mapping
from functools import lru_cache
from typing import Any

_NON_DIGIT = re.compile(r"\D")
_STRAIGHT_QUOTES = str.maketrans({"’": "'", "‘": "'", "“": '"', "”": '"'})


# --- phone numbers ----------------------------------------------------------


def digits(text: str) -> str:
    """Only the digits of a text."""
    return _NON_DIGIT.sub("", text)


def last10(phone: str) -> str:
    """The ten digits that identify a US number, however it is written (+1 480-555-0142, 4805550142)."""
    return digits(phone)[-10:]


def mask(phone: str) -> str:
    """For reports that are published: the last four digits only."""
    number = last10(phone)
    return f"number ending {number[-4:]}" if number else "no number"


@lru_cache(maxsize=16)
def _written_number(number: str) -> re.Pattern[str]:
    """The ten digits however they are written: spaced, dashed, dotted, bracketed, with or without +1."""
    return re.compile(r"(?:\+?1[\s.\-]*)?" + r"[\s.\-—–()]*".join(number))


def redact(text: str, *phones: str) -> str:
    """Replace a number written in any common way (4 8 0 5 5 5..., 480-555-..., +1 (480) ...)
    with its masked form. Used on everything that goes into the published report."""
    for phone in phones:
        number = last10(phone)
        if len(number) == 10:
            text = _written_number(number).sub(f"[{mask(phone)}]", text)
    return text


# --- waiting ----------------------------------------------------------------


async def wait_until(condition: Callable[[], Any], timeout_s: float, every_s: float = 0.2) -> bool:
    """Poll `condition` until it holds or `timeout_s` runs out; its last value."""
    loop = asyncio.get_running_loop()
    deadline = loop.time() + timeout_s
    while loop.time() < deadline:
        if condition():
            return True
        await asyncio.sleep(every_s)
    return bool(condition())


# --- text and time ----------------------------------------------------------


def straight_quotes(text: str) -> str:
    return text.translate(_STRAIGHT_QUOTES)


def python_literal(text: str, default: Any) -> Any:
    """A value the agent logged as a Python literal ('...', {...}, [...]), or `default` if it is not one."""
    try:
        return ast.literal_eval(text)
    except (ValueError, SyntaxError):
        return default


def counts_text(counts: Mapping[str, int], none: str) -> str:
    """{"failed": 2, "searches": 4} -> 'failed x2, searches x4'; `none` when nothing was counted."""
    return ", ".join(f"{name} x{n}" for name, n in sorted(counts.items())) or none


def mmss(seconds: float) -> str:
    return f"{int(seconds) // 60}:{int(seconds) % 60:02d}"
