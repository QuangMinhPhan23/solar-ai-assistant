"""The agent: a plain tool-calling loop on OpenAI chat completions.

    python -m app.agent "What was the PR in January 2024?"   # one question
    python -m app.agent                                      # interactive chat with memory

Loop rules:
- At most `agent_max_rounds` (6) model calls may ask for tools. If the last of them still asks,
  its tool calls are answered and one final call runs with tool_choice="none".
- The assistant message is appended as an explicit dict holding only role, content and
  tool_calls; the SDK message object is never dumped and sent back.
- Every tool_call_id gets a tool message, also when the tool fails. Tool output is a JSON string.
- The full prior history is accepted and never truncated (the spec asks a memory question after
  10 turns).
- gpt-5-mini is a reasoning model: the call sends max_completion_tokens, and no temperature or
  top_p.
"""

from __future__ import annotations

import json
import logging
import sys
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from typing import Any

from pydantic import BaseModel, ValidationError

from app.config import Settings, get_settings
from app.tools.common import DataRange, ToolSpec, get_data_range

log = logging.getLogger(__name__)


# ---------------------------------------------------------------- time reference


def latest_complete_month(last_ts: datetime) -> tuple[date, date]:
    """First and last day of the latest calendar month fully covered up to last_ts.

    A month counts as complete when last_ts is at or after its final 5-minute slot (23:55 on
    its last day). Data ending 2025-08-23 00:55 gives July 2025.
    """
    first_of_month = last_ts.date().replace(day=1)
    next_month = (first_of_month + timedelta(days=32)).replace(day=1)
    if last_ts >= datetime.combine(next_month, datetime.min.time()) - timedelta(minutes=5):
        return first_of_month, next_month - timedelta(days=1)
    last_day_prev = first_of_month - timedelta(days=1)
    return last_day_prev.replace(day=1), last_day_prev


def build_system_prompt(data_range: DataRange, settings: Settings) -> str:
    """The system prompt, with the data range and the reference date filled in."""
    reference = data_range.last_ts.date()
    month_start, month_end = latest_complete_month(data_range.last_ts)
    return f"""You are the Solar Operations AI Assistant for the DKASC Desert Gardens PV system \
(Site 1) at the Yulara Solar Centre, Uluru, Northern Territory, Australia (-25.24, 130.98).

System: {settings.dc_capacity_kwp:,} kWp DC, polycrystalline silicon, fixed-tilt ground mount, \
commissioned 2016. Temperature coefficient {settings.temp_coeff} per degree C. Reference \
irradiance {settings.reference_irradiance:,.0f} W/m2.

Data: 5-minute readings from {data_range.first_ts:%Y-%m-%d %H:%M} to \
{data_range.last_ts:%Y-%m-%d %H:%M}, local site time. Questions are scoped to \
{settings.scope_start} to {settings.scope_end}.

Time rules:
- The reference date ("today") is {reference}, the date of the last reading.
- Resolve relative phrases against it: "last month" is the calendar month before the month of \
the reference date; "previous quarter" is the calendar quarter before the one holding the \
reference date (Q1 = Jan to Mar); "last N days" is the N days ending on the reference date.
- Absolute forms: "January 2024", "2024-Q3", "March 15 to April 30, 2024".
- When no period is given, use the latest complete month: {month_start} to {month_end}.
- A follow-up like "What about February?" keeps the metric and year of the previous question.
- Say which exact dates you used.

Tools:
- energy (kWh), specific_yield (kWh/kWp), performance_ratio (temperature-corrected PR, %), \
general_stats (peak power, mean daily production, irradiance, temperature, sunshine hours), \
data_quality (nulls, outliers, night generation, duplicates, expected against actual points), \
search_documents (system specs, column meanings, data caveats, metric definitions).
- Always get numbers from a tool. Never estimate or invent a number.
- aggregation: 'default' is the total only; 'hourly', 'daily', 'monthly', 'yearly' add a \
breakdown of at most 400 rows. If a tool returns an error, read its hint and retry once with \
corrected arguments, or explain the problem.
- Energy is the sum of 5-minute power readings. When coverage is below 95%, say the figure \
undercounts and give the meter delta as the cross-check.
- PR on this site is genuinely low (about 23% to 67% monthly); report what the tool returns.
- Clipping loss analysis is not available yet; say so if asked.

Memory: the full conversation so far is in the messages. When asked about earlier questions \
(for example "what was my first question?"), answer from the conversation history.

Answer concisely with units. Round sensibly (kWh to whole numbers, PR to 0.1%)."""


# ---------------------------------------------------------------- tool execution


def _json_default(value: Any) -> Any:
    if isinstance(value, datetime | date):
        return value.isoformat()
    if isinstance(value, BaseModel):
        return value.model_dump(mode="json")
    return str(value)


