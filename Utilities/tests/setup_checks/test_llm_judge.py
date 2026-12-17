"""The semantic answer judge's request and response contract. Offline."""

from __future__ import annotations

import json

import pytest

from Utilities import llm_judge

pytestmark = pytest.mark.setup_checks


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
    monkeypatch.setattr(llm_judge, "AsyncOpenAI", lambda **_: client)

    result = await llm_judge.evaluate(
        "How do I start?",
        ("Put the Park/Drive switch in PARK.", "Put the joystick in neutral.", "Set the throttle to IDLE."),
        ["Put the switch in park.", "Center the joystick and set throttle to idle."],
    )

    assert result.as_dict() == {
        "passed": True,
        "reason": "All concepts are accurate.",
        "issues": [],
        "model": llm_judge.MODEL,
    }
    request = client.chat.completions.request
    assert request["model"] == llm_judge.MODEL
    assert request["response_format"]["type"] == "json_schema"
    payload = json.loads(request["messages"][1]["content"])
    assert payload["question"] == "How do I start?"
    assert payload["expected_steps"][1] == "Put the joystick in neutral."
    assert payload["answer_turns"][0] == "Put the switch in park."


async def test_evaluate_rejects_an_invalid_model_response(monkeypatch):
    client = _Client('{"passed": "yes", "reason": "unclear", "issues": []}')
    monkeypatch.setenv("OPENAI_API_KEY", "test-key-not-a-secret")
    monkeypatch.setattr(llm_judge, "AsyncOpenAI", lambda **_: client)

    with pytest.raises(llm_judge.LLMJudgeError, match="invalid shape"):
        await llm_judge.evaluate("Question?", ("Set the switch to PARK.",), ["Answer."])


async def test_evaluate_preserves_a_failed_judgment(monkeypatch):
    client = _Client(json.dumps({
        "passed": False,
        "reason": "The steps were out of order.",
        "issues": ["Neutral was given before PARK."],
    }))
    monkeypatch.setenv("OPENAI_API_KEY", "test-key-not-a-secret")
    monkeypatch.setattr(llm_judge, "AsyncOpenAI", lambda **_: client)

    result = await llm_judge.evaluate(
        "How do I start?",
        ("Set PARK.", "Set neutral."),
        ["Set neutral.", "Set PARK."],
    )

    assert result.passed is False
    assert result.reason == "The steps were out of order."
    assert result.issues == ("Neutral was given before PARK.",)


async def test_evaluate_requires_a_key(monkeypatch):
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)

    with pytest.raises(llm_judge.LLMJudgeError, match="OPENAI_API_KEY"):
        await llm_judge.evaluate("Question?", ("Set the switch to PARK.",), ["Answer."])
