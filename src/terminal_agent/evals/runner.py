"""Running eval tasks: fresh workspace, headless agent, hidden check.

The agent runs in full-auto mode inside a temporary copy of the task's repo, through
the same :func:`open_runtime` the interactive CLI uses. Calls flagged as dangerous are
refused. This is still not a sandbox: shell commands run as the current user, so run
the suite in a container or VM you do not mind losing.
"""

from __future__ import annotations

import asyncio
import os
import shutil
import sys
import tempfile
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any

from terminal_agent.agent import AgentEvent, ToolCallFinished
from terminal_agent.bootstrap import open_runtime
from terminal_agent.config import Settings
from terminal_agent.domain import Usage
from terminal_agent.evals.tasks import CHECK_DIR_NAME, EvalTask
from terminal_agent.llm import Provider
from terminal_agent.permissions import DenyingApprover, PermissionMode
from terminal_agent.session import SessionStore

CHECK_TIMEOUT_SECONDS = 120
SOLVE_SCRIPT = "solve.sh"

# Deterministic git identity and no user-level git config (signing, hooks, aliases).
EVAL_ENV = {
    "GIT_AUTHOR_NAME": "Eval Runner",
    "GIT_AUTHOR_EMAIL": "eval@example.invalid",
    "GIT_COMMITTER_NAME": "Eval Runner",
    "GIT_COMMITTER_EMAIL": "eval@example.invalid",
    "GIT_CONFIG_GLOBAL": os.devnull,
    "GIT_CONFIG_NOSYSTEM": "1",
    "PYTHONDONTWRITEBYTECODE": "1",
}

type ProviderFactory = Callable[[EvalTask], Provider | None]
"""Returns the provider for a task run; ``None`` means build one from settings."""


@dataclass(frozen=True, slots=True)
class CheckResult:
    passed: bool
    output: str


@dataclass(frozen=True, slots=True)
class TaskResult:
    task_id: str
    passed: bool
    status: str
    """The agent's turn status, or ``timeout`` / ``setup_failed`` / ``crashed``."""
    steps: int
    tool_calls: int
    usage: Usage
    cost: float | None
    duration_seconds: float
    check_output: str
    error: str | None = None


class _CountingSink:
    def __init__(self) -> None:
        self.tool_calls = 0

    def emit(self, event: AgentEvent) -> None:
        if isinstance(event, ToolCallFinished):
            self.tool_calls += 1


async def _shell(command: str, cwd: Path, limit_seconds: float) -> tuple[int, str]:
    process = await asyncio.create_subprocess_exec(
        "bash",
        "-c",
        command,
        cwd=cwd,
        stdin=asyncio.subprocess.DEVNULL,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.STDOUT,
        env={**os.environ, **EVAL_ENV},
    )
    try:
        out, _ = await asyncio.wait_for(process.communicate(), limit_seconds)
    except TimeoutError:
        process.kill()
        await process.wait()
        return 124, f"timed out after {limit_seconds:g}s"
    return process.returncode or 0, out.decode("utf-8", errors="replace")


async def prepare_workspace(task: EvalTask, dest: Path, *, with_solution: bool = False) -> None:
    """Copy the task repo to ``dest`` and run its setup. With ``with_solution`` also
    apply the reference solution (the self-test uses this)."""
    shutil.copytree(task.repo_dir, dest)
    if task.setup:
        code, out = await _shell(task.setup, dest, 120)
        if code != 0:
            raise RuntimeError(f"setup failed ({code}): {out}")
    if with_solution:
        if task.solution_dir is None:
            raise RuntimeError(f"task {task.id} has no solution/")
        shutil.copytree(
            task.solution_dir, dest, dirs_exist_ok=True, ignore=shutil.ignore_patterns(SOLVE_SCRIPT)
        )
        script = task.solution_dir / SOLVE_SCRIPT
        if script.is_file():
            code, out = await _shell(f'bash "{script.resolve()}"', dest, 120)
            if code != 0:
                raise RuntimeError(f"{SOLVE_SCRIPT} failed ({code}): {out}")


