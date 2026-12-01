"""File tools: read, write and exact-string edit."""

from __future__ import annotations

import difflib
from pathlib import Path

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
from terminal_agent.tools.output import truncate_middle

MAX_READ_LINES = 2000
MAX_FILE_BYTES = 5_000_000


def _read_text(path: Path, rel: str) -> str:
    if not path.is_file():
        raise ToolError(f"{rel} does not exist or is not a file")
    if path.stat().st_size > MAX_FILE_BYTES:
        raise ToolError(f"{rel} is larger than {MAX_FILE_BYTES // 1_000_000} MB")
    data = path.read_bytes()
    if b"\0" in data[:8192]:
        raise ToolError(f"{rel} looks like a binary file")
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise ToolError(f"{rel} is not valid UTF-8 text") from exc


# --- read_file ------------------------------------------------------------------------


class ReadFileArgs(ToolArgs):
    path: str = Field(description="File path, relative to the workspace root.")
    offset: int = Field(default=1, ge=1, description="1-based line number to start at.")
    limit: int = Field(
        default=MAX_READ_LINES, ge=1, le=MAX_READ_LINES, description="Maximum lines to return."
    )


class ReadFileTool(SyncTool[ReadFileArgs]):
    name = "read_file"
    description = (
        "Read a UTF-8 text file. Returns lines prefixed with their line numbers. "
        "Use offset and limit to page through long files."
    )
    args_model = ReadFileArgs

    def assess(self, args: ReadFileArgs) -> Assessment:
        return Assessment(ToolEffect.READ, f"Read {args.path}", Rule.for_tool(self.name))

    def run_sync(self, args: ReadFileArgs, ctx: ToolContext) -> ToolOutput:
        path = ctx.workspace.resolve(args.path)
        rel = ctx.workspace.relative(path)
        text = _read_text(path, rel)
        ctx.file_state.record(path)
        lines = text.splitlines()
        if not lines:
            return ToolOutput(f"{rel} is empty")
        start = args.offset - 1
        if start >= len(lines):
            return ToolOutput(f"{rel} has only {len(lines)} lines", is_error=True)
        chunk = lines[start : start + args.limit]
        body = "\n".join(f"{start + i + 1:>6}\t{line}" for i, line in enumerate(chunk))
        end = start + len(chunk)
        if end < len(lines):
            body += (
                f"\n\n[showing lines {start + 1}-{end} of {len(lines)}; use offset to read more]"
            )
        return ToolOutput(truncate_middle(body))


# --- write_file -----------------------------------------------------------------------


class WriteFileArgs(ToolArgs):
    path: str = Field(description="File path, relative to the workspace root.")
    content: str = Field(description="The complete new contents of the file.")


class WriteFileTool(SyncTool[WriteFileArgs]):
    name = "write_file"
    description = (
        "Create a file or replace its entire contents. Parent directories are created. "
        "An existing file must be read first. Prefer edit_file for small changes."
    )
    args_model = WriteFileArgs

    def assess(self, args: WriteFileArgs) -> Assessment:
        lines = args.content.count("\n") + 1
        return Assessment(
            ToolEffect.WRITE, f"Write {args.path} ({lines} lines)", Rule.for_tool(self.name)
        )

    def run_sync(self, args: WriteFileArgs, ctx: ToolContext) -> ToolOutput:
        path = ctx.workspace.resolve(args.path)
        rel = ctx.workspace.relative(path)
        if path.is_dir():
            raise ToolError(f"{rel} is a directory")
        ctx.file_state.check_writable(path, rel)
        existed = path.exists()
        before = _read_text(path, rel) if existed else ""
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(args.content, encoding="utf-8")
        ctx.file_state.record(path)
        verb = "Updated" if existed else "Created"
        lines = args.content.count("\n") + (0 if args.content.endswith("\n") else 1)
        return ToolOutput(
            f"{verb} {rel} ({lines} lines)",
            display=_diff(before, args.content, rel),
        )


# --- edit_file ------------------------------------------------------------------------


class EditFileArgs(ToolArgs):
    path: str = Field(description="File path, relative to the workspace root.")
    old_string: str = Field(description="Exact text to replace, including whitespace.")
    new_string: str = Field(description="Replacement text.")
    replace_all: bool = Field(
        default=False, description="Replace every occurrence instead of requiring one match."
    )


class EditFileTool(SyncTool[EditFileArgs]):
    name = "edit_file"
    description = (
        "Replace an exact string in a file. old_string must match the file exactly and, "
        "unless replace_all is true, occur exactly once; include surrounding lines to "
        "make it unique. The file must have been read first."
    )
    args_model = EditFileArgs

    def assess(self, args: EditFileArgs) -> Assessment:
        return Assessment(ToolEffect.WRITE, f"Edit {args.path}", Rule.for_tool(self.name))

    def run_sync(self, args: EditFileArgs, ctx: ToolContext) -> ToolOutput:
        if args.old_string == args.new_string:
            raise ToolError("old_string and new_string are identical; nothing to change")
        if not args.old_string:
            raise ToolError("old_string is empty; use write_file to create a file")
        path = ctx.workspace.resolve(args.path)
        rel = ctx.workspace.relative(path)
        text = _read_text(path, rel)
        ctx.file_state.check_writable(path, rel)
        count = text.count(args.old_string)
        if count == 0:
            raise ToolError(
                f"old_string was not found in {rel}. Read the file again and copy the text "
                "exactly, including indentation."
            )
        if count > 1 and not args.replace_all:
            raise ToolError(
                f"old_string occurs {count} times in {rel}. Add surrounding context to make "
                "it unique, or set replace_all."
            )
        updated = text.replace(args.old_string, args.new_string)
        path.write_text(updated, encoding="utf-8")
        ctx.file_state.record(path)
        noun = "occurrence" if count == 1 else "occurrences"
        return ToolOutput(
            f"Edited {rel}: replaced {count} {noun}", display=_diff(text, updated, rel)
        )


def _diff(before: str, after: str, rel: str) -> str:
    lines = difflib.unified_diff(
        before.splitlines(keepends=True),
        after.splitlines(keepends=True),
        fromfile=f"a/{rel}",
        tofile=f"b/{rel}",
    )
    return truncate_middle("".join(lines), 8_000)
