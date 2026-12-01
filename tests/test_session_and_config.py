from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

import pytest

from terminal_agent.config import ConfigError, Settings, load_settings
from terminal_agent.domain import Message, TextBlock, ThinkingBlock, Usage
from terminal_agent.llm.pricing import Price, PriceBook, UsageTracker
from terminal_agent.permissions import PermissionMode
from terminal_agent.session import SessionError, SessionMeta, SessionStore


def meta(store: SessionStore, workspace: str = "/ws") -> SessionMeta:
    return SessionMeta(
        id=store.new_id(),
        created_at=datetime.now(UTC),
        workspace=workspace,
        provider="scripted",
        model="m",
        system_prompt="SYSTEM",
        tools_fingerprint="fp1",
    )


# --- sessions -------------------------------------------------------------------------


def test_session_round_trip(tmp_path: Path) -> None:
    store = SessionStore(tmp_path)
    m = meta(store)
    writer = store.create(m)
    assistant = Message(
        role="assistant",
        content=(ThinkingBlock(thinking="hmm", signature="sig"), TextBlock(text="hi")),
    )
    writer.on_append(Message.user_text("hello"))
    writer.on_append(assistant)
    writer.on_usage("m", Usage(input_tokens=10, output_tokens=5), 0.01)
    writer.on_usage("m", Usage(input_tokens=1), 0.02)
    writer.close()

    loaded = store.load(m.id)
    assert loaded.meta == m
    assert loaded.messages == [Message.user_text("hello"), assistant]
    assert loaded.usage == Usage(input_tokens=11, output_tokens=5)
    assert loaded.cost == pytest.approx(0.03)


def test_history_replacement_and_resume_fingerprint(tmp_path: Path) -> None:
    store = SessionStore(tmp_path)
    m = meta(store)
    writer = store.create(m)
    writer.on_append(Message.user_text("one"))
    writer.on_replace([Message.user_text("summary")], "compaction")
    writer.on_append(Message.user_text("two"))
    writer.close()
    loaded, writer = store.resume(m.id, provider="p", model="m2", tools_fingerprint="fp2")
    writer.close()
    assert [msg.text for msg in loaded.messages] == ["summary", "two"]
    assert loaded.tools_fingerprint == "fp1"
    assert store.load(m.id).tools_fingerprint == "fp2"


def test_truncated_last_line_is_tolerated(tmp_path: Path) -> None:
    store = SessionStore(tmp_path)
    m = meta(store)
    writer = store.create(m)
    writer.on_append(Message.user_text("kept"))
    writer.close()
    with store.path_for(m.id).open("a") as fh:
        fh.write('{"type": "message", "message": {"role": "us')
    assert [msg.text for msg in store.load(m.id).messages] == ["kept"]


def test_corrupt_middle_line_is_an_error(tmp_path: Path) -> None:
    store = SessionStore(tmp_path)
    m = meta(store)
    store.create(m).close()
    path = store.path_for(m.id)
    path.write_text(path.read_text() + "not json\n" + '{"type": "usage"}\n')
    with pytest.raises(SessionError, match="corrupt"):
        store.load(m.id)


def test_session_ids_are_validated(tmp_path: Path) -> None:
    store = SessionStore(tmp_path)
    with pytest.raises(SessionError):
        store.path_for("../../etc/passwd")


def test_summaries_and_latest(tmp_path: Path) -> None:
    store = SessionStore(tmp_path)
    older = meta(store, "/a").model_copy(update={"id": "20260101-000000-aaaaaa"})
    newer = meta(store, "/a").model_copy(update={"id": "20260102-000000-bbbbbb"})
    for m in (older, newer):
        w = store.create(m)
        w.on_append(Message.user_text(f"task for {m.id}\nmore"))
        w.close()
    summaries = store.summaries()
    assert [s.id for s in summaries] == [newer.id, older.id]
    assert summaries[0].title == f"task for {newer.id}"
    assert store.latest_for(Path("/a")) == newer.id
    assert store.latest_for(Path("/elsewhere")) is None


# --- config ---------------------------------------------------------------------------


def test_defaults_without_a_config_file() -> None:
    settings = load_settings()
    assert settings.provider == "anthropic"
    assert settings.resolved_model == "claude-opus-5-5"
    assert settings.permission_mode is PermissionMode.DEFAULT


def test_config_file_and_overrides(tmp_path: Path) -> None:
    path = tmp_path / "config.toml"
    path.write_text(
        'permission_mode = "accept-edits"\n'
        '[anthropic]\neffort = "xhigh"\n'
        '[pricing."my-model"]\ninput = 1.0\noutput = 2.0\n'
        '[mcp_servers.files]\ncommand = "npx"\nargs = ["-y", "server"]\n'
    )
    settings = load_settings(path, {"model": "my-model", "provider": None})
    assert settings.permission_mode is PermissionMode.ACCEPT_EDITS
    assert settings.anthropic.effort == "xhigh"
    assert settings.resolved_model == "my-model"
    assert settings.pricing["my-model"].to_price() == Price(1.0, 2.0, 0.0, 0.0)
    assert settings.mcp_servers["files"].args == ["-y", "server"]


@pytest.mark.parametrize(
    "toml",
    [
        "permision_mode = 'default'\n",  # typo: unknown keys are errors
        "[context]\ncompact_at_tokens = 5\n",
        "[mcp_servers.x]\nargs = []\n",  # neither command nor url
        "provider = 'openai'\n",  # openai needs an explicit model
        "this is not toml",
    ],
)
def test_invalid_config_fails_loudly(tmp_path: Path, toml: str) -> None:
    path = tmp_path / "config.toml"
    path.write_text(toml)
    with pytest.raises(ConfigError):
        load_settings(path)


def test_explicit_missing_config_is_an_error(tmp_path: Path) -> None:
    with pytest.raises(ConfigError, match="does not exist"):
        load_settings(tmp_path / "missing.toml")


def test_settings_are_immutable() -> None:
    with pytest.raises(ValueError, match="frozen"):
        Settings().provider = "openai"  # type: ignore[misc]


# --- pricing --------------------------------------------------------------------------


def test_cost_uses_all_token_classes() -> None:
    price = Price(input=4.0, output=20.0, cache_read=0.2, cache_write=5.0)
    usage = Usage(
        input_tokens=1_000_000,
        output_tokens=100_000,
        cache_read_tokens=2_000_000,
        cache_write_tokens=10_000,
    )
    assert price.cost(usage) == pytest.approx(4.0 + 2.0 + 0.4 + 0.05)


def test_unknown_model_makes_session_cost_unknown() -> None:
    tracker = UsageTracker(PriceBook())
    assert tracker.record("claude-opus-5-5", Usage(input_tokens=1_000_000)) == pytest.approx(4.0)
    assert tracker.record("mystery-model", Usage(input_tokens=10)) is None
    assert tracker.cost is None
    assert tracker.usage.input_tokens == 1_000_010
    assert tracker.calls == 2


def test_price_overrides() -> None:
    book = PriceBook({"claude-opus-5-5": Price(1, 1, 0, 0)})
    assert book.cost("claude-opus-5-5", Usage(output_tokens=1_000_000)) == pytest.approx(1.0)
