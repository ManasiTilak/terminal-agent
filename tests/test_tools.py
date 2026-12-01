from __future__ import annotations

import os
from pathlib import Path

import pytest

from terminal_agent.domain import ToolUseBlock
from terminal_agent.tools import (
    Rule,
    ToolContext,
    ToolEffect,
    ToolError,
    ToolInputError,
    ToolRegistry,
    Workspace,
    builtin_tools,
)
from terminal_agent.tools.output import truncate_middle
from terminal_agent.tools.workspace import PathOutsideWorkspaceError


async def run(ctx: ToolContext, name: str, **args: object) -> tuple[str, bool]:
    registry = ToolRegistry(builtin_tools())
    prepared = registry.prepare(ToolUseBlock(id="t", name=name, input=dict(args)))
    output = await registry.run(prepared, ctx)
    return output.content, output.is_error


# --- workspace ------------------------------------------------------------------------


def test_resolve_rejects_escapes(workspace: Workspace, tmp_path: Path) -> None:
    (tmp_path / "secret.txt").write_text("x")
    for path in ["../secret.txt", str(tmp_path / "secret.txt"), "a/../../secret.txt"]:
        with pytest.raises(PathOutsideWorkspaceError):
            workspace.resolve(path)


def test_resolve_rejects_symlink_escape(workspace: Workspace, tmp_path: Path) -> None:
    (tmp_path / "outside").mkdir()
    (workspace.root / "link").symlink_to(tmp_path / "outside")
    with pytest.raises(PathOutsideWorkspaceError):
        workspace.resolve("link/file.txt")


def test_iter_files_honours_gitignore(tmp_path: Path) -> None:
    root = tmp_path / "proj"
    (root / "src").mkdir(parents=True)
    (root / "build").mkdir()
    (root / ".git").mkdir()
    (root / ".gitignore").write_text("build/\n*.log\n")
    for rel in ["src/a.py", "src/b.log", "build/out.py", ".git/HEAD", "top.py"]:
        (root / rel).write_text("x")
    ws = Workspace(root)
    found = sorted(ws.relative(p) for p in ws.iter_files(root))
    assert found == [".gitignore", "src/a.py", "top.py"]
    assert sorted(ws.relative(p) for p in ws.iter_files(root, "*.py")) == ["src/a.py", "top.py"]


# --- read / write / edit --------------------------------------------------------------


async def test_read_file_numbers_lines_and_pages(ctx: ToolContext) -> None:
    (ctx.workspace.root / "f.txt").write_text("\n".join(f"line {i}" for i in range(1, 11)))
    content, is_error = await run(ctx, "read_file", path="f.txt", offset=3, limit=2)
    assert not is_error
    assert content.splitlines()[:2] == ["     3\tline 3", "     4\tline 4"]
    assert "showing lines 3-4 of 10" in content


async def test_read_file_rejects_binary(ctx: ToolContext) -> None:
    (ctx.workspace.root / "b.bin").write_bytes(b"\x00\x01\x02")
    content, is_error = await run(ctx, "read_file", path="b.bin")
    assert is_error
    assert "binary" in content


async def test_write_requires_read_of_existing_file(ctx: ToolContext) -> None:
    target = ctx.workspace.root / "a.py"
    target.write_text("old\n")
    content, is_error = await run(ctx, "write_file", path="a.py", content="new\n")
    assert is_error
    assert "read it before" in content
    await run(ctx, "read_file", path="a.py")
    _, is_error = await run(ctx, "write_file", path="a.py", content="new\n")
    assert not is_error
    assert target.read_text() == "new\n"


async def test_write_detects_external_change(ctx: ToolContext) -> None:
    target = ctx.workspace.root / "a.py"
    target.write_text("v1\n")
    await run(ctx, "read_file", path="a.py")
    target.write_text("v2 by the user\n")
    os.utime(target, ns=(1, 1))  # make the mtime change unambiguous
    content, is_error = await run(ctx, "edit_file", path="a.py", old_string="v2", new_string="v3")
    assert is_error
    assert "changed on disk" in content


async def test_write_creates_parent_dirs(ctx: ToolContext) -> None:
    content, is_error = await run(ctx, "write_file", path="pkg/sub/new.py", content="x = 1\n")
    assert not is_error
    assert content == "Created pkg/sub/new.py (1 lines)"
    assert (ctx.workspace.root / "pkg/sub/new.py").read_text() == "x = 1\n"


async def test_edit_requires_unique_match(ctx: ToolContext) -> None:
    (ctx.workspace.root / "a.py").write_text("x = 1\nx = 1\n")
    await run(ctx, "read_file", path="a.py")
    content, is_error = await run(ctx, "edit_file", path="a.py", old_string="x = 1", new_string="y")
    assert is_error
    assert "occurs 2 times" in content
    _, is_error = await run(
        ctx, "edit_file", path="a.py", old_string="x = 1", new_string="y = 2", replace_all=True
    )
    assert not is_error
    assert (ctx.workspace.root / "a.py").read_text() == "y = 2\ny = 2\n"


async def test_edit_reports_missing_text(ctx: ToolContext) -> None:
    (ctx.workspace.root / "a.py").write_text("hello\n")
    await run(ctx, "read_file", path="a.py")
    content, is_error = await run(ctx, "edit_file", path="a.py", old_string="nope", new_string="x")
    assert is_error
    assert "not found" in content


