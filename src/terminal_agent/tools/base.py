"""The tool contract.

A tool turns raw model-supplied arguments into a :class:`PreparedCall` in one step:
validation and binding happen in ``prepare``, so everything after it (permission
checks, execution, rendering) works with arguments that are known to be valid. The
prepared call carries an :class:`Assessment` describing what it would do, which is all
the permission layer ever looks at.
"""

from __future__ import annotations

import asyncio
from abc import ABC, abstractmethod
from collections.abc import Mapping
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any, Protocol

from pydantic import BaseModel, ConfigDict, ValidationError

from terminal_agent.domain import ToolSpec
from terminal_agent.tools.errors import ToolError, ToolInputError
from terminal_agent.tools.file_state import FileStateTracker
from terminal_agent.tools.workspace import Workspace


class ToolEffect(StrEnum):
    READ = "read"
    """Reads the workspace; changes nothing."""
    WRITE = "write"
    """Creates or changes files inside the workspace."""
    EXECUTE = "execute"
    """Runs a process, which can do anything the user can."""
    EXTERNAL = "external"
    """Calls out to a third-party tool server (MCP) whose behaviour is unknown."""


@dataclass(frozen=True, slots=True)
class Rule:
    """What answering "always allow" grants for the rest of the session.

    A later call is allowed without asking when every one of its keys was granted, so
    ``pytest | tail`` and ``pytest && rm x`` need different grants.
    """

    keys: frozenset[str]
    label: str
    """Completes "always allow ... this session", such as ``'pytest' commands``."""

    def __post_init__(self) -> None:
        if not self.keys:
            raise ValueError("a rule needs at least one key")

    @classmethod
    def for_tool(cls, name: str) -> Rule:
        return cls(frozenset({name}), f"{name} calls")


@dataclass(frozen=True, slots=True)
class Assessment:
    effect: ToolEffect
    summary: str
    """One line for the approval prompt, such as ``Run: pytest -q``."""
    rule: Rule
    warnings: tuple[str, ...] = ()
    dangerous: bool = False
    """Dangerous calls are never auto-approved, whatever the permission mode."""


@dataclass(frozen=True, slots=True)
class ToolOutput:
    content: str
    is_error: bool = False
    display: str | None = None
    """Optional richer text for the terminal, such as a diff. Never sent to the model."""


@dataclass(slots=True)
class ToolContext:
    workspace: Workspace
    file_state: FileStateTracker = field(default_factory=FileStateTracker)
    shell_timeout_seconds: float = 120.0
    env: Mapping[str, str] = field(default_factory=dict)
    """Extra environment variables for processes the tools start."""


class PreparedCall(Protocol):
    @property
    def assessment(self) -> Assessment: ...

    async def run(self, ctx: ToolContext) -> ToolOutput: ...


class Tool(Protocol):
    @property
    def name(self) -> str: ...

    @property
    def spec(self) -> ToolSpec: ...

    def prepare(self, raw: Mapping[str, Any]) -> PreparedCall:
        """Validate ``raw`` and bind it. Raises :class:`ToolInputError`."""
        ...


class TypedTool[ArgsT: BaseModel](ABC):
    """Base class for built-in tools whose arguments are a pydantic model."""

    name: str
    description: str
    args_model: type[ArgsT]

    @property
    def spec(self) -> ToolSpec:
        return ToolSpec(
            name=self.name,
            description=self.description,
            input_schema=_clean_schema(self.args_model.model_json_schema()),
        )

    def prepare(self, raw: Mapping[str, Any]) -> PreparedCall:
        try:
            args = self.args_model.model_validate(dict(raw))
        except ValidationError as exc:
            raise ToolInputError(_describe_validation_error(exc)) from exc
        return _BoundCall(self, args, self.assess(args))

    @abstractmethod
    def assess(self, args: ArgsT) -> Assessment: ...

    @abstractmethod
    async def run(self, args: ArgsT, ctx: ToolContext) -> ToolOutput: ...


class ToolArgs(BaseModel):
    """Base for tool argument models. Unknown arguments are rejected, not ignored."""

    model_config = ConfigDict(extra="forbid")


class SyncTool[ArgsT: BaseModel](TypedTool[ArgsT]):
    """A tool whose work is blocking IO, run in a worker thread off the event loop.

    Any :class:`ToolError` raised by ``run_sync`` becomes an error result.
    """

    async def run(self, args: ArgsT, ctx: ToolContext) -> ToolOutput:
        return await asyncio.to_thread(self._run_guarded, args, ctx)

    def _run_guarded(self, args: ArgsT, ctx: ToolContext) -> ToolOutput:
        try:
            return self.run_sync(args, ctx)
        except ToolError as exc:
            return ToolOutput(str(exc), is_error=True)

    @abstractmethod
    def run_sync(self, args: ArgsT, ctx: ToolContext) -> ToolOutput: ...


@dataclass(frozen=True, slots=True)
class _BoundCall[ArgsT: BaseModel]:
    tool: TypedTool[ArgsT]
    args: ArgsT
    assessment: Assessment

    async def run(self, ctx: ToolContext) -> ToolOutput:
        return await self.tool.run(self.args, ctx)


def _describe_validation_error(exc: ValidationError) -> str:
    problems = []
    for err in exc.errors():
        where = ".".join(str(part) for part in err["loc"]) or "arguments"
        problems.append(f"{where}: {err['msg']}")
    return "Invalid arguments: " + "; ".join(problems)


def _clean_schema(schema: dict[str, Any]) -> dict[str, Any]:
    """Drop pydantic's auto-generated titles; they cost tokens and tell the model nothing."""
    cleaned: dict[str, Any] = {}
    for key, value in schema.items():
        if key == "title" and isinstance(value, str):
            continue
        if isinstance(value, dict):
            cleaned[key] = _clean_schema(value)
        else:
            cleaned[key] = value
    return cleaned
