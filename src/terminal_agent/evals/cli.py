"""``tagent eval``: run the task suite, or self-test it without a model."""

from __future__ import annotations

import argparse
import asyncio
from collections.abc import Sequence
from datetime import UTC, datetime
from pathlib import Path

from rich.console import Console
from rich.markup import escape

from terminal_agent.bootstrap import build_provider
from terminal_agent.config import load_settings
from terminal_agent.evals.report import render_markdown, summary_line, write_jsonl
from terminal_agent.evals.runner import TaskResult, run_suite, self_test
from terminal_agent.evals.tasks import EvalTask, load_tasks
from terminal_agent.session import SessionStore

DEFAULT_TASKS = Path("evals/tasks")

WARNING = (
    "Evals run the agent in full-auto mode. Commands run as your user, outside any "
    "sandbox; dangerous ones are refused, but run this in a container or VM."
)


def _parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="tagent eval", description="Run the eval task suite.")
    p.add_argument("--tasks", type=Path, default=DEFAULT_TASKS, help="task directory")
    p.add_argument("--only", help="comma-separated task ids")
    p.add_argument("--jobs", type=int, default=1, help="tasks to run in parallel")
    p.add_argument("--out", type=Path, help="results directory (default: eval-results/<time>)")
    p.add_argument("--model")
    p.add_argument("--provider", choices=["anthropic", "openai"])
    p.add_argument("--config", type=Path)
    p.add_argument(
        "--self-test",
        action="store_true",
        help="check every task's checker against its reference solution; no model calls",
    )
    return p


def main(argv: Sequence[str]) -> int:
    args = _parser().parse_args(list(argv))
    console = Console()
    only = {t.strip() for t in args.only.split(",")} if args.only else None
    tasks = load_tasks(args.tasks, only)
    if args.self_test:
        return asyncio.run(_self_test(tasks, console))

    settings = load_settings(args.config, {"model": args.model, "provider": args.provider})
    build_provider(settings)  # fail now on a missing API key, not once per task
    out: Path = args.out or Path("eval-results") / datetime.now(UTC).strftime("%Y%m%d-%H%M%S")
    out.mkdir(parents=True, exist_ok=True)
    console.print(f"[yellow]{WARNING}[/]")
    console.print(f"Running {len(tasks)} tasks with {settings.resolved_model} → {out}")

    def show(r: TaskResult) -> None:
        mark = "[green]pass[/]" if r.passed else "[red]FAIL[/]"
        console.print(f"  {mark} {r.task_id} [dim]({r.status}, {r.duration_seconds:.0f}s)[/]")

    results = asyncio.run(
        run_suite(
            tasks,
            settings=settings,
            store=SessionStore(out / "transcripts"),
            provider_factory=lambda _task: build_provider(settings),
            jobs=max(1, args.jobs),
            on_result=show,
        )
    )
    write_jsonl(results, out / "results.jsonl")
    report = render_markdown(results, model=settings.resolved_model, provider=settings.provider)
    (out / "report.md").write_text(report, encoding="utf-8")
    console.print(f"[bold]{summary_line(results)}[/] · report: {out / 'report.md'}")
    return 0 if all(r.passed for r in results) else 1


async def _self_test(tasks: Sequence[EvalTask], console: Console) -> int:
    results = await asyncio.gather(*(self_test(t) for t in tasks))
    for r in results:
        if r.ok:
            console.print(f"  [green]ok[/]   {r.task_id}")
            continue
        problems = []
        if not r.fails_unsolved:
            problems.append("check passes on the unsolved repo")
        if not r.passes_solved:
            problems.append("check fails on the reference solution")
        console.print(f"  [red]bad[/]  {r.task_id}: {'; '.join(problems)}")
        if r.detail:
            console.print(f"[dim]{escape(r.detail[-800:])}[/]")
    good = sum(r.ok for r in results)
    console.print(f"{good}/{len(results)} task checkers are valid")
    return 0 if good == len(results) else 1
