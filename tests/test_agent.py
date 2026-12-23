"""The agent loop against a fake Claude client: no network, no database."""

from __future__ import annotations

import json
from datetime import datetime
from types import SimpleNamespace

from pydantic import BaseModel

from app.agent import (
    FALLBACK_BETA,
    REFUSAL_ANSWER,
    build_system_prompt,
    latest_complete_month,
    run_agent,
)
from app.config import Settings
from app.tools.common import DataRange, DateRangeInput, ToolSpec

DATA_RANGE = DataRange(datetime(2024, 1, 1), datetime(2025, 8, 23, 0, 55), 164_484)
SETTINGS = Settings(_env_file=None)


class EchoOutput(BaseModel):
    start_date: str
    end_date: str


def echo_run(params: DateRangeInput) -> EchoOutput:
    return EchoOutput(start_date=str(params.start_date), end_date=str(params.end_date))


def boom_run(params: DateRangeInput) -> EchoOutput:
    raise RuntimeError("database fell over")


TOOLS = {
    "echo": ToolSpec("echo", "Echo the range.", DateRangeInput, echo_run),
    "boom": ToolSpec("boom", "Always fails.", DateRangeInput, boom_run),
}
JAN = {"start_date": "2024-01-01", "end_date": "2024-01-31"}


def thinking(signature: str = "sig") -> SimpleNamespace:
    return SimpleNamespace(type="thinking", thinking="", signature=signature)


def text(value: str) -> SimpleNamespace:
    return SimpleNamespace(type="text", text=value)


def tool_use(call_id: str, name: str, arguments: dict) -> SimpleNamespace:
    return SimpleNamespace(type="tool_use", id=call_id, name=name, input=arguments)


def response(*blocks, stop_reason: str | None = None) -> SimpleNamespace:
    if stop_reason is None:
        has_tool = any(b.type == "tool_use" for b in blocks)
        stop_reason = "tool_use" if has_tool else "end_turn"
    usage = SimpleNamespace(input_tokens=10, output_tokens=5, cache_read_input_tokens=0)
    return SimpleNamespace(
        content=list(blocks), stop_reason=stop_reason, model="claude-opus-5-5", usage=usage
    )


def _plain(value):
    if isinstance(value, SimpleNamespace):
        return {k: _plain(v) for k, v in vars(value).items()}
    if isinstance(value, list | tuple):
        return [_plain(v) for v in value]
    if isinstance(value, dict):
        return {k: _plain(v) for k, v in value.items()}
    return value


class FakeClient:
    def __init__(self, responses):
        self.responses = list(responses)
        self.requests: list[dict] = []
        self.beta = SimpleNamespace(messages=SimpleNamespace(create=self._create))

    def _create(self, **kwargs):
        # Snapshot now: the loop keeps appending to the same messages list.
        self.requests.append(json.loads(json.dumps(_plain(kwargs), default=str)))
        if len(self.responses) == 1:
            return self.responses[0]
        return self.responses.pop(0)


def run(client, history=None, settings=SETTINGS):
    history = history or [{"role": "user", "content": "PR in January 2024?"}]
    return run_agent(history, client=client, tools=TOOLS, data_range=DATA_RANGE, settings=settings)


def test_plain_answer_without_tools():
    client = FakeClient([response(thinking(), text("Hello."))])
    result = run(client)
    assert result.answer == "Hello."
    assert result.rounds == 1
    assert result.messages[-1]["role"] == "assistant"


def test_response_content_goes_back_unchanged_with_thinking_blocks():
    first = response(thinking("s1"), text("Let me check."), tool_use("c1", "echo", JAN))
    client = FakeClient([first, response(text("Done."))])
    run(client)
    sent_assistant = client.requests[1]["messages"][1]
    assert sent_assistant["role"] == "assistant"
    assert [b["type"] for b in sent_assistant["content"]] == ["thinking", "text", "tool_use"]
    assert sent_assistant["content"][0]["signature"] == "s1"


def test_all_tool_results_go_back_in_one_user_message_even_on_failure():
    client = FakeClient(
        [
            response(
                tool_use("a", "echo", JAN),
                tool_use("b", "boom", JAN),
                tool_use("c", "missing_tool", {}),
            ),
            response(text("Done.")),
        ]
    )
    result = run(client)
    results_message = result.messages[2]
    assert results_message["role"] == "user"
    results = {r["tool_use_id"]: r for r in results_message["content"]}
    assert set(results) == {"a", "b", "c"}
    assert all(r["type"] == "tool_result" for r in results.values())
    assert json.loads(results["a"]["content"]) == JAN
    assert "is_error" not in results["a"]
    assert results["b"]["is_error"] is True
    assert "database fell over" in json.loads(results["b"]["content"])["message"]
    assert json.loads(results["c"]["content"])["error"] == "unknown_tool"
    assert [r.name for r in result.tool_calls] == ["echo", "boom", "missing_tool"]
    assert json.loads(result.tool_calls[0].arguments) == JAN


