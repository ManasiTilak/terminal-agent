"""Turns agent events into terminal output. Holds no agent logic."""

from __future__ import annotations

from rich.console import Console
from rich.markup import escape
from rich.syntax import Syntax

from terminal_agent.agent import (
    AgentEvent,
    AssistantMessage,
    CompactionFinished,
    CompactionStarted,
    Notice,
    ToolCallFinished,
    ToolCallStarted,
    TurnFinished,
    TurnStatus,
    UsageUpdated,
)
from terminal_agent.domain import Usage
from terminal_agent.llm import TextDelta, ThinkingDelta

_NOTICE_STYLE = {"info": "cyan", "warning": "yellow", "error": "bold red"}
_PREVIEW_LINES = 4


def format_tokens(n: int) -> str:
    if n >= 1_000_000:
        return f"{n / 1_000_000:.1f}M"
    if n >= 1_000:
        return f"{n / 1_000:.1f}k"
    return str(n)


def format_cost(cost: float | None) -> str:
    return "cost n/a" if cost is None else f"${cost:.4f}"


def format_usage(usage: Usage) -> str:
    cached = usage.cache_read_tokens
    prompt = usage.input_tokens + usage.cache_read_tokens + usage.cache_write_tokens
    cached_part = f" ({format_tokens(cached)} cached)" if cached else ""
    return f"{format_tokens(prompt)} in{cached_part} · {format_tokens(usage.output_tokens)} out"


class TerminalRenderer:
    def __init__(self, console: Console, *, show_thinking: bool = True) -> None:
        self._console = console
        self._show_thinking = show_thinking
        self._streaming: str | None = None  # "text" or "thinking" while a stream is open
        self._session_cost: float | None = 0.0

    def emit(self, event: AgentEvent) -> None:
        match event:
            case TextDelta(text=text):
                self._stream("text", text)
            case ThinkingDelta(text=text):
                if self._show_thinking:
                    self._stream("thinking", text)
            case AssistantMessage():
                self._end_stream()
            case ToolCallStarted(summary=summary):
                self._end_stream()
                self._console.print(f"[cyan]⏺[/] {escape(summary)}")
            case ToolCallFinished() as finished:
                self._tool_finished(finished)
            case UsageUpdated(session_cost=cost):
                self._session_cost = cost
            case CompactionStarted(estimated_tokens=tokens):
                self._end_stream()
                self._console.print(
                    f"[dim]Compacting conversation (~{format_tokens(tokens)} tokens)…[/]"
                )
            case CompactionFinished(tokens_before=before, tokens_after=after):
                self._console.print(
                    f"[dim]Compacted: ~{format_tokens(before)} → ~{format_tokens(after)} tokens[/]"
                )
            case Notice(level=level, text=text):
                self._end_stream()
                self._console.print(f"[{_NOTICE_STYLE[level]}]{escape(text)}[/]")
            case TurnFinished(result=result):
                self._end_stream()
                status = "" if result.status is TurnStatus.COMPLETED else f" · {result.status}"
                self._console.print(
                    f"[dim]{format_usage(result.usage)} · {format_cost(result.cost)} "
                    f"(session {format_cost(self._session_cost)}){status}[/]"
                )

    def _stream(self, kind: str, text: str) -> None:
        if self._streaming != kind:
            self._end_stream()
            self._streaming = kind
        style = "dim italic" if kind == "thinking" else None
        self._console.out(text, end="", style=style, highlight=False)

    def _end_stream(self) -> None:
        if self._streaming is not None:
            self._console.out("")
            self._streaming = None

    def _tool_finished(self, event: ToolCallFinished) -> None:
        result = event.result
        if event.denied:
            self._console.print(f"  [red]⎿ {escape(_first_line(result.content))}[/]")
            return
        style = "red" if result.is_error else "dim"
        lines = result.content.splitlines() or [""]
        preview = lines[:_PREVIEW_LINES]
        for i, line in enumerate(preview):
            prefix = "⎿ " if i == 0 else "  "
            self._console.print(f"  [{style}]{prefix}{escape(line[:200])}[/]")
        if len(lines) > _PREVIEW_LINES:
            self._console.print(f"  [dim]  … {len(lines) - _PREVIEW_LINES} more lines[/]")
        if event.display:
            self._console.print(Syntax(event.display, "diff", theme="ansi_dark", word_wrap=True))


def _first_line(text: str) -> str:
    return text.strip().splitlines()[0] if text.strip() else ""
