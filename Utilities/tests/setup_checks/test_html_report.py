"""The management report must distinguish failed automatic image display from a later request."""

from __future__ import annotations

import pytest

from Utilities.html_report import (
    call_summary,
    render_evaluation,
    render_expected_steps,
    render_images,
    render_tool_calls,
)

pytestmark = pytest.mark.setup_checks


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
    assert "spoken answer passed its LLM evaluation" in summary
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
