"""Eval grading helpers and the judge prompt: no network, no data."""

from __future__ import annotations

from types import SimpleNamespace

from evals.judge import Verdict, judge, judge_prompt
from evals.spec_eval import (
    GLOBAL_CHECKS,
    AnyOf,
    CaseResult,
    Num,
    Text,
    Tool,
    numbers_in,
    percentile,
)


def test_numbers_in_reads_thousands_separators_and_signs():
    found = numbers_in("**89,490 kWh** (89.5 MWh), PR 54.2%, low -0.198 kW")
    assert found == [89490.0, 89.5, 54.2, -0.198]


def test_num_accepts_tolerance_and_scales():
    assert Num("e", 89489.56, rel=0.005, scales=(1, 1000)).check("about 89.5 MWh", [])[0]
    assert not Num("e", 89489.56, rel=0.005).check("about 95,000 kWh", [])[0]
    assert Num("pr", 54.18, abs=0.1).check("PR was 54.2%", [])[0]


def test_text_ignores_case_and_bold():
    assert Text("t", ["isn't available"]).check("Clipping **ISN'T available** yet.", [])[0]
    assert not Text("t", ["not available"]).check("Here is a number: 12 kWh.", [])[0]


def test_dash_check_flags_en_and_em_dashes():
    (dash_check,) = GLOBAL_CHECKS
    assert dash_check.check("Jan to Mar, -0.2 kW", [])[0]
    assert not dash_check.check("Jan\u2013Mar", [])[0]
    assert not dash_check.check("PR \u2014 low", [])[0]


def test_tool_and_any_of():
    calls = [
        {"name": "energy", "arguments": {"start_date": "2024-01-01", "end_date": "2024-01-31"}}
    ]
    assert Tool("energy", "2024-01-01", "2024-01-31").check("", calls)[0]
    assert not Tool("energy", "2024-02-01", "2024-02-29").check("", calls)[0]
    any_of = AnyOf("x", [[Num("a", 1, abs=0.1), Num("b", 2, abs=0.1)], [Num("c", 3, abs=0.1)]])
    assert any_of.check("3 only", [])[0]
    assert not any_of.check("1 only", [])[0]


def test_percentile():
    assert percentile([5.0, 1.0, 3.0], 0.5) == 3.0
    assert percentile([1.0, 2.0, 3.0, 4.0, 100.0], 0.95) == 100.0
    assert percentile([], 0.5) == 0.0


def test_judged_ok_needs_all_four_grades():
    base = dict(
        id="X",
        category="c",
        question="q",
        passed=True,
        checks=[],
        answer="a",
        tool_calls=[],
        usage={},
        seconds=1.0,
    )
    verdict = Verdict(
        grounded=True,
        unsupported_claims=[],
        answers_question=True,
        states_period=True,
        clear=True,
        notes="",
    ).model_dump()
    assert CaseResult(**base).judged_ok is None
    assert CaseResult(**base, judge=verdict).judged_ok is True
    assert CaseResult(**base, judge={**verdict, "grounded": False}).judged_ok is False


def test_judge_prompt_holds_outputs_and_earlier_questions():
    calls = [{"name": "energy", "arguments": {"start_date": "2024-01-01"}, "output": '{"k": 1}'}]
    prompt = judge_prompt("And February?", "It was 5 kWh.", calls, [("PR in January?", "54%")])
    assert '<turn n="1">\n<question>PR in January?</question>\n<answer>54%</answer>' in prompt
    assert '<output>\n{"k": 1}\n</output>' in prompt
    assert prompt.endswith("<answer>\nIt was 5 kWh.\n</answer>")
    assert "<tool_calls>none</tool_calls>" in judge_prompt("q", "a", [], [])


def test_judge_with_fake_client():
    verdict = Verdict(
        grounded=False,
        unsupported_claims=["July was dry"],
        answers_question=True,
        states_period=True,
        clear=True,
        notes="no rainfall output",
    )
    sent = {}

    def parse(**kwargs):
        sent.update(kwargs)
        usage = SimpleNamespace(input_tokens=100, output_tokens=20)
        return SimpleNamespace(stop_reason="end_turn", parsed_output=verdict, usage=usage)

    client = SimpleNamespace(messages=SimpleNamespace(parse=parse))
    result, usage, error = judge("q", "July was dry.", [], client=client, context="<ctx/>")
    assert result == verdict and error is None
    assert usage["input_tokens"] == 100 and usage["cache_read_input_tokens"] == 0
    assert sent["output_format"] is Verdict
    assert "temperature" not in sent
    assert sent["system"][1] == {
        "type": "text",
        "text": "<ctx/>",
        "cache_control": {"type": "ephemeral"},
    }
