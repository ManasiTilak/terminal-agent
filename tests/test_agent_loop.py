from __future__ import annotations

import asyncio
from collections.abc import Sequence

import pytest

from terminal_agent.agent import (
    Agent,
    AgentLimits,
    CollectingSink,
    CompactionFinished,
    Notice,
    ToolCallFinished,
    TurnFinished,
    TurnStatus,
)
from terminal_agent.context import CompactionPolicy
from terminal_agent.context.compaction import SUMMARY_PREAMBLE, SUMMARY_REQUEST
from terminal_agent.domain import Message, StopReason, ToolResultBlock, Usage
from terminal_agent.llm import MalformedToolInputError, ProviderError
from terminal_agent.llm.scripted import ScriptedProvider, ScriptStep
from terminal_agent.permissions import (
    Answer,
    ApprovalResponse,
    PermissionGate,
    PermissionMode,
    ScriptedApprover,
)
from terminal_agent.tools import ToolContext, ToolRegistry, builtin_tools
from tests.helpers import call, completion


class ListRecorder:
    def __init__(self) -> None:
        self.appended: list[Message] = []
        self.replaced: list[tuple[list[Message], str]] = []
        self.usage: list[tuple[str, Usage, float | None]] = []

    def on_append(self, message: Message) -> None:
        self.appended.append(message)

    def on_replace(self, messages: Sequence[Message], reason: str) -> None:
        self.replaced.append((list(messages), reason))

    def on_usage(self, model: str, usage: Usage, cost: float | None) -> None:
        self.usage.append((model, usage, cost))


def make_agent(
    ctx: ToolContext,
    steps: list[ScriptStep],
    *,
    mode: PermissionMode = PermissionMode.FULL_AUTO,
    answers: list[ApprovalResponse] | None = None,
    compact_at: int = 1_000_000,
    limits: AgentLimits | None = None,
) -> tuple[Agent, ScriptedProvider, CollectingSink, ListRecorder]:
    provider = ScriptedProvider(steps, model="claude-opus-5-5")
    sink = CollectingSink()
    recorder = ListRecorder()
    agent = Agent(
        provider=provider,
        system_prompt="SYSTEM",
        registry=ToolRegistry(builtin_tools()),
        gate=PermissionGate(mode, ScriptedApprover(answers or [])),
        tool_context=ctx,
        sink=sink,
        compaction=CompactionPolicy(compact_at),
        recorder=recorder,
        limits=limits,
    )
    return agent, provider, sink, recorder


def assert_valid_history(history: Sequence[Message]) -> None:
    """Every tool_use is answered by exactly one tool_result in the next message."""
    for i, message in enumerate(history):
        uses = {u.id for u in message.tool_uses}
        if not uses:
            continue
        assert i + 1 < len(history), "tool calls left unanswered at the end"
        answered = {b.tool_use_id for b in history[i + 1].content if isinstance(b, ToolResultBlock)}
        assert answered == uses


async def test_tool_round_trip(ctx: ToolContext) -> None:
    (ctx.workspace.root / "a.py").write_text("print('hi')\n")
    steps: list[ScriptStep] = [
        completion("Reading.", call("read_file", path="a.py")),
        completion("It prints hi."),
    ]
    agent, provider, sink, recorder = make_agent(ctx, steps)
    result = await agent.run_turn("What does a.py do?")

    assert result.status is TurnStatus.COMPLETED
    assert result.text == "It prints hi."
    assert result.steps == 2
    assert result.usage == Usage(input_tokens=200, output_tokens=40)
    assert result.cost == pytest.approx((200 * 4 + 40 * 20) / 1_000_000)
    history = agent.history
    assert [m.role for m in history] == ["user", "assistant", "user", "assistant"]
    tool_result = history[2].content[0]
    assert isinstance(tool_result, ToolResultBlock)
    assert "print('hi')" in tool_result.content
    assert_valid_history(history)
    assert recorder.appended == list(history)
    assert len(recorder.usage) == 2
    # The second request carried the whole history, with system and tools unchanged.
    first, second = provider.requests
    assert second.system == first.system == "SYSTEM"
    assert second.tools == first.tools
    assert list(second.messages) == list(history[:3])
    assert isinstance(sink.events[-1], TurnFinished)


