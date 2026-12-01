"""Command-line entry point: argument parsing and dispatch only."""

from __future__ import annotations

import argparse
import asyncio
import sys
from collections.abc import Sequence
from pathlib import Path

from rich.console import Console
from rich.markup import escape
from rich.table import Table

from terminal_agent import __version__
from terminal_agent.cli.repl import CliContext, run_interactive, run_once
from terminal_agent.config import ConfigError, load_settings
from terminal_agent.evals.cli import main as eval_main
from terminal_agent.evals.tasks import TaskError
from terminal_agent.permissions import PermissionMode
from terminal_agent.session import SessionError, SessionStore


def _main_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="tagent",
        description="A terminal coding agent. Run without -p for an interactive session.",
        epilog="Other commands: 'tagent sessions' lists saved sessions; "
        "'tagent eval' runs the task suite.",
    )
    parser.add_argument("-p", "--print", dest="prompt", help="run one prompt and print the answer")
    parser.add_argument("--mode", choices=[m.value for m in PermissionMode])
    parser.add_argument("--model")
    parser.add_argument("--provider", choices=["anthropic", "openai"])
    resume = parser.add_mutually_exclusive_group()
    resume.add_argument("--resume", metavar="SESSION_ID", help="resume a saved session")
    resume.add_argument(
        "-c", "--continue", dest="continue_", action="store_true",
        help="resume the latest session for this workspace",
    )  # fmt: skip
    parser.add_argument("--workspace", type=Path, default=Path.cwd())
    parser.add_argument("--config", type=Path, help="config file (default: XDG config path)")
    parser.add_argument("--version", action="version", version=f"tagent {__version__}")
    return parser


def _overrides(args: argparse.Namespace) -> dict[str, object]:
    return {"permission_mode": args.mode, "model": args.model, "provider": args.provider}


def main(argv: Sequence[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    console = Console()
    try:
        if argv and argv[0] == "sessions":
            return _sessions(argv[1:], console)
        if argv and argv[0] == "eval":
            return eval_main(argv[1:])
        return _agent(argv, console)
    except (ConfigError, SessionError, TaskError) as exc:
        Console(stderr=True).print(f"[red]{escape(str(exc))}[/]", soft_wrap=True)
        return 2
    except KeyboardInterrupt:
        return 130


def _agent(argv: list[str], console: Console) -> int:
    args = _main_parser().parse_args(argv)
    settings = load_settings(args.config, _overrides(args))
    workspace: Path = args.workspace.resolve()
    if not workspace.is_dir():
        raise ConfigError(f"workspace {workspace} is not a directory")
    store = SessionStore(SessionStore.default_root())
    ctx = CliContext(settings, workspace, store, console)
    if args.prompt is not None:
        return asyncio.run(run_once(ctx, args.prompt))
    resume = args.resume
    if args.continue_:
        resume = store.latest_for(workspace)
        if resume is None:
            raise SessionError(f"no saved session for {workspace}")
    return asyncio.run(run_interactive(ctx, resume))


def _sessions(argv: list[str], console: Console) -> int:
    parser = argparse.ArgumentParser(prog="tagent sessions", description="List saved sessions.")
    parser.add_argument("--limit", type=int, default=20)
    args = parser.parse_args(argv)
    summaries = SessionStore(SessionStore.default_root()).summaries(args.limit)
    if not summaries:
        console.print("No saved sessions.")
        return 0
    table = Table()
    table.add_column("id", no_wrap=True)  # copied into --resume, so never wrapped
    table.add_column("started", no_wrap=True)
    for name in ("model", "messages", "workspace", "first prompt"):
        table.add_column(name)
    for s in summaries:
        table.add_row(
            s.id,
            s.created_at.strftime("%Y-%m-%d %H:%M"),
            s.model,
            str(s.messages),
            s.workspace,
            escape(s.title),
        )
    console.print(table)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
