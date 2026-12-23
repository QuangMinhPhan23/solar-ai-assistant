"""The agent loop against a fake OpenAI client: no network, no database."""

from __future__ import annotations

import json
from datetime import datetime
from types import SimpleNamespace

from pydantic import BaseModel

from app.agent import build_system_prompt, latest_complete_month, run_agent
from app.config import Settings
from app.tools.common import DataRange, DateRangeInput, ToolSpec

DATA_RANGE = DataRange(datetime(2024, 1, 1), datetime(2025, 8, 23, 0, 55), 164_484)
SETTINGS = Settings(openai_api_key="test", _env_file=None)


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


def tool_call(call_id: str, name: str, arguments: dict | str) -> SimpleNamespace:
    args = arguments if isinstance(arguments, str) else json.dumps(arguments)
    return SimpleNamespace(
        id=call_id, type="function", function=SimpleNamespace(name=name, arguments=args)
    )


def response(content: str | None = None, calls: list | None = None, finish="stop"):
    # Extra attributes mimic the SDK object: none of them may be sent back.
    message = SimpleNamespace(
        role="assistant",
        content=content,
        tool_calls=calls,
        refusal=None,
        audio=None,
        annotations=[],
        function_call=None,
    )
    return SimpleNamespace(choices=[SimpleNamespace(message=message, finish_reason=finish)])


class FakeClient:
    def __init__(self, responses):
        self.responses = list(responses)
        self.requests: list[dict] = []
        self.chat = SimpleNamespace(completions=SimpleNamespace(create=self._create))

    def _create(self, **kwargs):
        self.requests.append(json.loads(json.dumps(kwargs, default=str)))
        if len(self.responses) == 1:
            return self.responses[0]
        return self.responses.pop(0)


def run(client, history=None):
    history = history or [{"role": "user", "content": "PR in January 2024?"}]
    return run_agent(history, client=client, tools=TOOLS, data_range=DATA_RANGE, settings=SETTINGS)


def test_plain_answer_without_tools():
    client = FakeClient([response("Hello.")])
    result = run(client)
    assert result.answer == "Hello."
    assert result.rounds == 1
    assert result.messages[-1] == {"role": "assistant", "content": "Hello."}


def test_assistant_message_has_only_allowed_keys():
    client = FakeClient(
        [
            response(
                calls=[
                    tool_call("c1", "echo", {"start_date": "2024-01-01", "end_date": "2024-01-31"})
                ]
            ),
            response("Done."),
        ]
    )
    result = run(client)
    for message in result.messages:
        if message["role"] == "assistant":
            assert set(message) <= {"role", "content", "tool_calls"}
            for call in message.get("tool_calls", []):
                assert set(call) == {"id", "type", "function"}
                assert set(call["function"]) == {"name", "arguments"}
    # What the second request sent back is the same explicit dict.
    sent_assistant = client.requests[1]["messages"][2]
    assert set(sent_assistant) == {"role", "content", "tool_calls"}


def test_every_tool_call_is_answered_even_on_failure():
    client = FakeClient(
        [
            response(
                calls=[
                    tool_call("a", "echo", {"start_date": "2024-01-01", "end_date": "2024-01-31"}),
                    tool_call("b", "boom", {"start_date": "2024-01-01", "end_date": "2024-01-31"}),
                    tool_call("c", "missing_tool", {}),
                    tool_call("d", "echo", "{not json"),
                ]
            ),
            response("Done."),
        ]
    )
    result = run(client)
    tool_messages = {
        m["tool_call_id"]: json.loads(m["content"]) for m in result.messages if m["role"] == "tool"
    }
    assert set(tool_messages) == {"a", "b", "c", "d"}
    assert tool_messages["a"] == {"start_date": "2024-01-01", "end_date": "2024-01-31"}
    assert tool_messages["b"]["error"] == "tool_failed"
    assert "database fell over" in tool_messages["b"]["message"]
    assert tool_messages["c"]["error"] == "unknown_tool"
    assert tool_messages["d"]["error"] == "bad_arguments"


def test_validation_errors_go_back_to_the_model():
    client = FakeClient(
        [
            response(
                calls=[
                    tool_call("x", "echo", {"start_date": "2024-02-01", "end_date": "2024-01-01"})
                ]
            ),
            response("Fixed."),
        ]
    )
    result = run(client)
    output = json.loads(result.messages[2]["content"])
    assert output["error"] == "invalid_arguments"
    assert "before start_date" in json.dumps(output["details"])
    assert result.answer == "Fixed."


def test_round_limit_then_forced_answer():
    looping = response(
        calls=[tool_call("r", "echo", {"start_date": "2024-01-01", "end_date": "2024-01-01"})]
    )
    client = FakeClient([looping] * 6 + [response("Forced answer.")])
    result = run(client)
    assert len(client.requests) == 7
    assert [r["tool_choice"] for r in client.requests] == ["auto"] * 6 + ["none"]
    assert result.answer == "Forced answer."
    # Round 6 asked for a tool: it was answered before the forced call.
    last_request_messages = client.requests[-1]["messages"]
    assert last_request_messages[-1]["role"] == "tool"


def test_request_uses_reasoning_model_parameters():
    client = FakeClient([response("Hi.")])
    run(client)
    request = client.requests[0]
    assert request["model"] == "gpt-5-mini"
    assert request["max_completion_tokens"] == SETTINGS.max_completion_tokens
    for forbidden in ("max_tokens", "temperature", "top_p"):
        assert forbidden not in request
    assert {t["function"]["name"] for t in request["tools"]} == {"echo", "boom"}


def test_history_is_never_truncated():
    history = []
    for i in range(12):
        history.append({"role": "user", "content": f"question {i}"})
        history.append({"role": "assistant", "content": f"answer {i}"})
    history.append({"role": "user", "content": "What was my first question?"})
    client = FakeClient([response("question 0")])
    result = run(client, history)
    sent = client.requests[0]["messages"]
    assert sent[0]["role"] == "system"
    assert sent[1:] == history
    assert result.messages[: len(history)] == history


def test_empty_answer_is_explained():
    client = FakeClient([response(None, finish="length")])
    assert "length" in run(client).answer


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
