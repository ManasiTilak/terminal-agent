"""Anthropic Messages API adapter.

Request shape decisions, all deliberate:

* Streaming with the beta endpoint, because the server-side refusal fallback and the
  ``updates`` thinking display are beta features. Streaming also avoids HTTP timeouts
  on long generations.
* The system prompt and tool list are sent byte-identical on every request of a
  session. That keeps the prompt cache warm and keeps earlier thinking blocks valid
  (the API binds each one to the prefix that produced it).
* Tools use ``eager_input_streaming``, so the server no longer validates tool input.
  The tool registry validates every input against its schema before running it, and
  unparseable JSON surfaces here as :class:`MalformedToolInputError`.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any, Literal, cast

import anthropic
from anthropic import AsyncAnthropic, omit
from anthropic.types.beta import (
    BetaAssistantMessageParam,
    BetaContentBlock,
    BetaMessage,
    BetaMessageParam,
    BetaTextBlockParam,
    BetaThinkingConfigParam,
    BetaToolParam,
    BetaUserMessageParam,
)
from anthropic.types.beta.beta_content_block_param import BetaContentBlockParam

from terminal_agent.domain import (
    ContentBlock,
    Message,
    OpaqueBlock,
    RedactedThinkingBlock,
    StopReason,
    TextBlock,
    ThinkingBlock,
    ToolResultBlock,
    ToolSpec,
    ToolUseBlock,
    Usage,
)
from terminal_agent.llm.base import (
    Completion,
    CompletionRequest,
    DeltaHandler,
    MalformedToolInputError,
    ProviderError,
    TextDelta,
    ThinkingDelta,
)

PROVIDER_NAME = "anthropic"

Effort = Literal["low", "medium", "high", "xhigh", "max"]
ThinkingDisplay = Literal["summarized", "updates", "omitted"]

_FALLBACK_BETA = "server-side-fallback-2026-07-01"
_THINKING_UPDATES_BETA = "thinking-display-updates-2026-08-18"

_STOP_REASONS: dict[str, StopReason] = {
    "end_turn": StopReason.END_TURN,
    "stop_sequence": StopReason.END_TURN,
    "tool_use": StopReason.TOOL_USE,
    "max_tokens": StopReason.MAX_TOKENS,
    "model_context_window_exceeded": StopReason.MAX_TOKENS,
    "refusal": StopReason.REFUSAL,
    "pause_turn": StopReason.PAUSE,
}


@dataclass(frozen=True, slots=True)
class AnthropicOptions:
    model: str
    max_tokens: int = 64_000
    effort: Effort | None = "high"
    """``None`` leaves effort at the model's default."""
    thinking_display: ThinkingDisplay | None = "summarized"
    """``None`` omits the ``thinking`` parameter, for models without adaptive thinking."""
    refusal_fallback: bool = True
    """Opt in to the server-side fallback model when a request is declined by policy."""
    max_retries: int = 4
    timeout_seconds: float = 600.0


class AnthropicProvider:
    def __init__(self, options: AnthropicOptions, client: AsyncAnthropic | None = None) -> None:
        self._options = options
        self._client = client or AsyncAnthropic(
            max_retries=options.max_retries, timeout=options.timeout_seconds
        )

    @property
    def name(self) -> str:
        return PROVIDER_NAME

    @property
    def model(self) -> str:
        return self._options.model

    async def complete(
        self, request: CompletionRequest, on_delta: DeltaHandler | None = None
    ) -> Completion:
        opts = self._options
        betas = self._betas()
        try:
            async with self._client.beta.messages.stream(
                model=opts.model,
                max_tokens=opts.max_tokens,
                system=system_param(request.system),
                messages=messages_param(request.messages),
                tools=tools_param(request.tools) if request.tools else omit,
                thinking=self._thinking_param(),
                output_config={"effort": opts.effort} if opts.effort else omit,
                fallbacks="default" if opts.refusal_fallback else omit,
                cache_control={"type": "ephemeral"},
                betas=betas if betas else omit,
            ) as stream:
                async for event in stream:
                    if on_delta is None:
                        continue
                    if event.type == "text":
                        on_delta(TextDelta(event.text))
                    elif event.type == "thinking":
                        on_delta(ThinkingDelta(event.thinking))
                final = await stream.get_final_message()
        except anthropic.APIStatusError as exc:
            retryable = exc.status_code in (408, 409, 429) or exc.status_code >= 500
            raise ProviderError(
                f"Anthropic API error {exc.status_code}: {exc.message}", retryable=retryable
            ) from exc
        except anthropic.APIConnectionError as exc:
            raise ProviderError(
                f"Could not reach the Anthropic API: {exc}", retryable=True
            ) from exc
        except ValueError as exc:
            # The SDK raises ValueError from the stream iterator when a tool input is not
            # parseable JSON at all. API errors are not ValueErrors, so they are not masked.
            raise MalformedToolInputError(f"Model produced invalid tool input JSON: {exc}") from exc
        return completion_from_message(final)

    def _betas(self) -> list[str]:
        betas: list[str] = []
        if self._options.refusal_fallback:
            betas.append(_FALLBACK_BETA)
        if self._options.thinking_display == "updates":
            betas.append(_THINKING_UPDATES_BETA)
        return betas

    def _thinking_param(self) -> BetaThinkingConfigParam | anthropic.Omit:
        display = self._options.thinking_display
        if display is None:
            return omit
        return {"type": "adaptive", "display": display}


