"""The set of tools offered to the model for one session."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Iterable

from terminal_agent.domain import ToolResultBlock, ToolSpec, ToolUseBlock
from terminal_agent.tools.base import PreparedCall, Tool, ToolContext, ToolOutput
from terminal_agent.tools.errors import ToolError
from terminal_agent.tools.files import EditFileTool, ReadFileTool, WriteFileTool
from terminal_agent.tools.search import GrepTool, ListFilesTool
from terminal_agent.tools.shell import RunShellTool


class DuplicateToolError(ValueError):
    pass


class ToolRegistry:
    """Tools in a fixed order. The order and set must not change mid-session: the
    tool list is part of the cached, signed prompt prefix."""

    def __init__(self, tools: Iterable[Tool] = ()) -> None:
        self._tools: dict[str, Tool] = {}
        for tool in tools:
            self.register(tool)

    def register(self, tool: Tool) -> None:
        if tool.name in self._tools:
            raise DuplicateToolError(f"a tool named {tool.name!r} is already registered")
        self._tools[tool.name] = tool

    def __contains__(self, name: str) -> bool:
        return name in self._tools

    @property
    def names(self) -> list[str]:
        return list(self._tools)

    def specs(self) -> list[ToolSpec]:
        return [tool.spec for tool in self._tools.values()]

    def fingerprint(self) -> str:
        """A stable hash of the tool definitions, to detect a changed tool set on resume."""
        payload = json.dumps([s.model_dump(mode="json") for s in self.specs()], sort_keys=True)
        return hashlib.sha256(payload.encode()).hexdigest()[:16]

    def prepare(self, call: ToolUseBlock) -> PreparedCall:
        """Validate a call. Raises :class:`ToolError` for unknown tools or bad input."""
        tool = self._tools.get(call.name)
        if tool is None:
            raise ToolError(f"Unknown tool {call.name!r}. Available: {', '.join(self._tools)}")
        return tool.prepare(call.input)

    @staticmethod
    async def run(prepared: PreparedCall, ctx: ToolContext) -> ToolOutput:
        """Run a prepared call. Unexpected exceptions become error results, so one
        broken tool cannot crash the session; cancellation still propagates."""
        try:
            return await prepared.run(ctx)
        except ToolError as exc:
            return ToolOutput(str(exc), is_error=True)
        except Exception as exc:
            return ToolOutput(f"Tool failed unexpectedly: {type(exc).__name__}: {exc}", True)


def builtin_tools() -> list[Tool]:
    return [
        ReadFileTool(),
        WriteFileTool(),
        EditFileTool(),
        ListFilesTool(),
        GrepTool(),
        RunShellTool(),
    ]


def result_block(call: ToolUseBlock, output: ToolOutput) -> ToolResultBlock:
    return ToolResultBlock(tool_use_id=call.id, content=output.content, is_error=output.is_error)


def error_result(call: ToolUseBlock, message: str) -> ToolResultBlock:
    return ToolResultBlock(tool_use_id=call.id, content=message, is_error=True)
