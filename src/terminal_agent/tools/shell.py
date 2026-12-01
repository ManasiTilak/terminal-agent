"""Run a shell command in the workspace."""

from __future__ import annotations

import asyncio
import contextlib
import os
import signal

from pydantic import Field

from terminal_agent.tools.base import (
    Assessment,
    Rule,
    ToolArgs,
    ToolContext,
    ToolEffect,
    ToolOutput,
    TypedTool,
)
from terminal_agent.tools.output import truncate_middle
from terminal_agent.tools.shell_risk import classify

MAX_TIMEOUT_SECONDS = 1800


class RunShellArgs(ToolArgs):
    command: str = Field(description="The bash command to run.")
    timeout_seconds: int | None = Field(
        default=None,
        ge=1,
        le=MAX_TIMEOUT_SECONDS,
        description="Kill the command after this many seconds. Defaults to the configured limit.",
    )


class RunShellTool(TypedTool[RunShellArgs]):
    name = "run_shell"
    description = (
        "Run a bash command with the workspace root as the working directory and return "
        "its exit code and combined stdout/stderr. Commands do not share state between "
        "calls (no persistent cd or variables). Stdin is closed, so interactive commands "
        "fail; pass flags such as -y instead. Long output is truncated in the middle."
    )
    args_model = RunShellArgs

    def assess(self, args: RunShellArgs) -> Assessment:
        risk = classify(args.command)
        return Assessment(
            effect=ToolEffect.READ if risk.read_only else ToolEffect.EXECUTE,
            summary=f"Run: {args.command}",
            rule=_rule(self.name, args.command, risk.heads),
            warnings=risk.reasons,
            dangerous=risk.dangerous,
        )

    async def run(self, args: RunShellArgs, ctx: ToolContext) -> ToolOutput:
        timeout = args.timeout_seconds or ctx.shell_timeout_seconds
        process = await asyncio.create_subprocess_exec(
            "bash",
            "-c",
            args.command,
            cwd=ctx.workspace.root,
            stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.STDOUT,
            env={**os.environ, **ctx.env},
            start_new_session=True,  # own process group, so a timeout kills children too
        )
        try:
            stdout, _ = await asyncio.wait_for(process.communicate(), timeout=timeout)
        except TimeoutError:
            await _kill_group(process)
            return ToolOutput(f"Command timed out after {timeout:g} seconds", is_error=True)
        except asyncio.CancelledError:
            await _kill_group(process)
            raise
        output = stdout.decode("utf-8", errors="replace").rstrip()
        code = process.returncode
        body = f"Exit code: {code}\n{truncate_middle(output)}" if output else f"Exit code: {code}"
        return ToolOutput(body, is_error=code != 0)


async def _kill_group(process: asyncio.subprocess.Process) -> None:
    with contextlib.suppress(ProcessLookupError):
        os.killpg(process.pid, signal.SIGKILL)
    with contextlib.suppress(ProcessLookupError):
        await process.wait()


def _rule(tool: str, command: str, heads: tuple[str, ...] | None) -> Rule:
    """Key "always allow" on the command words, or on the exact command when the
    classifier could not split it safely. ":" and "=" keep the two kinds apart."""
    if heads is None:
        return Rule(frozenset({f"{tool}={command}"}), "this exact command")
    quoted = [f"'{h}'" for h in heads]
    names = quoted[0] if len(quoted) == 1 else ", ".join(quoted[:-1]) + " and " + quoted[-1]
    return Rule(frozenset(f"{tool}:{h}" for h in heads), f"{names} commands")
