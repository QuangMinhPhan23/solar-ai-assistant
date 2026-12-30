"""LLM judge: reads one answer next to the full tool outputs it was built from and grades it.

Code checks in spec_eval prove that the right number appears; they cannot see a wrong extra
claim. The judge does: every number and factual claim about this plant must be traceable to a
tool output or a retrieved document. It also grades whether the question was answered, whether
the period used is stated, and whether the answer is clear for a plant operator.

The judge is a separate Claude call with structured output (a Verdict), so its own wording
cannot break the parse. It costs about as much per case as the answer itself.
"""

from __future__ import annotations

import json
from functools import lru_cache
from typing import Any

from pydantic import BaseModel, Field

from app.config import get_settings

JUDGE_MODEL = "claude-opus-5-5"
MAX_OUTPUT_CHARS = 30_000  # per tool output; longer outputs are cut and marked

SYSTEM = f"""You grade answers written by a data assistant for one solar PV plant \
({get_settings().plant_name}, {get_settings().plant_short_location}, \
{get_settings().dc_capacity_kwp:,} kWp DC). Data runs from 2024-01-01 to 2025-08-23 00:55; the \
assistant's "today" is 2025-08-23, so "last month" is July 2025.

You get the assistant's own instructions and tool documentation (in <assistant_context>), the \
user's question (and the earlier turns of the same conversation, if any, whose answers count \
as supported context for this one), every tool call the assistant made for this question \
with its full JSON output, and the final answer. Facts stated in \
<assistant_context> (system specs, definitions, which data columns exist, how metrics treat \
negative power) count as supported.

Grade strictly but fairly:
- grounded: true only if every number and every factual claim about this plant or its data is \
supported by a tool output, a search_documents result or <assistant_context>. Correct \
arithmetic on those outputs (sums, differences, ratios, per-day values) and sensible rounding \
count as supported. Correct \
general PV or geography knowledge (for example seasons in the Southern Hemisphere) is fine. \
A claim about this plant's data that no output supports is unsupported, even if plausible.
- answers_question: the answer addresses what was asked, or clearly explains why it cannot.
- states_period: the answer says which dates it used, when the question involves a period. \
true when no period is involved.
- clear: a client who is not a solar expert could follow it: plain words, the answer first, \
no tool or field names, nothing beyond what was asked except an optional closing list of \
suggested questions, and nothing contradictory or garbled.
List every unsupported claim verbatim, and in notes say briefly what is wrong, if anything."""


class Verdict(BaseModel):
    grounded: bool
    unsupported_claims: list[str] = Field(description="Verbatim quotes from the answer.")
    answers_question: bool
    states_period: bool
    clear: bool
    notes: str


@lru_cache(maxsize=1)
def assistant_context() -> str:
    """The agent's system prompt and tool definitions, exactly as the agent sends them."""
    from app.agent import build_system_prompt
    from app.config import get_settings
    from app.tools.common import get_data_range
    from app.tools.registry import TOOLS

    prompt = build_system_prompt(get_data_range(), get_settings())
    tools = json.dumps([spec.claude_definition() for spec in TOOLS.values()], indent=1)
    return (
        f"<assistant_context>\n<system_prompt>\n{prompt}\n</system_prompt>\n"
        f"<tool_definitions>\n{tools}\n</tool_definitions>\n</assistant_context>"
    )


def _cut(text: str) -> str:
    if len(text) <= MAX_OUTPUT_CHARS:
        return text
    return text[:MAX_OUTPUT_CHARS] + f"\n[cut: {len(text) - MAX_OUTPUT_CHARS} more characters]"


def judge_prompt(
    question: str,
    answer: str,
    tool_calls: list[dict[str, Any]],
    before: list[tuple[str, str]],
) -> str:
    """before holds the earlier (question, answer) turns of the same conversation."""
    parts = []
    if before:
        earlier = "\n".join(
            f'<turn n="{i + 1}">\n<question>{q}</question>\n<answer>{a}</answer>\n</turn>'
            for i, (q, a) in enumerate(before)
        )
        parts.append(f"<earlier_turns>\n{earlier}\n</earlier_turns>")
    parts.append(f"<question>\n{question}\n</question>")
    for i, call in enumerate(tool_calls, 1):
        parts.append(
            f'<tool_call n="{i}" name="{call["name"]}">\n'
            f"<arguments>{json.dumps(call['arguments'])}</arguments>\n"
            f"<output>\n{_cut(call.get('output', ''))}\n</output>\n</tool_call>"
        )
    if not tool_calls:
        parts.append("<tool_calls>none</tool_calls>")
    parts.append(f"<answer>\n{answer}\n</answer>")
    return "\n\n".join(parts)


def judge(
    question: str,
    answer: str,
    tool_calls: list[dict[str, Any]],
    before: list[tuple[str, str]] | None = None,
    *,
    client: Any = None,
    model: str = JUDGE_MODEL,
    context: str | None = None,
) -> tuple[Verdict | None, dict[str, int], str | None]:
    """The verdict, the token usage, and an error message when the judge itself failed."""
    if client is None:
        from app.llm import get_claude_client

        client = get_claude_client()
    if context is None:
        context = assistant_context()
    # The instructions and context are the same for every case: cache them.
    system = [
        {"type": "text", "text": SYSTEM},
        {"type": "text", "text": context, "cache_control": {"type": "ephemeral"}},
    ]
    response = client.messages.parse(
        model=model,
        max_tokens=16000,
        system=system,
        messages=[
            {"role": "user", "content": judge_prompt(question, answer, tool_calls, before or [])}
        ],
        output_format=Verdict,
    )
    usage = {
        name: getattr(response.usage, name, 0) or 0
        for name in (
            "input_tokens",
            "output_tokens",
            "cache_read_input_tokens",
            "cache_creation_input_tokens",
        )
    }
    if response.stop_reason == "refusal" or response.parsed_output is None:
        return None, usage, f"judge returned no verdict (stop reason {response.stop_reason})"
    return response.parsed_output, usage, None
