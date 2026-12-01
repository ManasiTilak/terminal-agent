"""Composition root, CLI and eval runner, end to end with a scripted model."""

from __future__ import annotations

from pathlib import Path

import pytest

from terminal_agent import bootstrap
from terminal_agent.agent import CollectingSink
from terminal_agent.cli.main import main
from terminal_agent.config import ConfigError, Settings
from terminal_agent.domain import Message, TextBlock, ThinkingBlock
from terminal_agent.evals.report import render_markdown, summary_line
from terminal_agent.evals.runner import run_task, self_test
from terminal_agent.evals.tasks import load_tasks
from terminal_agent.llm import Provider
from terminal_agent.llm.scripted import ScriptedProvider
from terminal_agent.permissions import ScriptedApprover
from terminal_agent.session import SessionError, SessionStore
from terminal_agent.tools import builtin_tools
from tests.helpers import call, completion

TASKS = Path(__file__).parent.parent / "evals" / "tasks"


async def test_runtime_creates_and_resumes_sessions(tmp_path: Path) -> None:
    ws = tmp_path / "ws"
    ws.mkdir()
    (ws / "AGENTS.md").write_text("Always use tabs.")
    store = SessionStore(tmp_path / "sessions")
    reply = completion(ThinkingBlock(thinking="t", signature="s"), "Hello!")

    async with bootstrap.open_runtime(
        Settings(),
        workspace=ws,
        approver=ScriptedApprover([]),
        sink=CollectingSink(),
        store=store,
        provider=ScriptedProvider([reply]),
    ) as runtime:
        await runtime.agent.run_turn("hi")
        session_id = runtime.session_id
        system_prompt = runtime.agent.system_prompt
    assert "Always use tabs." in system_prompt
    assert str(ws.resolve()) in system_prompt

    second = ScriptedProvider([completion("Again.")])
    async with bootstrap.open_runtime(
        Settings(),
        workspace=ws,
        approver=ScriptedApprover([]),
        sink=CollectingSink(),
        store=store,
        resume=session_id,
        provider=second,
    ) as runtime:
        assert runtime.agent.system_prompt == system_prompt  # stored, not rebuilt
        assert runtime.agent.usage.calls == 0
        assert runtime.agent.usage.usage.input_tokens == 100  # restored totals
        await runtime.agent.run_turn("again")
    sent = second.requests[0].messages
    assert [m.text for m in sent] == ["hi", "Hello!", "again"]
    assert isinstance(sent[1].content[0], ThinkingBlock)  # same tools: thinking kept


