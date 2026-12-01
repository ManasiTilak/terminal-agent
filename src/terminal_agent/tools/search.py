"""Search tools: list files by glob and grep file contents. Both honour .gitignore."""

from __future__ import annotations

import re

from pydantic import Field

from terminal_agent.tools.base import (
    Assessment,
    Rule,
    SyncTool,
    ToolArgs,
    ToolContext,
    ToolEffect,
    ToolOutput,
)
from terminal_agent.tools.errors import ToolError

MAX_LIST_RESULTS = 500
MAX_GREP_FILE_BYTES = 2_000_000


class ListFilesArgs(ToolArgs):
    pattern: str | None = Field(
        default=None,
        description="Gitignore-style glob relative to the workspace root, e.g. '*.py' or "
        "'src/**/*.ts'. Omit to list everything.",
    )
    path: str = Field(default=".", description="Directory to search in.")


class ListFilesTool(SyncTool[ListFilesArgs]):
    name = "list_files"
    description = (
        "List files in the workspace, skipping ignored paths such as .git and anything "
        "in .gitignore. Results are sorted and capped."
    )
    args_model = ListFilesArgs

    def assess(self, args: ListFilesArgs) -> Assessment:
        where = args.pattern or args.path
        return Assessment(ToolEffect.READ, f"List files: {where}", Rule.for_tool(self.name))

    def run_sync(self, args: ListFilesArgs, ctx: ToolContext) -> ToolOutput:
        base = ctx.workspace.resolve(args.path)
        if not base.is_dir():
            raise ToolError(f"{args.path} is not a directory")
        found = sorted(
            ctx.workspace.relative(f) for f in ctx.workspace.iter_files(base, args.pattern)
        )
        if not found:
            return ToolOutput("No files matched")
        shown = found[:MAX_LIST_RESULTS]
        if len(found) > MAX_LIST_RESULTS:
            shown.append(f"[{len(found) - MAX_LIST_RESULTS} more files; narrow the pattern]")
        return ToolOutput("\n".join(shown))


class GrepArgs(ToolArgs):
    pattern: str = Field(description="Python regular expression to search for.")
    path: str = Field(default=".", description="File or directory to search.")
    glob: str | None = Field(default=None, description="Only search files matching this glob.")
    ignore_case: bool = False
    max_results: int = Field(default=200, ge=1, le=1000)


class GrepTool(SyncTool[GrepArgs]):
    name = "grep"
    description = (
        "Search file contents with a regular expression. Returns 'path:line: text' "
        "matches. Binary and very large files are skipped."
    )
    args_model = GrepArgs

    def assess(self, args: GrepArgs) -> Assessment:
        return Assessment(ToolEffect.READ, f"Search for /{args.pattern}/", Rule.for_tool(self.name))

    def run_sync(self, args: GrepArgs, ctx: ToolContext) -> ToolOutput:
        try:
            regex = re.compile(args.pattern, re.IGNORECASE if args.ignore_case else 0)
        except re.error as exc:
            raise ToolError(f"Invalid regular expression: {exc}") from exc
        base = ctx.workspace.resolve(args.path)
        files = [base] if base.is_file() else ctx.workspace.iter_files(base, args.glob)
        matches: list[str] = []
        for file in files:
            try:
                if file.stat().st_size > MAX_GREP_FILE_BYTES:
                    continue
                data = file.read_bytes()
            except OSError:
                continue
            if b"\0" in data[:8192]:
                continue
            text = data.decode("utf-8", errors="replace")
            rel = ctx.workspace.relative(file)
            for number, line in enumerate(text.splitlines(), start=1):
                if regex.search(line):
                    matches.append(f"{rel}:{number}: {line.strip()[:300]}")
                    if len(matches) >= args.max_results:
                        matches.append(f"[stopped after {args.max_results} matches]")
                        return ToolOutput("\n".join(matches))
        return ToolOutput("\n".join(matches) if matches else "No matches")
