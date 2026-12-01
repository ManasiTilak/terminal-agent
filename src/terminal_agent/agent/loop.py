"""The agent loop: ask the model, run the tools it asks for, repeat until it is done.

Invariants the loop maintains, because providers reject histories that break them:

1. The history is append-only, except for compaction, which replaces it wholesale.
2. Every ``tool_use`` in an assistant message gets exactly one ``tool_result`` in the
   very next message, even when the call is refused, invalid, truncated or interrupted.
3. The system prompt and tool list never change during a session.
"""

from __future__ import annotations

import asyncio
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Protocol

from terminal_agent.agent.events import (
    AssistantMessage,
    CompactionFinished,
    CompactionStarted,
    EventSink,
    Notice,
    ToolCallFinished,
    ToolCallStarted,
    TurnFinished,
    TurnResult,
    TurnStatus,
    UsageUpdated,
)
from terminal_agent.context import (
    CompactionError,
    CompactionPolicy,
    ContextBudget,
    compacted_history,
    summarize,
)
from terminal_agent.domain import Message, StopReason, ToolResultBlock, ToolUseBlock, Usage
from terminal_agent.llm import (
    Completion,
    CompletionRequest,
    MalformedToolInputError,
    Provider,
    ProviderError,
    StreamDelta,
)
from terminal_agent.llm.pricing import PriceBook, UsageTracker
from terminal_agent.permissions import PermissionGate
from terminal_agent.tools import ToolContext, ToolError, ToolRegistry
from terminal_agent.tools.registry import error_result, result_block


class Recorder(Protocol):
    """Receives every change to the history, for persistence."""

    def on_append(self, message: Message) -> None: ...
    def on_replace(self, messages: Sequence[Message], reason: str) -> None: ...
    def on_usage(self, model: str, usage: Usage, cost: float | None) -> None: ...


class NullRecorder:
    def on_append(self, message: Message) -> None:
        pass

    def on_replace(self, messages: Sequence[Message], reason: str) -> None:
        pass

    def on_usage(self, model: str, usage: Usage, cost: float | None) -> None:
        pass


@dataclass(frozen=True, slots=True)
class AgentLimits:
    max_steps_per_turn: int = 100
    """Model calls per user turn before the agent stops and hands back control."""
    max_malformed_retries: int = 2
    """Re-issues of a request whose tool-call JSON could not be parsed."""


INTERRUPTED_RESULT = "Interrupted by the user before this tool call finished."
TRUNCATED_RESULT = (
    "Not run: your output hit the token limit, so this tool call's input was cut off. "
    "Split the work into smaller steps, for example several smaller edits."
)
REFUSED_RESULT = "Not run: the response was stopped by a safety refusal."