async def test_resume_with_changed_tools_drops_thinking(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ws = tmp_path / "ws"
    ws.mkdir()
    store = SessionStore(tmp_path / "sessions")
    reply = completion(ThinkingBlock(thinking="t", signature="s"), "Hello!")
    async with bootstrap.open_runtime(
        Settings(), workspace=ws, approver=ScriptedApprover([]), sink=CollectingSink(),
        store=store, provider=ScriptedProvider([reply]),
    ) as runtime:  # fmt: skip
        await runtime.agent.run_turn("hi")
        session_id = runtime.session_id

    monkeypatch.setattr(bootstrap, "builtin_tools", lambda: builtin_tools()[:-1])
    second = ScriptedProvider([completion("Again.")])
    async with bootstrap.open_runtime(
        Settings(), workspace=ws, approver=ScriptedApprover([]), sink=CollectingSink(),
        store=store, resume=session_id, provider=second,
    ) as runtime:  # fmt: skip
        assert any("tool set changed" in n for n in runtime.notices)
        await runtime.agent.run_turn("again")
    assert second.requests[0].messages[1] == Message(
        role="assistant", content=(TextBlock(text="Hello!"),)
    )


async def test_resume_from_another_workspace_is_refused(tmp_path: Path) -> None:
    store = SessionStore(tmp_path / "sessions")
    a, b = tmp_path / "a", tmp_path / "b"
    a.mkdir()
    b.mkdir()
    async with bootstrap.open_runtime(
        Settings(), workspace=a, approver=ScriptedApprover([]), sink=CollectingSink(),
        store=store, provider=ScriptedProvider([]),
    ) as runtime:  # fmt: skip
        session_id = runtime.session_id
    with pytest.raises(SessionError, match="belongs to"):
        async with bootstrap.open_runtime(
            Settings(), workspace=b, approver=ScriptedApprover([]), sink=CollectingSink(),
            store=store, resume=session_id, provider=ScriptedProvider([]),
        ):  # fmt: skip
            pass


async def test_failed_mcp_server_is_reported_and_skipped(tmp_path: Path) -> None:
    settings = Settings(mcp_servers={"broken": {"command": str(tmp_path / "no-such-server")}})
    provider = ScriptedProvider([completion("ok")])
    async with bootstrap.open_runtime(
        settings, workspace=tmp_path, approver=ScriptedApprover([]), sink=CollectingSink(),
        store=SessionStore(tmp_path / "sessions"), provider=provider,
    ) as runtime:  # fmt: skip
        assert any("MCP server 'broken' failed to start" in n for n in runtime.notices)
        await runtime.agent.run_turn("hi")
    sent = {spec.name for spec in provider.requests[0].tools}
    assert sent == {tool.name for tool in builtin_tools()}


def test_missing_api_key_is_a_config_error_not_a_crash() -> None:
    with pytest.raises(ConfigError, match="ANTHROPIC_API_KEY is not set"):
        bootstrap.build_provider(Settings(), env={})
    assert bootstrap.build_provider(Settings(), env={"ANTHROPIC_API_KEY": "k"}).name == "anthropic"
    openai = Settings(provider="openai", model="gpt-x")
    with pytest.raises(ConfigError, match="OPENAI_API_KEY is not set"):
        bootstrap.build_provider(openai, env={})
    local = Settings(provider="openai", model="llama", openai={"base_url": "http://localhost:1"})
    assert bootstrap.build_provider(local, env={}).model == "llama"


# --- CLI ------------------------------------------------------------------------------


def scripted_cli(monkeypatch: pytest.MonkeyPatch, provider: Provider) -> None:
    monkeypatch.setattr(bootstrap, "build_provider", lambda settings, env=None: provider)


def test_print_mode_writes_answer_to_stdout(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    ws = tmp_path / "ws"
    ws.mkdir()
    scripted_cli(monkeypatch, ScriptedProvider([completion("The answer is 42.")]))
    code = main(["-p", "what is the answer?", "--workspace", str(ws)])
    out = capsys.readouterr().out
    assert code == 0
    assert out.strip().endswith("The answer is 42.")

    (summary,) = SessionStore(SessionStore.default_root()).summaries()
    assert summary.title == "what is the answer?"
    assert main(["sessions"]) == 0
    assert summary.id in capsys.readouterr().out


def test_print_mode_refuses_writes_without_a_mode(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ws = tmp_path / "ws"
    ws.mkdir()
    provider = ScriptedProvider(
        [completion(call("write_file", path="x.txt", content="x")), completion("Could not.")]
    )
    scripted_cli(monkeypatch, provider)
    assert main(["-p", "write x", "--workspace", str(ws)]) == 0
    assert not (ws / "x.txt").exists()
    scripted_cli(
        monkeypatch,
        ScriptedProvider(
            [completion(call("write_file", path="x.txt", content="x")), completion("Done.")]
        ),
    )
    assert main(["-p", "write x", "--workspace", str(ws), "--mode", "accept-edits"]) == 0
    assert (ws / "x.txt").read_text() == "x"


def test_cli_reports_bad_input_with_exit_code_2(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert main(["--resume", "nope", "--workspace", str(tmp_path)]) == 2
    assert main(["--config", str(tmp_path / "missing.toml")]) == 2
    assert main(["eval", "--tasks", str(tmp_path / "none"), "--self-test"]) == 2
    assert "does not exist" in capsys.readouterr().err


# --- evals ----------------------------------------------------------------------------


async def test_eval_run_passes_when_the_agent_solves_the_task(tmp_path: Path) -> None:
    (task,) = load_tasks(TASKS, {"10-find-the-writer"})
    provider = ScriptedProvider(
        [
            completion(call("grep", pattern="INSERT INTO orders ")),
            completion(call("write_file", path="ANSWER.txt", content="billing.ledger._persist\n")),
            completion("Done."),
        ]
    )
    result = await run_task(
        task,
        settings=Settings(),
        store=SessionStore(tmp_path / "t"),
        provider_factory=lambda _t: provider,
    )
    assert result.passed, result.check_output
    assert result.status == "completed"
    assert result.steps == 3
    assert result.tool_calls == 2


async def test_eval_run_fails_when_the_agent_does_nothing(tmp_path: Path) -> None:
    (task,) = load_tasks(TASKS, {"10-find-the-writer"})
    result = await run_task(
        task,
        settings=Settings(),
        store=SessionStore(tmp_path / "t"),
        provider_factory=lambda _t: ScriptedProvider([completion("No idea.")]),
    )
    assert not result.passed
    assert "ANSWER.txt exists" in result.check_output
    report = render_markdown([result], model="m", provider="p")
    assert "**FAIL**" in report
    assert summary_line([result]).startswith("0/1 passed (0%)")


@pytest.mark.slow
@pytest.mark.parametrize("task", load_tasks(TASKS), ids=lambda t: t.id)
async def test_every_task_checker_is_valid(task: object) -> None:
    from terminal_agent.evals.tasks import EvalTask

    assert isinstance(task, EvalTask)
    result = await self_test(task)
    assert result.fails_unsolved, "the check passes before the task is done"
    assert result.passes_solved, result.detail
