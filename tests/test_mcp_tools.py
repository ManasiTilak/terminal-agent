from __future__ import annotations

from pathlib import Path
from typing import TextIO

from mcp import Client
from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError as McpToolError

from terminal_agent.domain import ToolUseBlock
from terminal_agent.mcp_tools import McpConnections, McpServerSpec, tool_name
from terminal_agent.tools import ToolContext, ToolEffect, ToolRegistry, builtin_tools


def demo_server() -> MCPServer:
    server = MCPServer("demo")

    @server.tool()
    def add(a: int, b: int) -> int:
        """Add two numbers."""
        return a + b

    @server.tool()
    def refuse() -> str:
        """Always fails."""
        raise McpToolError("not allowed today")

    return server


def in_process(spec: McpServerSpec, errlog: TextIO) -> Client:
    if spec.name == "broken":
        raise OSError("command not found")
    return Client(demo_server())


async def test_mcp_tools_are_exposed_and_callable(tmp_path: Path, ctx: ToolContext) -> None:
    specs = [McpServerSpec(name="demo", command="unused"), McpServerSpec("broken", command="x")]
    async with McpConnections(specs, log_dir=tmp_path, client_factory=in_process) as mcp:
        assert "broken" in mcp.errors
        assert "command not found" in mcp.errors["broken"]
        registry = ToolRegistry([*builtin_tools(), *mcp.tools])
        assert "mcp__demo__add" in registry
        spec = next(s for s in registry.specs() if s.name == "mcp__demo__add")
        assert spec.description.startswith("[MCP server 'demo'] Add two numbers")
        assert spec.input_schema["required"] == ["a", "b"]

        prepared = registry.prepare(
            ToolUseBlock(id="1", name="mcp__demo__add", input={"a": 2, "b": 3})
        )
        assert prepared.assessment.effect is ToolEffect.EXTERNAL
        output = await registry.run(prepared, ctx)
        assert not output.is_error
        assert output.content == "5"

        failing = registry.prepare(ToolUseBlock(id="2", name="mcp__demo__refuse", input={}))
        output = await registry.run(failing, ctx)
        assert output.is_error
        assert "not allowed today" in output.content


def test_tool_names_are_sanitised_and_bounded() -> None:
    assert tool_name("my server", "do.thing") == "mcp__my_server__do_thing"
    assert len(tool_name("s" * 40, "t" * 40)) == 64