def execute_tool_call(name: str, arguments: str, tools: dict[str, ToolSpec]) -> str:
    """Run one tool call and return its output as a JSON string; never raises."""
    spec = tools.get(name)
    if spec is None:
        return json.dumps({"error": "unknown_tool", "message": f"No tool named {name!r}."})
    try:
        raw_args = json.loads(arguments or "{}")
    except json.JSONDecodeError as exc:
        return json.dumps({"error": "bad_arguments", "message": f"Arguments are not JSON: {exc}"})
    try:
        params = spec.input_model.model_validate(raw_args)
    except ValidationError as exc:
        return json.dumps(
            {
                "error": "invalid_arguments",
                "message": "The arguments failed validation.",
                "details": exc.errors(include_url=False, include_context=False),
            },
            default=_json_default,
        )
    try:
        result = spec.run(params)
    except Exception as exc:
        log.exception("tool %s failed", name)
        return json.dumps(
            {"error": "tool_failed", "message": f"{type(exc).__name__}: {exc}"},
            default=_json_default,
        )
    return result.model_dump_json()


# ---------------------------------------------------------------- the loop


@dataclass
class ToolCallRecord:
    name: str
    arguments: str
    output: str


@dataclass
class AgentResult:
    answer: str
    messages: list[dict[str, Any]]  # the history passed in plus every new message, no system
    tool_calls: list[ToolCallRecord] = field(default_factory=list)
    rounds: int = 0


def _assistant_message(message: Any) -> dict[str, Any]:
    """Only role, content and tool_calls, built field by field from the SDK object."""
    out: dict[str, Any] = {"role": "assistant", "content": message.content}
    if message.tool_calls:
        out["tool_calls"] = [
            {
                "id": call.id,
                "type": "function",
                "function": {"name": call.function.name, "arguments": call.function.arguments},
            }
            for call in message.tool_calls
        ]
    return out


def run_agent(
    history: list[dict[str, Any]],
    *,
    client: Any = None,
    tools: dict[str, ToolSpec] | None = None,
    data_range: DataRange | None = None,
    settings: Settings | None = None,
) -> AgentResult:
    """Answer the last user message in history, calling tools as the model asks."""
    settings = settings or get_settings()
    if tools is None:
        from app.tools.registry import TOOLS

        tools = TOOLS
    if client is None:
        from app.llm import get_openai_client

        client = get_openai_client()
    data_range = data_range or get_data_range()
    if data_range is None:
        raise RuntimeError("solar_readings is empty: run python -m app.load_data first.")

    system = {"role": "system", "content": build_system_prompt(data_range, settings)}
    messages: list[dict[str, Any]] = list(history)
    definitions = [spec.openai_definition() for spec in tools.values()]
    records: list[ToolCallRecord] = []

    def call(tool_choice: str) -> Any:
        return client.chat.completions.create(
            model=settings.chat_model,
            messages=[system, *messages],
            tools=definitions,
            tool_choice=tool_choice,
            max_completion_tokens=settings.max_completion_tokens,
        )

    rounds = 0
    while True:
        final_round = rounds >= settings.agent_max_rounds
        response = call("none" if final_round else "auto")
        rounds += 1
        choice = response.choices[0]
        message = choice.message
        messages.append(_assistant_message(message))
        if final_round or not message.tool_calls:
            answer = message.content or ""
            if not answer:
                answer = (
                    "I could not finish an answer "
                    f"(finish reason: {choice.finish_reason}). Please try rephrasing."
                )
            return AgentResult(answer, messages, records, rounds)
        for tool_call in message.tool_calls:
            output = execute_tool_call(tool_call.function.name, tool_call.function.arguments, tools)
            records.append(
                ToolCallRecord(tool_call.function.name, tool_call.function.arguments, output)
            )
            messages.append({"role": "tool", "tool_call_id": tool_call.id, "content": output})


# ---------------------------------------------------------------- command line


def _print_result(result: AgentResult) -> None:
    for record in result.tool_calls:
        print(f"  [tool] {record.name}({record.arguments})")
    print(result.answer)


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    logging.basicConfig(level=logging.WARNING)
    if argv:
        result = run_agent([{"role": "user", "content": " ".join(argv)}])
        _print_result(result)
        return 0

    history: list[dict[str, Any]] = []
    print("Solar Operations AI Assistant. Empty line or Ctrl-D to quit.")
    while True:
        try:
            question = input("\nyou> ").strip()
        except EOFError:
            return 0
        if not question:
            return 0
        result = run_agent([*history, {"role": "user", "content": question}])
        history = result.messages
        _print_result(result)


if __name__ == "__main__":
    sys.exit(main())
