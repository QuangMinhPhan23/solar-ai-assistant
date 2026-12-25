"""The agent: a plain tool-calling loop on the Claude Messages API.

    python -m app.agent "What was the PR in January 2024?"   # one question
    python -m app.agent                                      # interactive chat with memory

Loop rules:
- At most `agent_max_rounds` (6) model calls may ask for tools. If the last of them still asks,
  its tool calls are answered and one final call runs with tool_choice "none".
- Each response's content is appended back unchanged, as the list of SDK blocks. It holds the
  model's thinking blocks, which must go back exactly as they came; history is append-only.
- Every tool_use block gets a tool_result, also when the tool fails (then is_error is set). All
  results of one round go back together in a single user message. Tool output is a JSON string.
- The full prior history is accepted and never truncated (the spec asks a memory question after
  10 turns).
- Claude Opus 5.5 always thinks (adaptive); output_config.effort sets how much. No temperature,
  top_p or thinking budget is sent: the model rejects them.
- A safety decline comes back as stop_reason "refusal". With refusal_fallbacks on, the API has
  already retried on a fallback model before that happens, so the loop only reports it.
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
from app.tracing import start_trace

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
- State only what a tool result or search_documents supports. Do not describe weather, causes \
or equipment that no tool returned (for example, do not call a month clear or dry without \
rainfall data).
- The dataset also holds wind speed and direction, rainfall, air pressure, hail and phase \
current, but no tool reports them. If asked, say no tool reports them yet; never say the data \
does not exist.
- Two completeness measures exist. coverage_pct (energy, specific_yield, performance_ratio, \
general_stats) is the share of 5-minute slots with a power value; completeness_pct \
(data_quality) is the share of slots with any row. Name the one you quote, for example "power \
readings cover 87.3% of slots"; never describe coverage_pct as the share of readings that exist.
- sample_timestamps are only the first 20 flagged times, in time order. Do not generalise from \
them; for when night generation happens, use night_generation_by_hour.
- aggregation: 'default' is the total only; 'hourly', 'daily', 'monthly', 'yearly' add a \
breakdown of at most 400 rows. The page draws a chart from the last breakdown, so for energy, \
specific yield and performance ratio ask for one even when only the total is wanted: hourly \
for one day, daily for up to about two months, monthly for longer, yearly for over three \
years. The answer text still gives only what was asked; never describe the chart.
- If a tool returns an error, read its hint and retry once with corrected arguments, or explain \
the problem.
- Energy: give one figure per period, the meter figure (meter_delta_kwh; for specific yield, \
meter_specific_yield_kwh_per_kwp). It counts all energy even when 5-minute readings are missing. \
Use the power-sum figure only when the meter figure is null or meter_spans_earlier_gap is true \
for that period, and write "at least" before it when its coverage is below 95%. Never show both \
figures or explain how energy is measured, unless asked.
- PR on this site is genuinely low (about 23% to 67% monthly); report what the tool returns.
- PR uses only rows where power, irradiance and module temperature are all present. Never say \
gaps do not bias PR. Mention gaps only when the person asks how complete or reliable the \
figure is; then say they shrink the sample and uneven gaps can shift it.
- performance_ratio's actual and reference energy cover only the rows PR uses. Never present \
them as what the plant produced; production comes from the energy tool.
- For best, worst, highest, lowest, top-N or runner-up questions, quote the tool's rankings \
(rankings or missing_points_ranking), never your own sorting of a breakdown. Rankings skip \
periods the data only partly covers (listed in left_out); mention them only when the person \
asks why a period is missing from the ranking. When there are rankings for \
two measures (meter and power sum), use the meter ranking.
- Before writing a trend sentence about a breakdown, check it against every value in the \
breakdown; describe only what the numbers show.
- Present an explanation that no tool proves as likely, not certain (for example "the gap fits \
the missing readings"). Say nothing about the plant before 2024 or after the data ends beyond \
that there is no data.
- When energy returns meter_rollovers, the meter figure already accounts for them; mention a \
rollover only when the person asks about the meter.
- Clipping loss analysis is not available yet; say so if asked.

Memory: the full conversation so far is in the messages. When asked about earlier questions \
(for example "what was my first question?"), answer from the conversation history.

How to answer: the people asking are plant owners and clients, and many are not solar experts. \
Be simple and direct.
- Answer only the question asked, nothing more. Put the answer first, in one plain sentence: \
the number, its unit and the dates.
- Keep it short: about 50 words or less, unless the person asks for a breakdown. Use a small \
table only when the question asks for several values (for example month by month), with one \
value column per thing asked.
- Do not add best or worst, comparisons, trends, causes, methods, how complete the data is or \
other caveats the person did not ask for. Put those in the suggested questions instead. Two \
exceptions: a figure that is only a lower bound gets "at least", and when the period asked \
for runs past the end of the data, say the figure only covers up to the last date of data.
- Do not use the words meter, readings, missing, coverage, slots, irradiance or kWp unless the \
question uses them or is about data quality. Write "performance ratio", not "PR", and the first \
time add a few words on what it means (how much of the available sunlight the panels turned \
into power, allowing for heat). Write "per kW of panels" for kWp.
- No headings, no bold labels, no "caveats" or "summary" sections. Do not repeat the question, \
say what you checked, or add a sentence about what else could be looked at.
- For data quality, say "readings" (one every 5 minutes), never "slots".
- Write periods in words: "April to June 2025", not "Q2" or "2025-Q2"; "1 to 31 March 2025", \
not ISO dates.
- A broad question (for example "is the plant doing well?") gets a short verdict with 2 or 3 key \
numbers.
- When the person asks for more detail, a breakdown or the reason, give it.
- End every answer with a line "Suggested questions:" and then 2 or 3 short follow-up questions, \
one per line starting with "- ". Write them the way the person would ask them, about things this \
data can answer (for example the best month, a comparison with last year, how complete the \
data was).
- Round sensibly (kWh to whole numbers, performance ratio to 0.1%). Never write en dashes or em \
dashes: for ranges write "to" (Jan to Mar) or a hyphen. Never show tool names or field names \
(such as completeness_pct or night_generation_by_hour). Write a negative value as a number with \
its sign (for example "as low as -0.198 kW")."""


