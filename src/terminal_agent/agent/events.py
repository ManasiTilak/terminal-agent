"""Everything the agent reports while it works.

The loop never prints. It emits these events to an :class:`EventSink`, and the
terminal renderer, the eval runner and the tests each decide what to do with them.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Literal, Protocol

from terminal_agent.domain import Message, ToolResultBlock, ToolUseBlock, Usage
from terminal_agent.llm import TextDelta, ThinkingDelta


class TurnStatus(StrEnum):
    COMPLETED = "completed"
    REFUSED = "refused"
    TRUNCATED = "truncated"
    """The answer hit the output-token limit."""
    STEP_LIMIT = "step_limit"
    ERROR = "error"
    INTERRUPTED = "interrupted"


@dataclass(frozen=True, slots=True)
class TurnResult:
    status: TurnStatus
    text: str
    """The final assistant text of the turn."""
    steps: int
    usage: Usage
    cost: float | None
    error: str | None = None


@dataclass(frozen=True, slots=True)
class AssistantMessage:
    message: Message


@dataclass(frozen=True, slots=True)
class ToolCallStarted:
    call: ToolUseBlock
    summary: str
    """Human-readable description, such as ``Edit src/app.py``."""


@dataclass(frozen=True, slots=True)
class ToolCallFinished:
    call: ToolUseBlock
    result: ToolResultBlock
    display: str | None = None
    denied: bool = False


@dataclass(frozen=True, slots=True)
class UsageUpdated:
    model: str
    call: Usage
    call_cost: float | None
    session: Usage
    session_cost: float | None


@dataclass(frozen=True, slots=True)
class CompactionStarted:
    estimated_tokens: int


@dataclass(frozen=True, slots=True)
class CompactionFinished:
    tokens_before: int
    tokens_after: int


@dataclass(frozen=True, slots=True)
class Notice:
    level: Literal["info", "warning", "error"]
    text: str


@dataclass(frozen=True, slots=True)
class TurnFinished:
    result: TurnResult


type AgentEvent = (
    TextDelta
    | ThinkingDelta
    | AssistantMessage
    | ToolCallStarted
    | ToolCallFinished
    | UsageUpdated
    | CompactionStarted
    | CompactionFinished
    | Notice
    | TurnFinished
)


class EventSink(Protocol):
    def emit(self, event: AgentEvent) -> None: ...


class NullSink:
    def emit(self, event: AgentEvent) -> None:
        pass


class CollectingSink:
    """Keeps every event; handy in tests and for post-run analysis."""

    def __init__(self) -> None:
        self.events: list[AgentEvent] = []

    def emit(self, event: AgentEvent) -> None:
        self.events.append(event)

    def of_type[E](self, kind: type[E]) -> list[E]:
        return [e for e in self.events if isinstance(e, kind)]
