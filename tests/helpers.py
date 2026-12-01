"""Builders shared by the tests."""

from __future__ import annotations

import itertools
from typing import Any

from terminal_agent.domain import (
    ContentBlock,
    Message,
    StopReason,
    TextBlock,
    ToolUseBlock,
    Usage,
)
from terminal_agent.llm import Completion

_ids = itertools.count(1)


def call(name: str, **args: Any) -> ToolUseBlock:
    return ToolUseBlock(id=f"toolu_{next(_ids)}", name=name, input=args)


def completion(
    *blocks: ContentBlock | str,
    stop: StopReason | None = None,
    usage: Usage | None = None,
    model: str = "claude-opus-5-5",
) -> Completion:
    content = tuple(TextBlock(text=b) if isinstance(b, str) else b for b in blocks)
    message = Message(role="assistant", content=content)
    if stop is None:
        stop = StopReason.TOOL_USE if message.tool_uses else StopReason.END_TURN
    return Completion(
        message=message,
        stop_reason=stop,
        usage=usage or Usage(input_tokens=100, output_tokens=20),
        model=model,
    )