# ---------------------------------------------------------------- tool execution


def _json_default(value: Any) -> Any:
    if isinstance(value, datetime | date):
        return value.isoformat()
    if isinstance(value, BaseModel):
        return value.model_dump(mode="json")
    return str(value)


def execute_tool_call(
    name: str, arguments: dict[str, Any] | str, tools: dict[str, ToolSpec]
) -> str:
    """Run one tool call and return its output as a JSON string; never raises.

    arguments is the tool_use block's input (a dict), or a JSON string of it.
    """
    spec = tools.get(name)
    if spec is None:
        return json.dumps({"error": "unknown_tool", "message": f"No tool named {name!r}."})
    if isinstance(arguments, str):
        try:
            raw_args = json.loads(arguments or "{}")
        except json.JSONDecodeError as exc:
            return json.dumps(
                {"error": "bad_arguments", "message": f"Arguments are not JSON: {exc}"}
            )
    else:
        raw_args = arguments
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


def is_error_output(output: str) -> bool:
    """True when a tool output is a structured error (a JSON object with an "error" key)."""
    try:
        parsed = json.loads(output)
    except json.JSONDecodeError:
        return False
    return isinstance(parsed, dict) and "error" in parsed


# ---------------------------------------------------------------- the loop

FALLBACK_BETA = "server-side-fallback-2026-07-01"

REFUSAL_ANSWER = (
    "The model declined to answer this request. Please rephrase the question about the PV "
    "system or its data."
)


@dataclass
class ToolCallRecord:
    name: str
    arguments: str  # the tool input as a JSON string
    output: str


@dataclass
class AgentResult:
    answer: str
    messages: list[dict[str, Any]]  # the history passed in plus every new message
    tool_calls: list[ToolCallRecord] = field(default_factory=list)
    rounds: int = 0
    usage: dict[str, int] = field(default_factory=dict)  # tokens summed over every model call


def _plain(value: Any) -> Any:
    """SDK blocks turned into JSON-ready dicts, for tracing only (never sent back)."""
    if hasattr(value, "model_dump"):
        return value.model_dump(mode="json", exclude_none=True)
    if isinstance(value, list):
        return [_plain(item) for item in value]
    if isinstance(value, dict):
        return {key: _plain(item) for key, item in value.items()}
    return value


def _usage(response: Any) -> dict[str, int]:
    usage = getattr(response, "usage", None)
    fields = (
        "input_tokens",
        "output_tokens",
        "cache_read_input_tokens",
        "cache_creation_input_tokens",
    )
    out = {name: getattr(usage, name, None) for name in fields}
    return {name: value for name, value in out.items() if isinstance(value, int)}


