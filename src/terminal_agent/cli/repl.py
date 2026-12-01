"""The interactive session and the one-shot ``-p`` mode."""

from __future__ import annotations

import asyncio
import contextlib
import signal
from dataclasses import dataclass
from enum import Enum, auto
from pathlib import Path

from prompt_toolkit import PromptSession
from prompt_toolkit.history import FileHistory
from rich.console import Console
from rich.markup import escape

from terminal_agent.agent import TurnResult, TurnStatus
from terminal_agent.bootstrap import Runtime, open_runtime, state_dir
from terminal_agent.cli.approver import TerminalApprover
from terminal_agent.cli.render import TerminalRenderer, format_cost, format_tokens, format_usage
from terminal_agent.config import Settings
from terminal_agent.permissions import DenyingApprover, PermissionMode
from terminal_agent.session import SessionStore

HELP = """\
/help            show this help
/cost            token use and cost for this session
/compact         summarise the conversation now to free context
/mode [MODE]     show or change the permission mode (read-only, default, accept-edits, full-auto)
/session         show the session id and file
/new             start a fresh session
/exit            quit (Ctrl-D also works)

Ctrl-C interrupts the agent while it works."""


class _Next(Enum):
    EXIT = auto()
    NEW_SESSION = auto()


@dataclass(frozen=True, slots=True)
class CliContext:
    settings: Settings
    workspace: Path
    store: SessionStore
    console: Console


async def run_interactive(ctx: CliContext, resume: str | None) -> int:
    history_file = state_dir() / "prompt-history"
    history_file.parent.mkdir(parents=True, exist_ok=True)
    prompt: PromptSession[str] = PromptSession(history=FileHistory(str(history_file)))
    renderer = TerminalRenderer(ctx.console)
    approver = TerminalApprover(ctx.console)
    while True:
        async with open_runtime(
            ctx.settings,
            workspace=ctx.workspace,
            approver=approver,
            sink=renderer,
            store=ctx.store,
            resume=resume,
        ) as runtime:
            _print_header(ctx.console, runtime, resumed=resume is not None)
            outcome = await _session_loop(ctx.console, runtime, prompt)
        if outcome is _Next.EXIT:
            return 0
        resume = None


async def run_once(ctx: CliContext, prompt_text: str) -> int:
    """Run one prompt without a terminal UI. Progress goes to stderr, the answer to stdout."""
    err = Console(stderr=True)
    approver = DenyingApprover("Rerun with --mode accept-edits or --mode full-auto to allow more.")
    async with open_runtime(
        ctx.settings,
        workspace=ctx.workspace,
        approver=approver,
        sink=TerminalRenderer(err, show_thinking=False),
        store=ctx.store,
    ) as runtime:
        for notice in runtime.notices:
            err.print(f"[yellow]{escape(notice)}[/]", soft_wrap=True)
        result = await runtime.agent.run_turn(prompt_text)
    if result.text:
        print(result.text)
    return 0 if result.status is TurnStatus.COMPLETED else 1


async def _session_loop(console: Console, runtime: Runtime, prompt: PromptSession[str]) -> _Next:
    while True:
        try:
            text = await prompt.prompt_async("> ")
        except KeyboardInterrupt:
            continue
        except EOFError:
            return _Next.EXIT
        text = text.strip()
        if not text:
            continue
        if text.startswith("/"):
            outcome = await _command(console, runtime, text)
            if outcome is not None:
                return outcome
            continue
        await _run_interruptible(console, runtime, text)


async def _run_interruptible(console: Console, runtime: Runtime, text: str) -> TurnResult | None:
    """Run a turn; Ctrl-C cancels it (the agent keeps its history consistent)."""
    loop = asyncio.get_running_loop()
    task = asyncio.create_task(runtime.agent.run_turn(text))
    loop.add_signal_handler(signal.SIGINT, task.cancel)
    try:
        return await task
    except asyncio.CancelledError:
        console.print("[yellow]Interrupted.[/]")
        return None
    finally:
        with contextlib.suppress(Exception):
            loop.remove_signal_handler(signal.SIGINT)


async def _command(console: Console, runtime: Runtime, text: str) -> _Next | None:
    name, _, arg = text.partition(" ")
    agent = runtime.agent
    match name:
        case "/exit" | "/quit":
            return _Next.EXIT
        case "/new" | "/clear":
            return _Next.NEW_SESSION
        case "/help":
            console.print(escape(HELP))
        case "/cost":
            usage = agent.usage
            console.print(
                f"{format_usage(usage.usage)} · {format_cost(usage.cost)} over {usage.calls} calls"
                f" · context now ~{format_tokens(agent.estimated_context_tokens)} tokens"
            )
        case "/compact":
            if not await agent.compact():
                console.print("[dim]Nothing to compact.[/]")
        case "/mode":
            arg = arg.strip()
            if arg:
                try:
                    agent.gate.mode = PermissionMode(arg)
                except ValueError:
                    console.print(f"[red]Unknown mode {escape(arg)!r}[/]")
                    return None
            console.print(f"Permission mode: [bold]{agent.gate.mode}[/]")
        case "/session":
            console.print(f"Session {runtime.session_id} · {runtime.session_path}")
        case _:
            console.print(f"[red]Unknown command {escape(name)}. Try /help.[/]")
    return None


def _print_header(console: Console, runtime: Runtime, *, resumed: bool) -> None:
    agent = runtime.agent
    verb = "Resumed" if resumed else "Session"
    console.print(
        f"[bold]tagent[/] · {escape(agent.provider.model)} · mode [bold]{agent.gate.mode}[/] · "
        f"{verb} {runtime.session_id}\n[dim]{escape(str(runtime.workspace.root))} · /help[/]"
    )
    for notice in runtime.notices:
        console.print(f"[yellow]{escape(notice)}[/]")
