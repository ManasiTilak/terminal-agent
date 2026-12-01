"""Loading eval tasks from disk.

A task is a directory::

    task.toml   metadata and the prompt given to the agent
    repo/       the starting workspace, copied fresh for every run
    check/      hidden checker; copied in only after the agent has finished
    solution/   reference files laid over repo/; used only by the suite's self-test

Checks are plain Python scripts (``check/check.py``) that exit 0 on success, so the
suite needs nothing beyond the interpreter. Because the checker arrives after the
agent is done, the agent cannot read it or edit it to pass.
"""

from __future__ import annotations

import tomllib
from dataclasses import dataclass
from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field, ValidationError

CHECK_DIR_NAME = ".eval-check"


class TaskError(Exception):
    pass


class _TaskFile(BaseModel):
    model_config = ConfigDict(extra="forbid")

    title: str
    prompt: str
    tags: list[str] = Field(default_factory=list)
    setup: str | None = None
    """Shell command run in the fresh workspace before the agent starts."""
    timeout_seconds: int = Field(default=900, ge=10)
    max_steps: int = Field(default=60, ge=1)


@dataclass(frozen=True, slots=True)
class EvalTask:
    id: str
    title: str
    prompt: str
    tags: tuple[str, ...]
    setup: str | None
    timeout_seconds: int
    max_steps: int
    repo_dir: Path
    check_dir: Path
    solution_dir: Path | None


def load_task(task_dir: Path) -> EvalTask:
    toml_path = task_dir / "task.toml"
    try:
        raw = _TaskFile.model_validate(tomllib.loads(toml_path.read_text(encoding="utf-8")))
    except (OSError, tomllib.TOMLDecodeError, ValidationError) as exc:
        raise TaskError(f"{toml_path}: {exc}") from exc
    repo, check = task_dir / "repo", task_dir / "check"
    if not repo.is_dir():
        raise TaskError(f"{task_dir} has no repo/ directory")
    if not (check / "check.py").is_file():
        raise TaskError(f"{task_dir} has no check/check.py")
    solution = task_dir / "solution"
    return EvalTask(
        id=task_dir.name,
        title=raw.title,
        prompt=raw.prompt.strip(),
        tags=tuple(raw.tags),
        setup=raw.setup,
        timeout_seconds=raw.timeout_seconds,
        max_steps=raw.max_steps,
        repo_dir=repo,
        check_dir=check,
        solution_dir=solution if solution.is_dir() else None,
    )


def load_tasks(root: Path, only: set[str] | None = None) -> list[EvalTask]:
    if not root.is_dir():
        raise TaskError(f"task directory {root} does not exist")
    root = root.resolve()
    tasks = [load_task(d) for d in sorted(root.iterdir()) if (d / "task.toml").is_file()]
    if only:
        unknown = only - {t.id for t in tasks}
        if unknown:
            raise TaskError(f"unknown task ids: {', '.join(sorted(unknown))}")
        tasks = [t for t in tasks if t.id in only]
    return tasks
