"""MCP server: the six solar tools for any MCP client (Claude Desktop, Claude Code, other agents).

The server exposes the same tools the chat agent uses, with the same input validation and the
same JSON output. It does not call Claude; the client's own model does the talking.

Run over stdio (what desktop clients launch):
    python -m app.mcp_server
Run over HTTP:
    python -m app.mcp_server --http --port 8001
"""

from __future__ import annotations

import argparse
import inspect
from collections.abc import Callable
from typing import Annotated

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError as MCPToolError

from app.agent import execute_tool_call, is_error_output
from app.config import get_settings
from app.tools.common import ToolSpec


def instructions() -> str:
    settings = get_settings()
    return (
        f"Tools for the {settings.plant_name} solar PV plant ({settings.plant_location}, "
        f"{settings.dc_capacity_kwp:,} kWp), 5-minute data. Every result carries data coverage: "
        "say how complete the data was, and prefer the meter reading over the power sum when "
        "coverage is below 100%. For best and worst periods, quote the rankings the tools "
        "return instead of sorting a breakdown."
    )


def tool_function(spec: ToolSpec, tools: dict[str, ToolSpec]) -> Callable[..., str]:
    """A function whose signature is the tool's input model, so MCP builds the same schema."""

    def call(**arguments: object) -> str:
        provided = {k: v for k, v in arguments.items() if v is not None}
        output = execute_tool_call(spec.name, provided, tools)
        if is_error_output(output):
            raise MCPToolError(output)  # sent back as an error result, with this text
        return output

    parameters = []
    for name, field in spec.input_model.model_fields.items():
        default = inspect.Parameter.empty if field.is_required() else field.default
        parameters.append(
            inspect.Parameter(
                name,
                inspect.Parameter.KEYWORD_ONLY,
                default=default,
                annotation=Annotated[field.annotation, field],
            )
        )
    call.__signature__ = inspect.Signature(parameters, return_annotation=str)
    call.__annotations__ = {p.name: p.annotation for p in parameters} | {"return": str}
    call.__name__ = spec.name
    call.__doc__ = spec.description
    return call


def build_server(tools: dict[str, ToolSpec] | None = None) -> MCPServer:
    if tools is None:
        from app.tools.registry import TOOLS

        tools = TOOLS
    server = MCPServer(name="solar-ai-assistant", instructions=instructions())
    for spec in tools.values():
        server.add_tool(tool_function(spec, tools), name=spec.name, description=spec.description)
    return server


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--http", action="store_true", help="serve over HTTP instead of stdio")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8001)
    args = parser.parse_args()
    server = build_server()
    if args.http:
        server.run("streamable-http", host=args.host, port=args.port)
    else:
        server.run()


if __name__ == "__main__":
    main()
