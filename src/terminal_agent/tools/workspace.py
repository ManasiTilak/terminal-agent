"""The directory the agent works in, and the only place file tools may touch.

Every model-supplied path goes through :meth:`Workspace.resolve`, which resolves
symlinks and ``..`` before checking containment. Shell commands are *not* confined;
see the permissions layer and the README for what that means.
"""

from __future__ import annotations

import os
from collections.abc import Iterator
from pathlib import Path

import pathspec

from terminal_agent.tools.errors import ToolError

DEFAULT_IGNORES = (
    ".git/",
    ".hg/",
    ".svn/",
    "node_modules/",
    ".venv/",
    "venv/",
    "__pycache__/",
    ".mypy_cache/",
    ".pytest_cache/",
    ".ruff_cache/",
    ".tox/",
    "*.pyc",
)


class PathOutsideWorkspaceError(ToolError):
    pass


class Workspace:
    def __init__(self, root: Path) -> None:
        self.root = root.resolve()
        self._ignore = pathspec.GitIgnoreSpec.from_lines(
            [*DEFAULT_IGNORES, *self._read_gitignore()]
        )

    def resolve(self, path: str) -> Path:
        candidate = Path(path).expanduser()
        if not candidate.is_absolute():
            candidate = self.root / candidate
        resolved = candidate.resolve()
        if not resolved.is_relative_to(self.root):
            raise PathOutsideWorkspaceError(
                f"{path!r} is outside the workspace ({self.root}); file tools only work inside it"
            )
        return resolved

    def relative(self, path: Path) -> str:
        try:
            rel = path.resolve().relative_to(self.root)
        except ValueError:
            return str(path)
        return rel.as_posix() or "."

    def is_ignored(self, path: Path) -> bool:
        rel = self.relative(path)
        if path.is_dir():
            rel += "/"
        return self._ignore.match_file(rel)

    def iter_files(self, base: Path, pattern: str | None = None) -> Iterator[Path]:
        """Yield files under ``base``, skipping ignored paths. Each directory's files come
        before its subdirectories'; sort the results if a global order matters.

        ``pattern`` uses gitignore-style globbing relative to the workspace root, so
        ``*.py`` matches at any depth and ``src/**/*.py`` only under ``src``.
        """
        matcher = pathspec.GitIgnoreSpec.from_lines([pattern]) if pattern else None
        for dirpath, dirnames, filenames in os.walk(base):
            current = Path(dirpath)
            dirnames[:] = sorted(d for d in dirnames if not self.is_ignored(current / d))
            for name in sorted(filenames):
                file = current / name
                if self.is_ignored(file):
                    continue
                if matcher is not None and not matcher.match_file(self.relative(file)):
                    continue
                yield file

    def _read_gitignore(self) -> list[str]:
        gitignore = self.root / ".gitignore"
        try:
            return gitignore.read_text(encoding="utf-8").splitlines()
        except (OSError, UnicodeDecodeError):
            return []