async def test_denied_call_is_reported_to_the_model(ctx: ToolContext) -> None:
    steps: list[ScriptStep] = [
        completion(call("write_file", path="x.txt", content="x")),
        completion("OK, I will not write it."),
    ]
    agent, _, sink, _ = make_agent(
        ctx,
        steps,
        mode=PermissionMode.DEFAULT,
        answers=[ApprovalResponse(Answer.DENY, "do not touch files")],
    )
    result = await agent.run_turn("write x")
    assert result.status is TurnStatus.COMPLETED
    assert not (ctx.workspace.root / "x.txt").exists()
    denial = agent.history[2].content[0]
    assert isinstance(denial, ToolResultBlock)
    assert denial.is_error
    assert "do not touch files" in denial.content
    assert sink.of_type(ToolCallFinished)[0].denied


async def test_invalid_tool_input_is_answered_not_raised(ctx: ToolContext) -> None:
    steps: list[ScriptStep] = [
        completion(call("read_file"), call("no_such_tool")),
        completion("Sorry."),
    ]
    agent, _, _, _ = make_agent(ctx, steps)
    result = await agent.run_turn("go")
    assert result.status is TurnStatus.COMPLETED
    errors = agent.history[2].content
    assert all(isinstance(b, ToolResultBlock) and b.is_error for b in errors)
    assert_valid_history(agent.history)


async def test_malformed_tool_json_is_retried(ctx: ToolContext) -> None:
    steps: list[ScriptStep] = [
        MalformedToolInputError("bad json"),
        completion("Recovered."),
    ]
    agent, provider, sink, _ = make_agent(ctx, steps)
    result = await agent.run_turn("go")
    assert result.status is TurnStatus.COMPLETED
    assert len(provider.requests) == 2
    assert any("retrying" in n.text for n in sink.of_type(Notice))


async def test_repeated_malformed_json_becomes_an_error(ctx: ToolContext) -> None:
    steps: list[ScriptStep] = [MalformedToolInputError("bad")] * 3
    agent, _, _, _ = make_agent(ctx, steps)
    result = await agent.run_turn("go")
    assert result.status is TurnStatus.ERROR


async def test_provider_error_ends_the_turn_with_valid_history(ctx: ToolContext) -> None:
    agent, _, sink, _ = make_agent(ctx, [ProviderError("overloaded", retryable=True)])
    result = await agent.run_turn("go")
    assert result.status is TurnStatus.ERROR
    assert result.error == "overloaded"
    assert [m.role for m in agent.history] == ["user"]
    assert sink.of_type(Notice)[0].level == "error"


async def test_truncated_tool_call_is_not_run(ctx: ToolContext) -> None:
    steps: list[ScriptStep] = [
        completion(
            call("write_file", path="big.txt", content="partial"), stop=StopReason.MAX_TOKENS
        ),
        completion("I will write it in parts."),
    ]
    agent, _, _, _ = make_agent(ctx, steps)
    result = await agent.run_turn("write a big file")
    assert result.status is TurnStatus.COMPLETED
    assert not (ctx.workspace.root / "big.txt").exists()
    truncated = agent.history[2].content[0]
    assert isinstance(truncated, ToolResultBlock)
    assert "token limit" in truncated.content
    assert_valid_history(agent.history)


async def test_truncated_text_ends_the_turn(ctx: ToolContext) -> None:
    agent, _, _, _ = make_agent(ctx, [completion("A very long", stop=StopReason.MAX_TOKENS)])
    assert (await agent.run_turn("go")).status is TurnStatus.TRUNCATED


async def test_refusal_answers_pending_calls_and_stops(ctx: ToolContext) -> None:
    refused = completion(call("read_file", path="a"), stop=StopReason.REFUSAL)
    agent, _, sink, _ = make_agent(ctx, [refused])
    result = await agent.run_turn("go")
    assert result.status is TurnStatus.REFUSED
    assert_valid_history(agent.history)
    assert any("declined" in n.text for n in sink.of_type(Notice))


async def test_step_limit(ctx: ToolContext) -> None:
    steps: list[ScriptStep] = [completion(call("list_files")) for _ in range(5)]
    agent, provider, _, _ = make_agent(ctx, steps, limits=AgentLimits(max_steps_per_turn=3))
    result = await agent.run_turn("loop forever")
    assert result.status is TurnStatus.STEP_LIMIT
    assert len(provider.requests) == 3
    assert_valid_history(agent.history)


