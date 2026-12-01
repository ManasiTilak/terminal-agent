"""Writing eval results: raw JSONL for analysis, Markdown for people."""

from __future__ import annotations

import json
from collections.abc import Sequence
from dataclasses import asdict
from datetime import UTC, datetime
from pathlib import Path

from terminal_agent.evals.runner import TaskResult


def write_jsonl(results: Sequence[TaskResult], path: Path) -> None:
    with path.open("w", encoding="utf-8") as fh:
        for r in results:
            record = asdict(r)
            record["usage"] = r.usage.model_dump()
            fh.write(json.dumps(record) + "\n")


def summary_line(results: Sequence[TaskResult]) -> str:
    passed = sum(r.passed for r in results)
    total = len(results)
    rate = 100 * passed / total if total else 0.0
    cost = _total_cost(results)
    cost_text = "n/a" if cost is None else f"${cost:.2f}"
    return f"{passed}/{total} passed ({rate:.0f}%) · total cost {cost_text}"


def render_markdown(results: Sequence[TaskResult], *, model: str, provider: str) -> str:
    when = datetime.now(UTC).strftime("%Y-%m-%d %H:%M UTC")
    lines = [
        "# Eval report",
        "",
        f"- Model: `{model}` ({provider})",
        f"- Run: {when}",
        f"- Result: **{summary_line(results)}**",
        "",
        "| Task | Result | Status | Model calls | Tool calls | Tokens in / out | Cost | Time |",
        "| --- | --- | --- | ---: | ---: | ---: | ---: | ---: |",
    ]
    for r in results:
        prompt_tokens = r.usage.context_tokens
        cost = "n/a" if r.cost is None else f"${r.cost:.3f}"
        lines.append(
            f"| {r.task_id} | {'pass' if r.passed else '**FAIL**'} | {r.status} | {r.steps} "
            f"| {r.tool_calls} | {prompt_tokens:,} / {r.usage.output_tokens:,} | {cost} "
            f"| {r.duration_seconds:.0f}s |"
        )
    failures = [r for r in results if not r.passed]
    if failures:
        lines += ["", "## Failures", ""]
        for r in failures:
            lines += [f"### {r.task_id}", ""]
            if r.error:
                lines += [f"Error: {r.error}", ""]
            if r.check_output:
                lines += ["```", r.check_output[-1500:], "```", ""]
    return "\n".join(lines) + "\n"


def _total_cost(results: Sequence[TaskResult]) -> float | None:
    total = 0.0
    for r in results:
        if r.cost is None:
            return None
        total += r.cost
    return total
