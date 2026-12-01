"""Adapter tests against the real SDKs, with HTTP replaced by a mock transport.

These exercise the full path: request building, SSE streaming, the SDKs' own stream
accumulation and our conversion back to domain types, without any network access.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from typing import Any

import httpx2
import pytest
from anthropic import AsyncAnthropic, DefaultAsyncHttpxClient
from openai import AsyncOpenAI
from openai import DefaultAsyncHttpxClient as OpenAIHttpClient

from terminal_agent.domain import (
    Message,
    OpaqueBlock,
    StopReason,
    TextBlock,
    ThinkingBlock,
    ToolResultBlock,
    ToolSpec,
    ToolUseBlock,
)
from terminal_agent.llm import (
    CompletionRequest,
    MalformedToolInputError,
    ProviderError,
    StreamDelta,
    TextDelta,
    ThinkingDelta,
)
from terminal_agent.llm.anthropic import (
    AnthropicOptions,
    AnthropicProvider,
    messages_param,
)
from terminal_agent.llm.openai_compat import OpenAICompatProvider, OpenAIOptions
from terminal_agent.llm.openai_compat import messages_param as openai_messages

TOOLS = [ToolSpec(name="read_file", description="Read", input_schema={"type": "object"})]


def sse(events: list[dict[str, Any]], *, named: bool = True) -> bytes:
    lines = []
    for event in events:
        if named:
            lines.append(f"event: {event['type']}")
        lines.append(f"data: {json.dumps(event)}")
        lines.append("")
    return ("\n".join(lines) + "\n").encode()


class Recorder:
    def __init__(self, body: bytes, status: int = 200) -> None:
        self.body = body
        self.status = status
        self.requests: list[httpx2.Request] = []

    def __call__(self, request: httpx2.Request) -> httpx2.Response:
        self.requests.append(request)
        if self.status != 200:
            return httpx2.Response(self.status, json={"error": {"message": "boom"}})
        return httpx2.Response(
            200, content=self.body, headers={"content-type": "text/event-stream"}
        )

    @property
    def json(self) -> dict[str, Any]:
        body: dict[str, Any] = json.loads(self.requests[-1].content)
        return body


def anthropic_provider(
    handler: Callable[[httpx2.Request], httpx2.Response], **opts: Any
) -> AnthropicProvider:
    client = AsyncAnthropic(
        api_key="test",
        max_retries=0,
        http_client=DefaultAsyncHttpxClient(transport=httpx2.MockTransport(handler)),
    )
    return AnthropicProvider(AnthropicOptions(model="claude-opus-5-5", **opts), client)


def message_start(**usage: int) -> dict[str, Any]:
    return {
        "type": "message_start",
        "message": {
            "id": "msg_1",
            "type": "message",
            "role": "assistant",
            "model": "claude-opus-5-5",
            "content": [],
            "stop_reason": None,
            "stop_sequence": None,
            "usage": {"input_tokens": 10, "output_tokens": 1, **usage},
        },
    }


def block(
    index: int, content_block: dict[str, Any], *deltas: dict[str, Any]
) -> list[dict[str, Any]]:
    return [
        {"type": "content_block_start", "index": index, "content_block": content_block},
        *({"type": "content_block_delta", "index": index, "delta": d} for d in deltas),
        {"type": "content_block_stop", "index": index},
    ]


def finish(stop_reason: str, output_tokens: int = 42) -> list[dict[str, Any]]:
    return [
        {
            "type": "message_delta",
            "delta": {"stop_reason": stop_reason, "stop_sequence": None},
            "usage": {"output_tokens": output_tokens},
        },
        {"type": "message_stop"},
    ]


TOOL_TURN = [
    message_start(cache_read_input_tokens=500, cache_creation_input_tokens=20),
    *block(
        0,
        {"type": "thinking", "thinking": "", "signature": ""},
        {"type": "thinking_delta", "thinking": "Let me look."},
        {"type": "signature_delta", "signature": "sig-abc"},
    ),
    *block(1, {"type": "text", "text": ""}, {"type": "text_delta", "text": "Reading it."}),
    *block(
        2,
        {"type": "tool_use", "id": "toolu_1", "name": "read_file", "input": {}},
        {"type": "input_json_delta", "partial_json": '{"path": '},
        {"type": "input_json_delta", "partial_json": '"a.py"}'},
    ),
    *finish("tool_use"),
]


async def test_anthropic_streams_and_converts_a_tool_turn() -> None:
    recorder = Recorder(sse(TOOL_TURN))
    provider = anthropic_provider(recorder)
    deltas: list[StreamDelta] = []
    request = CompletionRequest("SYSTEM", [Message.user_text("hi")], TOOLS)
    result = await provider.complete(request, deltas.append)

    assert deltas == [ThinkingDelta("Let me look."), TextDelta("Reading it.")]
    assert result.stop_reason is StopReason.TOOL_USE
    assert result.message.content == (
        ThinkingBlock(thinking="Let me look.", signature="sig-abc"),
        TextBlock(text="Reading it."),
        ToolUseBlock(id="toolu_1", name="read_file", input={"path": "a.py"}),
    )
    assert result.usage.input_tokens == 10
    assert result.usage.cache_read_tokens == 500
    assert result.usage.cache_write_tokens == 20
    assert result.usage.output_tokens == 42
    assert result.usage.context_tokens == 530


async def test_anthropic_request_shape() -> None:
    recorder = Recorder(sse([message_start(), *finish("end_turn")]))
    provider = anthropic_provider(recorder, effort="xhigh", thinking_display="updates")
    await provider.complete(CompletionRequest("SYSTEM", [Message.user_text("hi")], TOOLS))

    body = recorder.json
    headers = recorder.requests[-1].headers
    assert body["model"] == "claude-opus-5-5"
    assert body["stream"] is True
    assert body["system"] == [
        {"type": "text", "text": "SYSTEM", "cache_control": {"type": "ephemeral"}}
    ]
    assert body["cache_control"] == {"type": "ephemeral"}
    assert body["thinking"] == {"type": "adaptive", "display": "updates"}
    assert body["output_config"] == {"effort": "xhigh"}
    assert body["fallbacks"] == "default"
    assert body["tools"][0]["eager_input_streaming"] is True
    assert "server-side-fallback-2026-07-01" in headers["anthropic-beta"]
    assert "thinking-display-updates-2026-08-18" in headers["anthropic-beta"]


async def test_anthropic_optional_parameters_can_be_omitted() -> None:
    recorder = Recorder(sse([message_start(), *finish("end_turn")]))
    provider = anthropic_provider(
        recorder, effort=None, thinking_display=None, refusal_fallback=False
    )
    await provider.complete(CompletionRequest("S", [Message.user_text("hi")], []))
    body = recorder.json
    for key in ("thinking", "output_config", "fallbacks", "tools"):
        assert key not in body
    assert "anthropic-beta" not in recorder.requests[-1].headers


async def test_anthropic_refusal_after_fallback_drops_pre_boundary_blocks() -> None:
    events = [
        message_start(),
        *block(0, {"type": "text", "text": ""}, {"type": "text_delta", "text": "Partial. "}),
        *block(1, {"type": "tool_use", "id": "toolu_x", "name": "read_file", "input": {}},
               {"type": "input_json_delta", "partial_json": '{"path": "x"}'}),
        *block(2, {"type": "fallback", "from": {"model": "claude-opus-5-5"},
                   "to": {"model": "claude-opus-4-8"}}),
        *block(3, {"type": "text", "text": ""}, {"type": "text_delta", "text": "Done."}),
        *finish("end_turn"),
    ]  # fmt: skip
    provider = anthropic_provider(Recorder(sse(events)))
    result = await provider.complete(CompletionRequest("S", [Message.user_text("hi")], TOOLS))
    kinds = [b.type for b in result.message.content]
    assert kinds == ["text", "opaque", "text"]  # the cut-off tool call is gone
    fallback = result.message.content[1]
    assert isinstance(fallback, OpaqueBlock)
    assert fallback.payload["type"] == "fallback"
    assert fallback.payload["from"] == {"model": "claude-opus-5-5"}
    # and it is echoed back verbatim on the next request
    wire = messages_param([result.message])
    assert wire[0]["content"][1] == fallback.payload  # type: ignore[index]


async def test_anthropic_refusal_stop_reason() -> None:
    events = [message_start(), *finish("refusal", 0)]
    provider = anthropic_provider(Recorder(sse(events)))
    result = await provider.complete(CompletionRequest("S", [Message.user_text("x")], []))
    assert result.stop_reason is StopReason.REFUSAL


async def test_anthropic_http_errors_become_provider_errors() -> None:
    provider = anthropic_provider(Recorder(b"", status=429))
    with pytest.raises(ProviderError) as info:
        await provider.complete(CompletionRequest("S", [Message.user_text("x")], []))
    assert info.value.retryable
    provider = anthropic_provider(Recorder(b"", status=400))
    with pytest.raises(ProviderError) as info:
        await provider.complete(CompletionRequest("S", [Message.user_text("x")], []))
    assert not info.value.retryable


async def test_anthropic_unparseable_tool_json_is_malformed_input() -> None:
    events = [
        message_start(),
        *block(0, {"type": "tool_use", "id": "toolu_1", "name": "read_file", "input": {}},
               {"type": "input_json_delta", "partial_json": "this is { not json"}),
        *finish("tool_use"),
    ]  # fmt: skip
    provider = anthropic_provider(Recorder(sse(events)))
    with pytest.raises(MalformedToolInputError):
        await provider.complete(CompletionRequest("S", [Message.user_text("x")], TOOLS))


def test_anthropic_history_conversion_keeps_order_and_drops_foreign_blocks() -> None:
    history = [
        Message.user_text("q"),
        Message(
            role="assistant",
            content=(
                ThinkingBlock(thinking="t", signature="s"),
                ToolUseBlock(id="1", name="read_file", input={"path": "a"}),
                OpaqueBlock(provider="other", payload={"x": 1}),
            ),
        ),
        Message(role="user", content=(ToolResultBlock(tool_use_id="1", content="ok"),)),
    ]
    wire = messages_param(history)
    assert [m["role"] for m in wire] == ["user", "assistant", "user"]
    assert wire[1]["content"] == [
        {"type": "thinking", "thinking": "t", "signature": "s"},
        {"type": "tool_use", "id": "1", "name": "read_file", "input": {"path": "a"}},
    ]
    assert wire[2]["content"] == [
        {"type": "tool_result", "tool_use_id": "1", "content": "ok", "is_error": False}
    ]


# --- OpenAI-compatible ------------------------------------------------------------------


def openai_provider(handler: Callable[[httpx2.Request], httpx2.Response]) -> OpenAICompatProvider:
    client = AsyncOpenAI(
        api_key="test",
        base_url="http://llm.test/v1",
        max_retries=0,
        http_client=OpenAIHttpClient(transport=httpx2.MockTransport(handler)),
    )
    return OpenAICompatProvider(OpenAIOptions(model="local-model"), client)


def chunk(
    delta: dict[str, Any] | None = None,
    finish: str | None = None,
    usage: dict[str, Any] | None = None,
) -> dict[str, Any]:
    choices = [] if delta is None else [{"index": 0, "delta": delta, "finish_reason": finish}]
    data: dict[str, Any] = {
        "id": "c1", "object": "chat.completion.chunk", "created": 0, "model": "local-model",
        "choices": choices,
    }  # fmt: skip
    if usage is not None:
        data["usage"] = usage
    return data


def openai_sse(chunks: list[dict[str, Any]]) -> bytes:
    body = "".join(f"data: {json.dumps(c)}\n\n" for c in chunks) + "data: [DONE]\n\n"
    return body.encode()


async def test_openai_streams_text_and_tool_calls() -> None:
    chunks = [
        chunk({"role": "assistant", "content": "Let me "}),
        chunk({"content": "check."}),
        chunk({"tool_calls": [{"index": 0, "id": "call_1", "type": "function",
                               "function": {"name": "read_file", "arguments": '{"pa'}}]}),
        chunk({"tool_calls": [{"index": 0, "function": {"arguments": 'th": "a.py"}'}}]}),
        chunk({}, finish="tool_calls"),
        chunk(usage={"prompt_tokens": 120, "completion_tokens": 30, "total_tokens": 150,
                     "prompt_tokens_details": {"cached_tokens": 100}}),
    ]  # fmt: skip
    recorder = Recorder(openai_sse(chunks))
    deltas: list[StreamDelta] = []
    result = await openai_provider(recorder).complete(
        CompletionRequest("SYSTEM", [Message.user_text("hi")], TOOLS), deltas.append
    )
    assert deltas == [TextDelta("Let me "), TextDelta("check.")]
    assert result.stop_reason is StopReason.TOOL_USE
    assert result.message.content == (
        TextBlock(text="Let me check."),
        ToolUseBlock(id="call_1", name="read_file", input={"path": "a.py"}),
    )
    assert result.usage.input_tokens == 20
    assert result.usage.cache_read_tokens == 100
    body = recorder.json
    assert body["messages"][0] == {"role": "system", "content": "SYSTEM"}
    assert body["tools"][0]["function"]["name"] == "read_file"
    assert body["stream_options"] == {"include_usage": True}


async def test_openai_invalid_arguments_are_malformed_input() -> None:
    chunks = [
        chunk({"tool_calls": [{"index": 0, "id": "c", "type": "function",
                               "function": {"name": "read_file", "arguments": "{oops"}}]}),
        chunk({}, finish="tool_calls"),
    ]  # fmt: skip
    with pytest.raises(MalformedToolInputError):
        await openai_provider(Recorder(openai_sse(chunks))).complete(
            CompletionRequest("S", [Message.user_text("x")], TOOLS)
        )


def test_openai_history_conversion() -> None:
    history = [
        Message.user_text("q"),
        Message(
            role="assistant",
            content=(
                ThinkingBlock(thinking="private", signature="s"),
                TextBlock(text="Looking."),
                ToolUseBlock(id="1", name="read_file", input={"path": "a"}),
            ),
        ),
        Message(
            role="user",
            content=(ToolResultBlock(tool_use_id="1", content="nope", is_error=True),),
        ),
    ]
    wire = openai_messages("S", history)
    assert wire[2] == {
        "role": "assistant",
        "content": "Looking.",
        "tool_calls": [
            {
                "id": "1",
                "type": "function",
                "function": {"name": "read_file", "arguments": '{"path": "a"}'},
            }
        ],
    }
    assert wire[3] == {"role": "tool", "tool_call_id": "1", "content": "Error: nope"}
    assert "private" not in json.dumps(wire)
