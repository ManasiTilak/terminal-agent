"""Model providers behind one small interface (see :mod:`terminal_agent.llm.base`)."""

from terminal_agent.llm.base import (
    Completion,
    CompletionRequest,
    DeltaHandler,
    MalformedToolInputError,
    Provider,
    ProviderError,
    StreamDelta,
    TextDelta,
    ThinkingDelta,
)

__all__ = [
    "Completion",
    "CompletionRequest",
    "DeltaHandler",
    "MalformedToolInputError",
    "Provider",
    "ProviderError",
    "StreamDelta",
    "TextDelta",
    "ThinkingDelta",
]