def test_validation_errors_go_back_to_the_model():
    bad = {"start_date": "2024-02-01", "end_date": "2024-01-01"}
    client = FakeClient([response(tool_use("x", "echo", bad)), response(text("Fixed."))])
    result = run(client)
    tool_result = result.messages[2]["content"][0]
    output = json.loads(tool_result["content"])
    assert output["error"] == "invalid_arguments"
    assert tool_result["is_error"] is True
    assert "before start_date" in json.dumps(output["details"])
    assert result.answer == "Fixed."


def test_round_limit_then_final_call_without_tools():
    looping = response(tool_use("r", "echo", JAN))
    client = FakeClient([looping] * 6 + [response(text("Final answer."))])
    result = run(client)
    assert len(client.requests) == 7
    assert [r["tool_choice"] for r in client.requests] == [{"type": "auto"}] * 6 + [
        {"type": "none"}
    ]
    assert result.answer == "Final answer."
    # Round 6 asked for a tool: it was answered before the final call.
    last_sent = client.requests[-1]["messages"][-1]
    assert last_sent["role"] == "user"
    assert last_sent["content"][0]["type"] == "tool_result"


def test_request_parameters():
    client = FakeClient([response(text("Hi."))])
    run(client)
    request = client.requests[0]
    assert request["model"] == "claude-opus-5-5"
    assert request["max_tokens"] == SETTINGS.max_tokens
    assert request["output_config"] == {"effort": "medium"}
    assert request["cache_control"] == {"type": "ephemeral"}
    assert request["betas"] == [FALLBACK_BETA]
    assert request["fallbacks"] == "default"
    assert isinstance(request["system"], str) and "Desert Gardens" in request["system"]
    # Rejected by Claude Opus 5.5, so never sent.
    for forbidden in ("temperature", "top_p", "top_k", "thinking"):
        assert forbidden not in request
    assert all(m["role"] != "system" for m in request["messages"])
    names = {t["name"] for t in request["tools"]}
    assert names == {"echo", "boom"}
    assert all(t["input_schema"]["type"] == "object" for t in request["tools"])


def test_usage_is_summed_over_calls():
    client = FakeClient([response(tool_use("u", "echo", JAN)), response(text("Done."))])
    result = run(client)
    assert result.usage == {"input_tokens": 20, "output_tokens": 10, "cache_read_input_tokens": 0}


def test_fallbacks_can_be_turned_off():
    client = FakeClient([response(text("Hi."))])
    run(client, settings=Settings(_env_file=None, refusal_fallbacks=False))
    assert "fallbacks" not in client.requests[0]
    assert "betas" not in client.requests[0]


def test_refusal_is_reported_and_not_appended():
    client = FakeClient([response(stop_reason="refusal")])
    history = [{"role": "user", "content": "Something off topic."}]
    result = run(client, history)
    assert result.answer == REFUSAL_ANSWER
    assert result.messages == history


def test_history_is_never_truncated():
    history = []
    for i in range(12):
        history.append({"role": "user", "content": f"question {i}"})
        history.append({"role": "assistant", "content": f"answer {i}"})
    history.append({"role": "user", "content": "What was my first question?"})
    client = FakeClient([response(text("question 0"))])
    result = run(client, history)
    assert client.requests[0]["messages"] == history
    assert result.messages[: len(history)] == history


def test_empty_answer_is_explained():
    client = FakeClient([response(thinking(), stop_reason="max_tokens")])
    assert "max_tokens" in run(client).answer


def test_latest_complete_month():
    assert latest_complete_month(datetime(2025, 8, 23, 0, 55)) == (
        datetime(2025, 7, 1).date(),
        datetime(2025, 7, 31).date(),
    )
    assert latest_complete_month(datetime(2025, 7, 31, 23, 55))[0] == datetime(2025, 7, 1).date()
    assert latest_complete_month(datetime(2024, 12, 31, 23, 50))[0] == datetime(2024, 11, 1).date()
    assert latest_complete_month(datetime(2024, 3, 1, 0, 0))[1] == datetime(2024, 2, 29).date()


def test_system_prompt_states_reference_date_and_default_month():
    prompt = build_system_prompt(DATA_RANGE, SETTINGS)
    assert "2025-08-23" in prompt
    assert "2025-07-01 to 2025-07-31" in prompt
    assert "1,058.4 kWp" in prompt
    assert "night_generation_by_hour" in prompt
    assert "rankings" in prompt and "left_out" in prompt
    assert "\u2013" not in prompt and "\u2014" not in prompt