# --- domain -> wire -------------------------------------------------------------------


def system_param(system: str) -> list[BetaTextBlockParam]:
    return [{"type": "text", "text": system, "cache_control": {"type": "ephemeral"}}]


def tools_param(tools: Sequence[ToolSpec]) -> list[BetaToolParam]:
    return [
        {
            "name": t.name,
            "description": t.description,
            "input_schema": cast("Any", t.input_schema),
            "eager_input_streaming": True,
        }
        for t in tools
    ]


def messages_param(messages: Sequence[Message]) -> list[BetaMessageParam]:
    wire: list[BetaMessageParam] = []
    for message in messages:
        blocks = [p for b in message.content if (p := block_param(b)) is not None]
        if not blocks:
            continue
        if message.role == "user":
            wire.append(BetaUserMessageParam(role="user", content=blocks))
        else:
            wire.append(BetaAssistantMessageParam(role="assistant", content=blocks))
    return wire


def block_param(block: ContentBlock) -> BetaContentBlockParam | None:
    match block:
        case TextBlock(text=text):
            return {"type": "text", "text": text}
        case ThinkingBlock(thinking=thinking, signature=signature):
            return {"type": "thinking", "thinking": thinking, "signature": signature}
        case RedactedThinkingBlock(data=data):
            return {"type": "redacted_thinking", "data": data}
        case ToolUseBlock(id=id_, name=name, input=input_):
            return {"type": "tool_use", "id": id_, "name": name, "input": input_}
        case ToolResultBlock(tool_use_id=tool_use_id, content=content, is_error=is_error):
            return {
                "type": "tool_result",
                "tool_use_id": tool_use_id,
                "content": content,
                "is_error": is_error,
            }
        case OpaqueBlock(provider=provider, payload=payload):
            return cast("BetaContentBlockParam", payload) if provider == PROVIDER_NAME else None
    return None


# --- wire -> domain -------------------------------------------------------------------


def completion_from_message(message: BetaMessage) -> Completion:
    blocks = [_domain_block(b) for b in message.content]
    usage = message.usage
    stop_detail = None
    if message.stop_details is not None and message.stop_details.category:
        stop_detail = message.stop_details.category
    return Completion(
        message=Message(role="assistant", content=tuple(_apply_fallback_echo_rule(blocks))),
        stop_reason=_STOP_REASONS.get(message.stop_reason or "", StopReason.OTHER),
        usage=Usage(
            input_tokens=usage.input_tokens,
            output_tokens=usage.output_tokens,
            cache_read_tokens=usage.cache_read_input_tokens or 0,
            cache_write_tokens=usage.cache_creation_input_tokens or 0,
        ),
        model=message.model,
        stop_detail=stop_detail,
    )


def _domain_block(block: BetaContentBlock) -> ContentBlock:
    if block.type == "text":
        return TextBlock(text=block.text)
    if block.type == "thinking":
        return ThinkingBlock(thinking=block.thinking, signature=block.signature)
    if block.type == "redacted_thinking":
        return RedactedThinkingBlock(data=block.data)
    if block.type == "tool_use":
        # With eager input streaming the SDK's tolerant parser can hand back a non-dict.
        # Keep the call (it needs a tool_result) and let the registry reject the input.
        tool_input = block.input if isinstance(block.input, dict) else {"_invalid": block.input}
        return ToolUseBlock(id=block.id, name=block.name, input=tool_input)
    return OpaqueBlock(
        provider=PROVIDER_NAME,
        payload=block.model_dump(mode="json", by_alias=True, exclude_none=True),
    )


def _is_fallback(block: ContentBlock) -> bool:
    return isinstance(block, OpaqueBlock) and block.payload.get("type") == "fallback"


def _apply_fallback_echo_rule(blocks: list[ContentBlock]) -> list[ContentBlock]:
    """Drop partial output from a model that declined before a fallback took over.

    After a mid-output fallback the API requires that thinking, tool-use and other
    model-internal blocks *before* the last ``fallback`` block are not echoed back,
    while text and the fallback block itself stay in place. Applying the rule once,
    here, means the stored history is always safe to replay and the agent never runs
    a tool call from a model that was cut off.
    """
    last = max((i for i, b in enumerate(blocks) if _is_fallback(b)), default=None)
    if last is None:
        return blocks
    head = [b for b in blocks[:last] if isinstance(b, TextBlock) or _is_fallback(b)]
    return head + blocks[last:]
