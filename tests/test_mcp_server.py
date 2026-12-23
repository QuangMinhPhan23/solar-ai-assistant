"""The MCP server exposes the agent's tools with the same inputs, outputs and errors."""

import json

import anyio
from mcp import Client
from pydantic import BaseModel, Field

from app.mcp_server import build_server
from app.tools.common import DateRangeInput, ToolError, ToolSpec


class EchoOutput(BaseModel):
    start_date: str
    days: int


def echo(params: DateRangeInput) -> EchoOutput | ToolError:
    days = (params.end_exclusive - params.start).days
    if days > 31:
        return ToolError(error="too_long", message="At most 31 days.")
    return EchoOutput(start_date=str(params.start_date), days=days)


class SearchInput(BaseModel):
    query: str = Field(description="What to look for.")
    match_count: int = Field(default=5, description="How many passages.")


TOOLS = {
    "echo": ToolSpec(
        name="echo", description="Days in a range.", input_model=DateRangeInput, run=echo
    ),
    "find": ToolSpec(
        name="find",
        description="Search.",
        input_model=SearchInput,
        run=lambda p: EchoOutput(start_date=p.query, days=p.match_count),
    ),
}


def run(coro_fn):
    return anyio.run(coro_fn)


def test_tools_are_listed_with_their_input_schema():
    async def main():
        async with Client(build_server(TOOLS), raise_exceptions=True) as client:
            return {t.name: t for t in (await client.list_tools()).tools}

    tools = run(main)
    assert set(tools) == {"echo", "find"}
    schema = tools["find"].input_schema
    assert schema["required"] == ["query"]
    assert schema["properties"]["query"]["description"] == "What to look for."
    assert schema["properties"]["match_count"]["default"] == 5
    assert tools["echo"].description == "Days in a range."


def test_call_returns_the_tool_json():
    async def main():
        async with Client(build_server(TOOLS), raise_exceptions=True) as client:
            return await client.call_tool(
                "echo", {"start_date": "2024-01-01", "end_date": "2024-01-31"}
            )

    result = run(main)
    assert not result.is_error
    assert json.loads(result.content[0].text) == {"start_date": "2024-01-01", "days": 31}


def test_tool_errors_and_bad_arguments_are_error_results():
    async def main():
        async with Client(build_server(TOOLS), raise_exceptions=True) as client:
            too_long = await client.call_tool(
                "echo", {"start_date": "2024-01-01", "end_date": "2024-03-31"}
            )
            inverted = await client.call_tool(
                "echo", {"start_date": "2024-02-01", "end_date": "2024-01-01"}
            )
            return too_long, inverted

    too_long, inverted = run(main)
    assert too_long.is_error and "too_long" in too_long.content[0].text
    assert inverted.is_error and "before start_date" in inverted.content[0].text