async def run_check(task: EvalTask, workspace: Path) -> CheckResult:
    target = workspace / CHECK_DIR_NAME
    if target.exists():
        shutil.rmtree(target)  # whatever the agent left there is not the checker
    shutil.copytree(task.check_dir, target)
    command = f'"{sys.executable}" {CHECK_DIR_NAME}/check.py'
    code, out = await _shell(command, workspace, CHECK_TIMEOUT_SECONDS)
    return CheckResult(passed=code == 0, output=out.strip()[-4000:])


async def run_task(
    task: EvalTask, *, settings: Settings, store: SessionStore, provider_factory: ProviderFactory
) -> TaskResult:
    started = time.monotonic()
    task_settings = settings.model_copy(
        update={
            "permission_mode": PermissionMode.FULL_AUTO,
            "limits": settings.limits.model_copy(update={"max_steps_per_turn": task.max_steps}),
        }
    )
    sink = _CountingSink()

    def result(status: str, **changes: Any) -> TaskResult:
        base = TaskResult(
            task_id=task.id,
            passed=False,
            status=status,
            steps=0,
            tool_calls=sink.tool_calls,
            usage=Usage(),
            cost=None,
            duration_seconds=round(time.monotonic() - started, 1),
            check_output="",
        )
        return replace(base, **changes)

    with tempfile.TemporaryDirectory(prefix=f"tagent-eval-{task.id}-") as tmp:
        workspace = Path(tmp) / "workspace"
        try:
            await prepare_workspace(task, workspace)
        except RuntimeError as exc:
            return result("setup_failed", error=str(exc))

        approver = DenyingApprover("Dangerous commands are refused during evals.")
        try:
            async with open_runtime(
                task_settings,
                workspace=workspace,
                approver=approver,
                sink=sink,
                store=store,
                provider=provider_factory(task),
                extra_env=EVAL_ENV,
            ) as runtime:
                agent = runtime.agent
                try:
                    turn = await asyncio.wait_for(
                        agent.run_turn(task.prompt), timeout=task.timeout_seconds
                    )
                    status, steps, error = turn.status.value, turn.steps, turn.error
                except TimeoutError:
                    status, steps, error = "timeout", 0, f"timed out after {task.timeout_seconds}s"
                usage, cost = agent.usage.usage, agent.usage.cost
        except Exception as exc:
            return result("crashed", error=f"{type(exc).__name__}: {exc}")

        check = await run_check(task, workspace)
        return result(
            status,
            passed=check.passed and status != "timeout",
            steps=steps,
            usage=usage,
            cost=cost,
            check_output=check.output,
            error=error,
        )


async def run_suite(
    tasks: Sequence[EvalTask],
    *,
    settings: Settings,
    store: SessionStore,
    provider_factory: ProviderFactory,
    jobs: int = 1,
    on_result: Callable[[TaskResult], None] | None = None,
) -> list[TaskResult]:
    semaphore = asyncio.Semaphore(jobs)

    async def one(task: EvalTask) -> TaskResult:
        async with semaphore:
            res = await run_task(
                task, settings=settings, store=store, provider_factory=provider_factory
            )
        if on_result is not None:
            on_result(res)
        return res

    return list(await asyncio.gather(*(one(t) for t in tasks)))


@dataclass(frozen=True, slots=True)
class SelfTestResult:
    task_id: str
    fails_unsolved: bool
    passes_solved: bool
    detail: str

    @property
    def ok(self) -> bool:
        return self.fails_unsolved and self.passes_solved


async def self_test(task: EvalTask) -> SelfTestResult:
    """Check the checker: it must fail on the untouched repo and pass on the solution."""
    with tempfile.TemporaryDirectory(prefix=f"tagent-selftest-{task.id}-") as tmp:
        unsolved, solved = Path(tmp) / "unsolved", Path(tmp) / "solved"
        try:
            await prepare_workspace(task, unsolved)
            await prepare_workspace(task, solved, with_solution=True)
        except RuntimeError as exc:
            return SelfTestResult(task.id, False, False, str(exc))
        before = await run_check(task, unsolved)
        after = await run_check(task, solved)
    detail = "" if after.passed else after.output
    return SelfTestResult(task.id, not before.passed, after.passed, detail)