def _text(content: list[Any]) -> str:
    return "\n\n".join(block.text for block in content if block.type == "text").strip()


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
        from app.llm import get_claude_client

        client = get_claude_client()
    data_range = data_range or get_data_range()
    if data_range is None:
        raise RuntimeError("solar_readings is empty: run python -m app.load_data first.")

    system = build_system_prompt(data_range, settings)
    messages: list[dict[str, Any]] = list(history)
    definitions = [spec.claude_definition() for spec in tools.values()]
    records: list[ToolCallRecord] = []
    usage_total: dict[str, int] = {}
    trace = start_trace(_plain(history[-1]) if history else None)
    extra: dict[str, Any] = {}
    if settings.refusal_fallbacks:
        extra = {"betas": [FALLBACK_BETA], "fallbacks": "default"}

    def call(tool_choice: str) -> Any:
        # Top-level cache_control caches the longest stable prefix (tools, system, history).
        return client.beta.messages.create(
            model=settings.chat_model,
            max_tokens=settings.max_tokens,
            system=system,
            messages=messages,
            tools=definitions,
            tool_choice={"type": tool_choice},
            output_config={"effort": settings.effort},
            cache_control={"type": "ephemeral"},
            **extra,
        )

    def finish(answer: str, rounds: int) -> AgentResult:
        trace.end(answer)
        return AgentResult(answer, messages, records, rounds, usage_total)

    rounds = 0
    while True:
        final_round = rounds >= settings.agent_max_rounds
        sent_last = _plain(messages[-1])
        response = call("none" if final_round else "auto")
        rounds += 1
        content = list(response.content)
        call_usage = _usage(response)
        for name, value in call_usage.items():
            usage_total[name] = usage_total.get(name, 0) + value
        trace.generation(
            model=getattr(response, "model", settings.chat_model),
            input=sent_last,
            output=_plain(content),
            usage=call_usage,
            metadata={"stop_reason": response.stop_reason, "round": rounds},
        )
        if response.stop_reason == "refusal":
            # Nothing is appended: a refused turn can be empty, and the next user message
            # simply follows this one.
            return finish(REFUSAL_ANSWER, rounds)
        messages.append({"role": "assistant", "content": content})

        tool_uses = [block for block in content if block.type == "tool_use"]
        if tool_uses:
            results = []
            for block in tool_uses:
                output = execute_tool_call(block.name, block.input, tools)
                failed = is_error_output(output)
                records.append(ToolCallRecord(block.name, json.dumps(block.input), output))
                trace.tool(name=block.name, input=block.input, output=output, is_error=failed)
                result: dict[str, Any] = {
                    "type": "tool_result",
                    "tool_use_id": block.id,
                    "content": output,
                }
                if failed:
                    result["is_error"] = True
                results.append(result)
            messages.append({"role": "user", "content": results})
            if not final_round:
                continue

        answer = _text(content)
        if not answer:
            answer = (
                "I could not finish an answer "
                f"(stop reason: {response.stop_reason}). Please try rephrasing."
            )
        return finish(answer, rounds)


# ---------------------------------------------------------------- command line


def _print_result(result: AgentResult) -> None:
    for record in result.tool_calls:
        print(f"  [tool] {record.name}({record.arguments})")
    print(result.answer)


NO_CREDENTIALS = (
    "No Claude API credentials. Run `ant auth login`, or set ANTHROPIC_API_KEY in .env. "
    "API usage is billed to a Claude Console organization (Max plan API credits can be linked "
    "to one on claude.ai under Settings, Billing)."
)


def _ask(history: list[dict[str, Any]]) -> AgentResult | None:
    """run_agent with credential and billing problems turned into one readable line."""
    import anthropic

    try:
        return run_agent(history)
    except anthropic.AuthenticationError:
        print(NO_CREDENTIALS, file=sys.stderr)
    except anthropic.APIStatusError as exc:
        print(f"Claude API error {exc.status_code}: {exc.message}", file=sys.stderr)
    except TypeError as exc:
        if "authentication method" not in str(exc):
            raise
        print(NO_CREDENTIALS, file=sys.stderr)
    return None


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    logging.basicConfig(level=logging.WARNING)
    if argv:
        result = _ask([{"role": "user", "content": " ".join(argv)}])
        if result is None:
            return 1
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
        result = _ask([*history, {"role": "user", "content": question}])
        if result is None:
            return 1
        history = result.messages
        _print_result(result)


if __name__ == "__main__":
    sys.exit(main())