class Agent:
    def __init__(
        self,
        *,
        provider: Provider,
        system_prompt: str,
        registry: ToolRegistry,
        gate: PermissionGate,
        tool_context: ToolContext,
        sink: EventSink,
        prices: PriceBook | None = None,
        compaction: CompactionPolicy | None = None,
        recorder: Recorder | None = None,
        history: Sequence[Message] = (),
        limits: AgentLimits | None = None,
    ) -> None:
        self.provider = provider
        self.system_prompt = system_prompt
        self.gate = gate
        self.usage = UsageTracker(prices or PriceBook())
        self._registry = registry
        self._tool_specs = registry.specs()  # frozen for the session
        self._tool_context = tool_context
        self._sink = sink
        self._compaction = compaction or CompactionPolicy()
        self._recorder = recorder or NullRecorder()
        self._history: list[Message] = list(history)
        self._limits = limits or AgentLimits()
        self._budget = ContextBudget()

    @property
    def history(self) -> tuple[Message, ...]:
        return tuple(self._history)

    @property
    def estimated_context_tokens(self) -> int:
        return self._budget.estimate(self._history)

    async def run_turn(self, prompt: str) -> TurnResult:
        """Run one user turn to completion. Cancelling the task interrupts it and
        leaves the history valid for the next turn."""
        usage_before, cost_before = self.usage.usage, self.usage.cost
        steps = 0
        last_text = ""

        def finish(status: TurnStatus, error: str | None = None) -> TurnResult:
            result = TurnResult(
                status=status,
                text=last_text,
                steps=steps,
                usage=_difference(self.usage.usage, usage_before),
                cost=_cost_difference(self.usage.cost, cost_before),
                error=error,
            )
            self._sink.emit(TurnFinished(result))
            return result

        try:
            await self._maybe_compact()
            self._append(Message.user_text(prompt))
            while steps < self._limits.max_steps_per_turn:
                steps += 1
                if steps > 1:
                    await self._maybe_compact()
                try:
                    completion = await self._complete()
                except ProviderError as exc:
                    self._sink.emit(Notice("error", str(exc)))
                    return finish(TurnStatus.ERROR, str(exc))

                message = completion.message
                self._append(message)
                self._account(completion)
                self._sink.emit(AssistantMessage(message))
                if message.text:
                    last_text = message.text
                calls = message.tool_uses

                if completion.stop_reason is StopReason.REFUSAL:
                    self._answer_unrun(calls, REFUSED_RESULT)
                    detail = f" ({completion.stop_detail})" if completion.stop_detail else ""
                    self._sink.emit(Notice("warning", f"The model declined the request{detail}."))
                    return finish(TurnStatus.REFUSED)
                if completion.stop_reason is StopReason.MAX_TOKENS:
                    if not calls:
                        self._sink.emit(Notice("warning", "The reply hit the output limit."))
                        return finish(TurnStatus.TRUNCATED)
                    self._answer_unrun(calls, TRUNCATED_RESULT)
                    continue
                if calls:
                    await self._run_tools(calls)
                    continue
                if completion.stop_reason is StopReason.PAUSE:
                    continue
                return finish(TurnStatus.COMPLETED)

            self._sink.emit(
                Notice("warning", f"Stopped after {steps} model calls; say 'continue' to go on.")
            )
            return finish(TurnStatus.STEP_LIMIT)
        except asyncio.CancelledError:
            finish(TurnStatus.INTERRUPTED)
            raise

    async def compact(self) -> bool:
        """Summarise the history now. Returns whether the history was replaced."""
        if len(self._history) < 2 or _awaiting_tool_results(self._history):
            return False
        before = self.estimated_context_tokens
        self._sink.emit(CompactionStarted(before))
        try:
            summary = await summarize(
                self.provider, self.system_prompt, self._history, self._tool_specs
            )
        except CompactionError as exc:
            self._sink.emit(Notice("warning", f"Could not compact the conversation: {exc}"))
            return False
        self._account(summary.completion, observe=False)
        self._history = compacted_history(summary.text)
        self._recorder.on_replace(self._history, "compaction")
        self._budget.reset()
        self._sink.emit(CompactionFinished(before, self.estimated_context_tokens))
        return True

    # --- internals --------------------------------------------------------------------

    async def _maybe_compact(self) -> None:
        if self._compaction.should_compact(self.estimated_context_tokens):
            await self.compact()

    async def _complete(self) -> Completion:
        request = CompletionRequest(self.system_prompt, tuple(self._history), self._tool_specs)
        attempts = self._limits.max_malformed_retries + 1
        for attempt in range(1, attempts + 1):
            try:
                return await self.provider.complete(request, self._forward_delta)
            except MalformedToolInputError:
                if attempt == attempts:
                    raise
                self._sink.emit(
                    Notice("warning", "The model produced invalid tool input; retrying.")
                )
        raise AssertionError("unreachable")

    def _forward_delta(self, delta: StreamDelta) -> None:
        self._sink.emit(delta)

    async def _run_tools(self, calls: Sequence[ToolUseBlock]) -> None:
        # Sequential on purpose: approval prompts must appear one at a time, in order.
        results: list[ToolResultBlock] = []
        try:
            for call in calls:
                results.append(await self._run_tool(call))
        except asyncio.CancelledError:
            results.extend(error_result(c, INTERRUPTED_RESULT) for c in calls[len(results) :])
            self._append(Message(role="user", content=tuple(results)))
            raise
        self._append(Message(role="user", content=tuple(results)))

    async def _run_tool(self, call: ToolUseBlock) -> ToolResultBlock:
        try:
            prepared = self._registry.prepare(call)
        except ToolError as exc:
            self._sink.emit(ToolCallStarted(call, call.name))
            result = error_result(call, str(exc))
            self._sink.emit(ToolCallFinished(call, result))
            return result

        self._sink.emit(ToolCallStarted(call, prepared.assessment.summary))
        auth = await self.gate.authorize(call.name, prepared.assessment)
        if not auth.allowed:
            result = error_result(call, auth.message)
            self._sink.emit(ToolCallFinished(call, result, denied=True))
            return result

        output = await self._registry.run(prepared, self._tool_context)
        result = result_block(call, output)
        self._sink.emit(ToolCallFinished(call, result, display=output.display))
        return result

    def _answer_unrun(self, calls: Sequence[ToolUseBlock], reason: str) -> None:
        if calls:
            self._append(
                Message(role="user", content=tuple(error_result(c, reason) for c in calls))
            )

    def _append(self, message: Message) -> None:
        self._history.append(message)
        self._recorder.on_append(message)

    def _account(self, completion: Completion, *, observe: bool = True) -> None:
        usage = completion.usage
        call_cost = self.usage.record(completion.model, usage)
        self._recorder.on_usage(completion.model, usage, call_cost)
        if observe:
            if usage.context_tokens > 0:
                # The prompt plus the reply now sitting at the end of the history.
                known = usage.context_tokens + usage.output_tokens
                self._budget.observe(known, len(self._history))
            else:
                self._budget.reset()  # provider reported nothing; fall back to estimates
        self._sink.emit(
            UsageUpdated(completion.model, usage, call_cost, self.usage.usage, self.usage.cost)
        )


def _awaiting_tool_results(history: Sequence[Message]) -> bool:
    last = history[-1]
    return last.role == "assistant" and bool(last.tool_uses)


def _difference(after: Usage, before: Usage) -> Usage:
    return Usage(
        input_tokens=after.input_tokens - before.input_tokens,
        output_tokens=after.output_tokens - before.output_tokens,
        cache_read_tokens=after.cache_read_tokens - before.cache_read_tokens,
        cache_write_tokens=after.cache_write_tokens - before.cache_write_tokens,
    )


def _cost_difference(after: float | None, before: float | None) -> float | None:
    if after is None or before is None:
        return None
    return after - before
