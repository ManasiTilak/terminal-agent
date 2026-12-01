"""Keeping long sessions inside a token budget by summarising them.

Strategy: *simple compaction*. When the prompt grows past a threshold, ask the model
for a summary and replace the whole history with one user message holding it. Nothing
from the old transcript is replayed afterwards, in particular no thinking blocks,
which Anthropic binds to the exact history that produced them. Keeping a verbatim
"tail" of recent turns looks attractive but breaks that binding.

The summary request reuses the session's system prompt and tool list unchanged and
appends one user message, so it hits the prompt cache and leaves earlier thinking
blocks valid. Compaction only ever runs at a turn boundary or right after tool results
were appended, never while a tool call is waiting for its result.
"""

from __future__ import annotations

import json
from collections.abc import Sequence
from dataclasses import dataclass

from terminal_agent.domain import Message, TextBlock, ToolSpec
from terminal_agent.llm import Completion, CompletionRequest, Provider, ProviderError

SUMMARY_REQUEST = """\
Context is running out, so this conversation is about to be replaced by your summary. \
Do not call any tools. Write a summary that lets you continue the work with no other \
context. Include:

1. The user's goals and every explicit instruction or constraint they gave, close to \
verbatim.
2. What has been done so far, and what is in progress right now.
3. Files read, created or changed, with the details that matter (function names, \
decisions, line-level specifics you will need).
4. Commands run and their outcomes, especially test and build results.
5. Errors hit and how they were resolved, or that they are still open.
6. The exact next steps.

Be specific and complete rather than short. Reply with the summary only."""

SUMMARY_PREAMBLE = (
    "[This session was compacted to save context. Summary of everything before this point:]"
)


class CompactionError(Exception):
    pass


@dataclass(frozen=True, slots=True)
class CompactionPolicy:
    compact_at_tokens: int = 150_000
    """Summarise once the prompt is estimated to exceed this many tokens."""

    def should_compact(self, estimated_tokens: int) -> bool:
        return estimated_tokens >= self.compact_at_tokens


def estimate_tokens(messages: Sequence[Message]) -> int:
    """A deliberately rough estimate (about four characters per token).

    It is only used for messages appended since the last model call; the exact count
    for everything before comes from the provider's reported usage.
    """
    chars = sum(len(json.dumps(m.model_dump(mode="json"))) for m in messages)
    return chars // 4


class ContextBudget:
    """Tracks how big the next prompt will be, without a tokenizer."""

    def __init__(self) -> None:
        self._known_tokens = 0
        self._known_messages = 0

    def observe(self, context_tokens: int, message_count: int) -> None:
        """Record the provider-reported prompt size for the first ``message_count``
        messages of the history."""
        self._known_tokens = context_tokens
        self._known_messages = message_count

    def reset(self) -> None:
        self._known_tokens = 0
        self._known_messages = 0

    def estimate(self, messages: Sequence[Message]) -> int:
        if self._known_messages > len(messages):  # history was replaced since
            return estimate_tokens(messages)
        return self._known_tokens + estimate_tokens(messages[self._known_messages :])


@dataclass(frozen=True, slots=True)
class Summary:
    text: str
    completion: Completion
    """The raw summary call, so the caller can account for its token use."""


async def summarize(
    provider: Provider, system: str, messages: Sequence[Message], tools: Sequence[ToolSpec]
) -> Summary:
    request = CompletionRequest(
        system=system,
        messages=[*messages, Message.user_text(SUMMARY_REQUEST)],
        tools=tools,
    )
    try:
        completion = await provider.complete(request)
    except ProviderError as exc:
        raise CompactionError(f"summary request failed: {exc}") from exc
    text = completion.message.text.strip()
    if not text:
        raise CompactionError("the model returned an empty summary")
    return Summary(text, completion)


def compacted_history(summary: str) -> list[Message]:
    return [Message(role="user", content=(TextBlock(text=f"{SUMMARY_PREAMBLE}\n\n{summary}"),))]
