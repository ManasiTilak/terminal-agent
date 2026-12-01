"""Adapter for OpenAI-compatible Chat Completions APIs (OpenAI, OpenRouter, Ollama, vLLM).

The Chat Completions format has no thinking blocks and models tool results as
separate ``tool`` messages, so the mapping is lossy in one direction: thinking and
provider-opaque blocks recorded by another provider are dropped from requests.
"""

from __future__ import annotations

import json
from collections.abc import Sequence
from dataclasses import dataclass, field

import openai
from openai import AsyncOpenAI, omit
from openai.types.chat import (
    ChatCompletionFunctionToolParam,
    ChatCompletionMessageFunctionToolCallParam,
    ChatCompletionMessageParam,
)
from openai.types.completion_usage import CompletionUsage

from terminal_agent.domain import (
    ContentBlock,
    Message,
    StopReason,
    TextBlock,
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
)

PROVIDER_NAME = "openai"

_STOP_REASONS: dict[str, StopReason] = {
    "stop": StopReason.END_TURN,
    "tool_calls": StopReason.TOOL_USE,
    "function_call": StopReason.TOOL_USE,
    "length": StopReason.MAX_TOKENS,
    "content_filter": StopReason.REFUSAL,
}


@dataclass(frozen=True, slots=True)
class OpenAIOptions:
    model: str
    base_url: str | None = None
    api_key: str | None = None
    max_tokens: int | None = None
    """``None`` lets the server pick; many local servers reject large explicit values."""
    max_retries: int = 4
    timeout_seconds: float = 600.0


@dataclass
class _PartialToolCall:
    id: str = ""
    name: str = ""
    arguments: list[str] = field(default_factory=list)


class OpenAICompatProvider:
    def __init__(self, options: OpenAIOptions, client: AsyncOpenAI | None = None) -> None:
        self._options = options
        self._client = client or AsyncOpenAI(
            base_url=options.base_url,
            # Local servers such as Ollama ignore the key, but the SDK insists on one.
            api_key=options.api_key or "not-set",
            max_retries=options.max_retries,
            timeout=options.timeout_seconds,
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
        text_parts: list[str] = []
        calls: dict[int, _PartialToolCall] = {}
        finish_reason: str | None = None
        usage: CompletionUsage | None = None
        served_model = self._options.model
        try:
            stream = await self._client.chat.completions.create(
                model=self._options.model,
                messages=messages_param(request.system, request.messages),
                tools=tools_param(request.tools) if request.tools else omit,
                max_completion_tokens=self._options.max_tokens or omit,
                stream=True,
                stream_options={"include_usage": True},
            )
            async for chunk in stream:
                served_model = chunk.model or served_model
                if chunk.usage is not None:
                    usage = chunk.usage
                for choice in chunk.choices:
                    delta = choice.delta
                    if delta.content:
                        text_parts.append(delta.content)
                        if on_delta is not None:
                            on_delta(TextDelta(delta.content))
                    for tc in delta.tool_calls or ():
                        partial = calls.setdefault(tc.index, _PartialToolCall())
                        partial.id = tc.id or partial.id
                        if tc.function is not None:
                            partial.name = tc.function.name or partial.name
                            partial.arguments.append(tc.function.arguments or "")
                    finish_reason = choice.finish_reason or finish_reason
        except openai.APIStatusError as exc:
            retryable = exc.status_code in (408, 409, 429) or exc.status_code >= 500
            raise ProviderError(
                f"OpenAI-compatible API error {exc.status_code}: {exc.message}",
                retryable=retryable,
            ) from exc
        except openai.APIConnectionError as exc:
            raise ProviderError(f"Could not reach {self._describe_endpoint()}: {exc}") from exc

        content: list[ContentBlock] = []
        if text_parts:
            content.append(TextBlock(text="".join(text_parts)))
        content.extend(_finish_tool_call(i, calls[i]) for i in sorted(calls))
        stop = _STOP_REASONS.get(finish_reason or "", StopReason.OTHER)
        if calls and stop is StopReason.END_TURN:
            stop = StopReason.TOOL_USE  # some local servers report "stop" alongside tool calls
        return Completion(
            message=Message(role="assistant", content=tuple(content)),
            stop_reason=stop,
            usage=_usage(usage),
            model=served_model,
        )

    def _describe_endpoint(self) -> str:
        return self._options.base_url or "the OpenAI API"


def _finish_tool_call(index: int, partial: _PartialToolCall) -> ToolUseBlock:
    raw = "".join(partial.arguments) or "{}"
    try:
        arguments = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise MalformedToolInputError(
            f"Tool call {partial.name!r} has invalid JSON arguments: {exc}"
        ) from exc
    if not isinstance(arguments, dict):
        arguments = {"_invalid": arguments}
    return ToolUseBlock(id=partial.id or f"call_{index}", name=partial.name, input=arguments)


def _usage(usage: CompletionUsage | None) -> Usage:
    if usage is None:
        return Usage()
    details = usage.prompt_tokens_details
    cached = (details.cached_tokens or 0) if details is not None else 0
    return Usage(
        input_tokens=usage.prompt_tokens - cached,
        output_tokens=usage.completion_tokens,
        cache_read_tokens=cached,
    )


def tools_param(tools: Sequence[ToolSpec]) -> list[ChatCompletionFunctionToolParam]:
    return [
        {
            "type": "function",
            "function": {
                "name": t.name,
                "description": t.description,
                "parameters": t.input_schema,
            },
        }
        for t in tools
    ]


def messages_param(system: str, messages: Sequence[Message]) -> list[ChatCompletionMessageParam]:
    wire: list[ChatCompletionMessageParam] = [{"role": "system", "content": system}]
    for message in messages:
        if message.role == "assistant":
            wire.extend(_assistant_param(message))
        else:
            wire.extend(_user_params(message))
    return wire


def _assistant_param(message: Message) -> list[ChatCompletionMessageParam]:
    calls: list[ChatCompletionMessageFunctionToolCallParam] = [
        {
            "id": use.id,
            "type": "function",
            "function": {"name": use.name, "arguments": json.dumps(use.input)},
        }
        for use in message.tool_uses
    ]
    text = message.text
    if not text and not calls:
        return []
    if calls:
        return [{"role": "assistant", "content": text or None, "tool_calls": calls}]
    return [{"role": "assistant", "content": text}]


def _user_params(message: Message) -> list[ChatCompletionMessageParam]:
    """Tool results become ``tool`` messages, which must directly follow the call."""
    wire: list[ChatCompletionMessageParam] = []
    text_parts: list[str] = []
    for block in message.content:
        if isinstance(block, ToolResultBlock):
            body = f"Error: {block.content}" if block.is_error else block.content
            wire.append({"role": "tool", "tool_call_id": block.tool_use_id, "content": body})
        elif isinstance(block, TextBlock):
            text_parts.append(block.text)
    if text_parts:
        wire.append({"role": "user", "content": "\n\n".join(text_parts)})
    return wire
