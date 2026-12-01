"""The single boundary between the agent and any language model.

The agent loop depends only on :class:`Provider`. Adapters own every vendor detail:
wire formats, streaming, retries, caching and model-specific request options.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Protocol

from terminal_agent.domain import Message, StopReason, ToolSpec, Usage


@dataclass(frozen=True, slots=True)
class CompletionRequest:
    system: str
    messages: Sequence[Message]
    tools: Sequence[ToolSpec]


@dataclass(frozen=True, slots=True)
class Completion:
    message: Message
    stop_reason: StopReason
    usage: Usage
    model: str
    """The model that actually served the response (it can differ after a fallback)."""
    stop_detail: str | None = None
    """Extra context for unusual stops, such as a refusal category."""


@dataclass(frozen=True, slots=True)
class TextDelta:
    text: str


@dataclass(frozen=True, slots=True)
class ThinkingDelta:
    text: str


type StreamDelta = TextDelta | ThinkingDelta
type DeltaHandler = Callable[[StreamDelta], None]


class ProviderError(Exception):
    """A model call failed. ``retryable`` says whether trying again later could help."""

    def __init__(self, message: str, *, retryable: bool = False) -> None:
        super().__init__(message)
        self.retryable = retryable


class MalformedToolInputError(ProviderError):
    """The model produced tool-call arguments that are not valid JSON.

    Raised before a usable assistant message exists, so the caller should re-issue the
    same request rather than answer a tool call.
    """

    def __init__(self, message: str) -> None:
        super().__init__(message, retryable=True)


class Provider(Protocol):
    @property
    def name(self) -> str: ...

    @property
    def model(self) -> str: ...

    async def complete(
        self, request: CompletionRequest, on_delta: DeltaHandler | None = None
    ) -> Completion:
        """Run one model call, streaming deltas to ``on_delta`` as they arrive."""
        ...