async def test_edit_produces_diff_for_display(ctx: ToolContext) -> None:
    (ctx.workspace.root / "a.py").write_text("a = 1\n")
    registry = ToolRegistry(builtin_tools())
    await run(ctx, "read_file", path="a.py")
    prepared = registry.prepare(
        ToolUseBlock(
            id="t", name="edit_file", input={"path": "a.py", "old_string": "1", "new_string": "2"}
        )
    )
    output = await registry.run(prepared, ctx)
    assert output.display is not None
    assert "-a = 1" in output.display
    assert "+a = 2" in output.display


async def test_file_tools_refuse_paths_outside_workspace(ctx: ToolContext) -> None:
    content, is_error = await run(ctx, "write_file", path="../evil.txt", content="x")
    assert is_error
    assert "outside the workspace" in content


# --- search ---------------------------------------------------------------------------


async def test_grep_finds_matches_with_line_numbers(ctx: ToolContext) -> None:
    (ctx.workspace.root / "a.py").write_text("def foo():\n    return 1\n")
    (ctx.workspace.root / "b.txt").write_text("FOO here\n")
    content, _ = await run(ctx, "grep", pattern="foo", ignore_case=True)
    assert content.splitlines() == ["a.py:1: def foo():", "b.txt:1: FOO here"]
    content, _ = await run(ctx, "grep", pattern="foo", glob="*.py")
    assert content == "a.py:1: def foo():"


async def test_grep_invalid_regex_is_an_error(ctx: ToolContext) -> None:
    content, is_error = await run(ctx, "grep", pattern="(")
    assert is_error
    assert "Invalid regular expression" in content


async def test_list_files(ctx: ToolContext) -> None:
    (ctx.workspace.root / "src").mkdir()
    (ctx.workspace.root / "src/a.py").write_text("")
    (ctx.workspace.root / "README.md").write_text("")
    content, _ = await run(ctx, "list_files")
    assert content.splitlines() == ["README.md", "src/a.py"]


# --- shell ----------------------------------------------------------------------------


async def test_shell_reports_exit_code_and_output(ctx: ToolContext) -> None:
    content, is_error = await run(ctx, "run_shell", command="echo hi; echo err >&2; exit 3")
    assert is_error
    assert content.splitlines() == ["Exit code: 3", "hi", "err"]


async def test_shell_runs_in_workspace_with_extra_env(workspace: Workspace) -> None:
    ctx = ToolContext(workspace=workspace, env={"GREETING": "hello"})
    content, is_error = await run(ctx, "run_shell", command='pwd; echo "$GREETING"')
    assert not is_error
    assert content.splitlines()[1:] == [str(workspace.root), "hello"]


async def test_shell_timeout_kills_process(ctx: ToolContext) -> None:
    content, is_error = await run(ctx, "run_shell", command="sleep 30", timeout_seconds=1)
    assert is_error
    assert "timed out after 1 seconds" in content


def test_shell_assessment_uses_risk_classifier() -> None:
    registry = ToolRegistry(builtin_tools())
    read = registry.prepare(ToolUseBlock(id="1", name="run_shell", input={"command": "ls -la"}))
    assert read.assessment.effect is ToolEffect.READ
    write = registry.prepare(ToolUseBlock(id="2", name="run_shell", input={"command": "pytest -q"}))
    assert write.assessment.effect is ToolEffect.EXECUTE
    assert write.assessment.rule == Rule(frozenset({"run_shell:pytest"}), "'pytest' commands")
    both = registry.prepare(
        ToolUseBlock(id="4", name="run_shell", input={"command": "pytest && rm -r build"})
    )
    assert both.assessment.rule.label == "'pytest' and 'rm' commands"
    exact = registry.prepare(
        ToolUseBlock(id="5", name="run_shell", input={"command": "pytest > log.txt"})
    )
    assert exact.assessment.rule.keys == frozenset({"run_shell=pytest > log.txt"})
    danger = registry.prepare(ToolUseBlock(id="3", name="run_shell", input={"command": "rm -rf /"}))
    assert danger.assessment.dangerous


# --- registry -------------------------------------------------------------------------


def test_registry_rejects_unknown_tool_and_bad_args() -> None:
    registry = ToolRegistry(builtin_tools())
    with pytest.raises(ToolError, match="Unknown tool"):
        registry.prepare(ToolUseBlock(id="1", name="nope", input={}))
    with pytest.raises(ToolInputError, match="path"):
        registry.prepare(ToolUseBlock(id="2", name="read_file", input={}))
    with pytest.raises(ToolInputError, match="Extra inputs"):
        registry.prepare(ToolUseBlock(id="3", name="read_file", input={"path": "a", "x": 1}))


def test_tool_specs_are_clean_json_schema() -> None:
    specs = {s.name: s for s in ToolRegistry(builtin_tools()).specs()}
    schema = specs["edit_file"].input_schema
    assert schema["type"] == "object"
    assert schema["additionalProperties"] is False
    assert set(schema["required"]) == {"path", "old_string", "new_string"}
    assert "title" not in schema
    assert "title" not in schema["properties"]["path"]


def test_registry_fingerprint_is_stable_and_sensitive() -> None:
    a = ToolRegistry(builtin_tools()).fingerprint()
    b = ToolRegistry(builtin_tools()).fingerprint()
    c = ToolRegistry(builtin_tools()[:-1]).fingerprint()
    assert a == b
    assert a != c


def test_truncate_middle_keeps_head_and_tail() -> None:
    text = "".join(str(i % 10) for i in range(1000))
    out = truncate_middle(text, 100)
    assert out.startswith(text[:66])
    assert out.endswith(text[-34:])
    assert "omitted" in out