async def test_interrupt_during_tool_keeps_history_valid(ctx: ToolContext) -> None:
    steps: list[ScriptStep] = [
        completion(call("run_shell", command="sleep 30"), call("list_files")),
    ]
    agent, _, sink, _ = make_agent(ctx, steps)
    task = asyncio.create_task(agent.run_turn("go"))
    await asyncio.sleep(0.5)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert_valid_history(agent.history)
    results = agent.history[-1].content
    assert all(isinstance(b, ToolResultBlock) and "Interrupted" in b.content for b in results)
    assert sink.of_type(TurnFinished)[-1].result.status is TurnStatus.INTERRUPTED


async def test_auto_compaction_replaces_history_with_summary(ctx: ToolContext) -> None:
    first_reply = completion("First answer.", usage=Usage(input_tokens=200_000, output_tokens=10))
    steps: list[ScriptStep] = [
        first_reply,
        completion("Summary: the user asked a question and got an answer."),
        completion("Second answer."),
    ]
    agent, provider, sink, recorder = make_agent(ctx, steps, compact_at=150_000)
    await agent.run_turn("first question")
    result = await agent.run_turn("second question")

    assert result.status is TurnStatus.COMPLETED
    summary_request = provider.requests[1]
    # Append-only: same system and tools, the old history, then the summary request.
    assert summary_request.system == provider.requests[0].system
    assert summary_request.tools == provider.requests[0].tools
    assert list(summary_request.messages) == [
        Message.user_text("first question"),
        first_reply.message,
        Message.user_text(SUMMARY_REQUEST),
    ]
    history = agent.history
    assert history[0].text.startswith(SUMMARY_PREAMBLE)
    assert [m.text for m in history[1:]] == ["second question", "Second answer."]
    assert recorder.replaced[0][1] == "compaction"
    assert sink.of_type(CompactionFinished)
    assert agent.usage.calls == 3  # the summary call is accounted for


async def test_compaction_mid_turn_runs_after_tool_results(ctx: ToolContext) -> None:
    (ctx.workspace.root / "a.py").write_text("x = 1\n")
    big = Usage(input_tokens=200_000, output_tokens=10)
    steps: list[ScriptStep] = [
        completion(call("read_file", path="a.py"), usage=big),
        completion("Summary: read a.py, it sets x."),
        completion("Done."),
    ]
    agent, provider, _, _ = make_agent(ctx, steps, compact_at=150_000)
    result = await agent.run_turn("inspect a.py")

    assert result.status is TurnStatus.COMPLETED
    summary_request = provider.requests[1]
    # The tool call was answered before compacting, so the summary request is valid.
    assert_valid_history(summary_request.messages[:-1])
    assert summary_request.messages[-1] == Message.user_text(SUMMARY_REQUEST)
    assert [m.role for m in summary_request.messages] == ["user", "assistant", "user", "user"]
    history = agent.history
    assert history[0].text.startswith(SUMMARY_PREAMBLE)
    assert [m.text for m in history[1:]] == ["Done."]
    assert list(provider.requests[2].messages) == list(history[:1])


async def test_manual_compaction_needs_history(ctx: ToolContext) -> None:
    agent, _, _, _ = make_agent(ctx, [])
    assert not await agent.compact()


async def test_failed_compaction_keeps_history(ctx: ToolContext) -> None:
    big = Usage(input_tokens=200_000, output_tokens=10)
    steps: list[ScriptStep] = [
        completion("First.", usage=big),
        ProviderError("summary failed"),
        completion("Second."),
    ]
    agent, _, sink, _ = make_agent(ctx, steps, compact_at=150_000)
    await agent.run_turn("one")
    result = await agent.run_turn("two")
    assert result.status is TurnStatus.COMPLETED
    assert [m.text for m in agent.history] == ["one", "First.", "two", "Second."]
    assert any("Could not compact" in n.text for n in sink.of_type(Notice))


async def test_resumed_history_is_sent_first(ctx: ToolContext) -> None:
    provider = ScriptedProvider([completion("Continuing.")])
    earlier = [Message.user_text("old task"), Message(role="assistant", content=())]
    agent = Agent(
        provider=provider,
        system_prompt="SYSTEM",
        registry=ToolRegistry(builtin_tools()),
        gate=PermissionGate(PermissionMode.DEFAULT, ScriptedApprover([])),
        tool_context=ctx,
        sink=CollectingSink(),
        history=earlier,
    )
    await agent.run_turn("continue")
    assert list(provider.requests[0].messages[:2]) == earlier
