"""Expose tools from MCP servers as ordinary agent tools.

Servers are connected once when a session starts and their tools are frozen into the
session's tool list. A server that fails to start is reported and skipped rather than
aborting the session.

Security: MCP servers are third-party code, and their tool descriptions and results
are untrusted text that reaches the model. Every MCP call therefore counts as an
``EXTERNAL`` effect, which asks for approval outside full-auto mode. Server-provided
hints such as ``readOnlyHint`` are deliberately ignored for permissions.
"""

from __future__ import annotations

import contextlib
import json
import re
from collections.abc import Callable, Mapping
from contextlib import AsyncExitStack
from dataclasses import dataclass, field
from pathlib import Path
from types import TracebackType
from typing import Any, Protocol, Self, TextIO

import mcp_types
from mcp import Client, StdioServerParameters
from mcp.client.stdio import stdio_client

from terminal_agent.domain import ToolSpec
from terminal_agent.tools import (
    Assessment,
    PreparedCall,
    Rule,
    Tool,
    ToolContext,
    ToolEffect,
    ToolInputError,
    ToolOutput,
)
from terminal_agent.tools.output import truncate_middle

_NAME_UNSAFE = re.compile(r"[^a-zA-Z0-9_-]")
MAX_TOOL_NAME = 64


@dataclass(frozen=True, slots=True)
class McpServerSpec:
    name: str
    command: str | None = None
    args: tuple[str, ...] = ()
    env: Mapping[str, str] = field(default_factory=dict)
    url: str | None = None


class McpSession(Protocol):
    """The slice of ``mcp.Client`` this module uses; lets tests substitute a fake."""

    async def list_tools(self, *, cursor: str | None = None) -> mcp_types.ListToolsResult: ...

    async def call_tool(
        self, name: str, arguments: dict[str, Any] | None = None
    ) -> mcp_types.CallToolResult: ...


type ClientFactory = Callable[[McpServerSpec, TextIO], Client]


def default_client_factory(spec: McpServerSpec, errlog: TextIO) -> Client:
    if spec.url is not None:
        return Client(spec.url)
    if spec.command is None:
        raise ValueError(f"MCP server {spec.name!r} has neither a command nor a url")
    params = StdioServerParameters(command=spec.command, args=list(spec.args), env=dict(spec.env))
    return Client(stdio_client(params, errlog=errlog))


def tool_name(server: str, tool: str) -> str:
    name = _NAME_UNSAFE.sub("_", f"mcp__{server}__{tool}")
    return name[:MAX_TOOL_NAME]


class McpTool:
    def __init__(self, server: str, tool: mcp_types.Tool, session: McpSession) -> None:
        self._server = server
        self._remote_name = tool.name
        self._session = session
        schema = dict(tool.input_schema) or {"type": "object"}
        schema.setdefault("type", "object")
        description = (tool.description or "").strip() or f"{tool.name} (no description)"
        self._spec = ToolSpec(
            name=tool_name(server, tool.name),
            description=f"[MCP server '{server}'] {description}",
            input_schema=schema,
        )

    @property
    def name(self) -> str:
        return self._spec.name

    @property
    def spec(self) -> ToolSpec:
        return self._spec

    def prepare(self, raw: Mapping[str, Any]) -> PreparedCall:
        if "_invalid" in raw:
            raise ToolInputError("Invalid arguments: expected a JSON object")
        args = dict(raw)
        preview = json.dumps(args, ensure_ascii=False)
        if len(preview) > 120:
            preview = preview[:117] + "..."
        assessment = Assessment(
            effect=ToolEffect.EXTERNAL,
            summary=f"MCP {self._server}.{self._remote_name} {preview}",
            rule=Rule.for_tool(self.name),
        )
        return _McpCall(self, args, assessment)

    async def call(self, args: dict[str, Any]) -> ToolOutput:
        result = await self._session.call_tool(self._remote_name, args)
        return ToolOutput(truncate_middle(render_result(result)), is_error=result.is_error)


@dataclass(frozen=True, slots=True)
class _McpCall:
    tool: McpTool
    args: dict[str, Any]
    assessment: Assessment

    async def run(self, ctx: ToolContext) -> ToolOutput:
        return await self.tool.call(self.args)


def render_result(result: mcp_types.CallToolResult) -> str:
    parts: list[str] = []
    for item in result.content:
        if isinstance(item, mcp_types.TextContent):
            parts.append(item.text)
        else:
            parts.append(f"[{item.type} content omitted]")
    if not parts and result.structured_content is not None:
        parts.append(json.dumps(result.structured_content, ensure_ascii=False, indent=2))
    return "\n".join(parts) or "(no output)"


class McpConnections:
    """Async context manager that connects to every configured server."""

    def __init__(
        self,
        specs: list[McpServerSpec],
        *,
        log_dir: Path,
        client_factory: ClientFactory = default_client_factory,
    ) -> None:
        self._specs = specs
        self._log_dir = log_dir
        self._factory = client_factory
        self._stack = AsyncExitStack()
        self.tools: list[Tool] = []
        self.errors: dict[str, str] = {}

    async def __aenter__(self) -> Self:
        if self._specs:
            self._log_dir.mkdir(parents=True, exist_ok=True)
        for spec in self._specs:
            try:
                await self._connect(spec)
            except Exception as exc:  # one bad server must not stop the session
                self.errors[spec.name] = f"{type(exc).__name__}: {exc}"
        return self

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        with contextlib.suppress(Exception):
            await self._stack.aclose()

    async def _connect(self, spec: McpServerSpec) -> None:
        server_stack = AsyncExitStack()
        try:
            errlog = server_stack.enter_context(
                (self._log_dir / f"mcp-{spec.name}.log").open("a", encoding="utf-8")
            )
            client = await server_stack.enter_async_context(self._factory(spec, errlog))
            remote_tools = await _list_all_tools(client)
        except BaseException:
            with contextlib.suppress(Exception):
                await server_stack.aclose()
            raise
        self._stack.push_async_callback(server_stack.aclose)
        self.tools.extend(McpTool(spec.name, tool, client) for tool in remote_tools)


async def _list_all_tools(session: McpSession, max_pages: int = 50) -> list[mcp_types.Tool]:
    tools: list[mcp_types.Tool] = []
    cursor: str | None = None
    for _ in range(max_pages):
        page = await session.list_tools(cursor=cursor)
        tools.extend(page.tools)
        cursor = page.next_cursor
        if cursor is None:
            break
    return tools
