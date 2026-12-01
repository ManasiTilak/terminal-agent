"""Provider-neutral conversation types.

Everything else in the package speaks in these types. Provider adapters translate
them to and from each vendor's wire format, so no module above ``llm`` ever sees an
SDK object.

All models are frozen: a message, once appended to a conversation, is never edited.
That matters for correctness, not just style: Anthropic binds each thinking block to
the exact history that produced it, so an edited earlier turn invalidates every later
thinking block.
"""

from __future__ import annotations

from enum import StrEnum
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field


class _Frozen(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


class TextBlock(_Frozen):
    type: Literal["text"] = "text"
    text: str


class ThinkingBlock(_Frozen):
    """Model reasoning. Replayed verbatim; ``signature`` is opaque and provider-owned."""

    type: Literal["thinking"] = "thinking"
    thinking: str
    signature: str


class RedactedThinkingBlock(_Frozen):
    type: Literal["redacted_thinking"] = "redacted_thinking"
    data: str


class ToolUseBlock(_Frozen):
    type: Literal["tool_use"] = "tool_use"
    id: str
    name: str
    input: dict[str, Any]


class ToolResultBlock(_Frozen):
    type: Literal["tool_result"] = "tool_result"
    tool_use_id: str
    content: str
    is_error: bool = False


class OpaqueBlock(_Frozen):
    """A provider-specific block that must be echoed back exactly as received.

    Only the adapter for ``provider`` understands ``payload``; every other adapter
    drops the block when building a request.
    """

    type: Literal["opaque"] = "opaque"
    provider: str
    payload: dict[str, Any]


ContentBlock = Annotated[
    TextBlock
    | ThinkingBlock
    | RedactedThinkingBlock
    | ToolUseBlock
    | ToolResultBlock
    | OpaqueBlock,
    Field(discriminator="type"),
]

Role = Literal["user", "assistant"]


class Message(_Frozen):
    role: Role
    content: tuple[ContentBlock, ...]

    @classmethod
    def user_text(cls, text: str) -> Message:
        return cls(role="user", content=(TextBlock(text=text),))

    @property
    def text(self) -> str:
        return "".join(b.text for b in self.content if isinstance(b, TextBlock))

    @property
    def tool_uses(self) -> tuple[ToolUseBlock, ...]:
        return tuple(b for b in self.content if isinstance(b, ToolUseBlock))

    def without_thinking(self) -> Message:
        kept = tuple(
            b for b in self.content if not isinstance(b, ThinkingBlock | RedactedThinkingBlock)
        )
        return self.model_copy(update={"content": kept})


class ToolSpec(_Frozen):
    """What the model is told about a tool: a name, a description and a JSON Schema."""

    name: str
    description: str
    input_schema: dict[str, Any]


class StopReason(StrEnum):
    END_TURN = "end_turn"
    TOOL_USE = "tool_use"
    MAX_TOKENS = "max_tokens"
    REFUSAL = "refusal"
    PAUSE = "pause"
    OTHER = "other"


class Usage(_Frozen):
    """Token counts for one model call.

    ``input_tokens`` excludes cached tokens, matching Anthropic's reporting; adapters
    for other providers normalise to the same meaning.
    """

    input_tokens: int = 0
    output_tokens: int = 0
    cache_read_tokens: int = 0
    cache_write_tokens: int = 0

    @property
    def context_tokens(self) -> int:
        """Size of the prompt the model saw: everything sent, cached or not."""
        return self.input_tokens + self.cache_read_tokens + self.cache_write_tokens

    def __add__(self, other: Usage) -> Usage:
        return Usage(
            input_tokens=self.input_tokens + other.input_tokens,
            output_tokens=self.output_tokens + other.output_tokens,
            cache_read_tokens=self.cache_read_tokens + other.cache_read_tokens,
            cache_write_tokens=self.cache_write_tokens + other.cache_write_tokens,
        )
