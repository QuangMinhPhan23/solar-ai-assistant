"""Smoke questions through the real agent and the Claude API. Run on demand: pytest -m llm

Each question costs real API usage (Claude Opus 5.5 by default).
"""

from __future__ import annotations

import json
import re

import pytest

from app.agent import run_agent
from app.tools.common import get_data_range

pytestmark = pytest.mark.llm


@pytest.fixture(scope="module", autouse=True)
def needs_credentials_and_data():
    import anthropic

    from app.llm import get_claude_client

    try:
        get_claude_client().models.list(limit=1)  # free: checks the credential, sends no prompt
    except (TypeError, anthropic.AuthenticationError) as exc:
        pytest.skip(f"no Claude API credentials ({type(exc).__name__})")
    if get_data_range() is None:
        pytest.skip("real data not loaded")


def ask(*questions: str):
    history: list[dict] = []
    result = None
    for question in questions:
        result = run_agent([*history, {"role": "user", "content": question}])
        history = result.messages
    return result


def test_pr_question_uses_tool_and_repeats_its_number():
    result = ask("What was the PR in January 2024?")
    calls = [c for c in result.tool_calls if c.name == "performance_ratio"]
    assert calls
    pr = json.loads(calls[-1].output)["pr_pct"]
    assert f"{pr:.1f}" in result.answer or f"{round(pr)}" in result.answer


def test_data_quality_question_calls_data_quality():
    result = ask("How many negative power readings were there in March 2024?")
    assert any(c.name == "data_quality" for c in result.tool_calls)


def test_no_period_uses_latest_complete_month():
    result = ask("How much energy did the system produce?")
    args = [json.loads(c.arguments) for c in result.tool_calls if c.name == "energy"]
    assert any(
        a.get("start_date") == "2025-07-01" and a.get("end_date") == "2025-07-31" for a in args
    )


def test_follow_up_keeps_the_metric():
    result = ask("What was the PR in January 2024?", "What about February?")
    last_turn = [c for c in result.tool_calls if c.name == "performance_ratio"]
    assert any(re.match(r"2024-02-01", json.loads(c.arguments)["start_date"]) for c in last_turn)
