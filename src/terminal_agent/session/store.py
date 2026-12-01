"""Sessions saved as append-only JSONL files, one per session.

Each line is one typed record. Appending (rather than rewriting a file) means a crash
loses at most the line being written, and a truncated final line is tolerated on load.
The file is also a faithful audit log of what the agent did.

The system prompt is stored in the session so a resumed session sends byte-identical
system text: that keeps the prompt cache and earlier thinking blocks valid.
"""

from __future__ import annotations

import os
import re
import secrets
from collections.abc import Iterator, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Annotated, Literal, TextIO

from pydantic import BaseModel, ConfigDict, Field, TypeAdapter, ValidationError

from terminal_agent.domain import Message, Usage

_ID_PATTERN = re.compile(r"^\d{8}-\d{6}-[0-9a-f]{6}$")


class SessionError(Exception):
    pass


class _Record(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


class SessionMeta(_Record):
    id: str
    created_at: datetime
    workspace: str
    provider: str
    model: str
    system_prompt: str
    tools_fingerprint: str


class StartedRecord(_Record):
    type: Literal["started"] = "started"
    meta: SessionMeta


class ResumedRecord(_Record):
    type: Literal["resumed"] = "resumed"
    at: datetime
    provider: str
    model: str
    tools_fingerprint: str


class MessageRecord(_Record):
    type: Literal["message"] = "message"
    message: Message


class HistoryReplacedRecord(_Record):
    type: Literal["history_replaced"] = "history_replaced"
    reason: str
    messages: tuple[Message, ...]


class UsageRecord(_Record):
    type: Literal["usage"] = "usage"
    model: str
    usage: Usage
    cost: float | None


Record = Annotated[
    StartedRecord | ResumedRecord | MessageRecord | HistoryReplacedRecord | UsageRecord,
    Field(discriminator="type"),
]
_RECORD = TypeAdapter[Record](Record)


@dataclass(frozen=True, slots=True)
class LoadedSession:
    meta: SessionMeta
    messages: list[Message]
    usage: Usage
    cost: float | None
    tools_fingerprint: str
    """The fingerprint of the tool set the session last ran with."""


@dataclass(frozen=True, slots=True)
class SessionSummary:
    id: str
    created_at: datetime
    workspace: str
    model: str
    title: str
    messages: int


class SessionWriter:
    """Appends records to one session file. Implements the agent's history listener."""

    def __init__(self, path: Path) -> None:
        self.path = path
        self._fh: TextIO = path.open("a", encoding="utf-8")

    def write(self, record: Record) -> None:
        self._fh.write(record.model_dump_json() + "\n")
        self._fh.flush()

    def close(self) -> None:
        self._fh.close()

    # history-listener interface
    def on_append(self, message: Message) -> None:
        self.write(MessageRecord(message=message))

    def on_replace(self, messages: Sequence[Message], reason: str) -> None:
        self.write(HistoryReplacedRecord(reason=reason, messages=tuple(messages)))

    def on_usage(self, model: str, usage: Usage, cost: float | None) -> None:
        self.write(UsageRecord(model=model, usage=usage, cost=cost))


class SessionStore:
    def __init__(self, root: Path) -> None:
        self.root = root

    @staticmethod
    def default_root() -> Path:
        base = os.environ.get("XDG_DATA_HOME") or str(Path.home() / ".local" / "share")
        return Path(base) / "terminal-agent" / "sessions"

    @staticmethod
    def new_id(now: datetime | None = None) -> str:
        stamp = (now or datetime.now(UTC)).strftime("%Y%m%d-%H%M%S")
        return f"{stamp}-{secrets.token_hex(3)}"

    def path_for(self, session_id: str) -> Path:
        if not _ID_PATTERN.match(session_id):
            raise SessionError(f"{session_id!r} is not a valid session id")
        return self.root / f"{session_id}.jsonl"

    def create(self, meta: SessionMeta) -> SessionWriter:
        self.root.mkdir(parents=True, exist_ok=True)
        path = self.path_for(meta.id)
        if path.exists():
            raise SessionError(f"session {meta.id} already exists")
        writer = SessionWriter(path)
        writer.write(StartedRecord(meta=meta))
        return writer

    def resume(
        self, session_id: str, *, provider: str, model: str, tools_fingerprint: str
    ) -> tuple[LoadedSession, SessionWriter]:
        loaded = self.load(session_id)
        writer = SessionWriter(self.path_for(session_id))
        writer.write(
            ResumedRecord(
                at=datetime.now(UTC),
                provider=provider,
                model=model,
                tools_fingerprint=tools_fingerprint,
            )
        )
        return loaded, writer

    def load(self, session_id: str) -> LoadedSession:
        path = self.path_for(session_id)
        if not path.exists():
            raise SessionError(f"no session {session_id} in {self.root}")
        meta: SessionMeta | None = None
        messages: list[Message] = []
        usage = Usage()
        cost: float | None = 0.0
        fingerprint = ""
        for record in _read_records(path):
            match record:
                case StartedRecord(meta=m):
                    meta, fingerprint = m, m.tools_fingerprint
                case ResumedRecord(tools_fingerprint=fp):
                    fingerprint = fp
                case MessageRecord(message=message):
                    messages.append(message)
                case HistoryReplacedRecord(messages=replacement):
                    messages = list(replacement)
                case UsageRecord(usage=u, cost=c):
                    usage = usage + u
                    cost = None if cost is None or c is None else cost + c
        if meta is None:
            raise SessionError(f"{path} has no start record")
        return LoadedSession(meta, messages, usage, cost, fingerprint)

    def summaries(self, limit: int = 20) -> list[SessionSummary]:
        if not self.root.is_dir():
            return []
        paths = sorted(self.root.glob("*.jsonl"), reverse=True)[:limit]
        summaries = []
        for path in paths:
            try:
                loaded = self.load(path.stem)
            except SessionError:
                continue
            summaries.append(
                SessionSummary(
                    id=loaded.meta.id,
                    created_at=loaded.meta.created_at,
                    workspace=loaded.meta.workspace,
                    model=loaded.meta.model,
                    title=_title(loaded.messages),
                    messages=len(loaded.messages),
                )
            )
        return summaries

    def latest_for(self, workspace: Path) -> str | None:
        target = str(workspace.resolve())
        for summary in self.summaries(limit=200):
            if summary.workspace == target:
                return summary.id
        return None


def _read_records(path: Path) -> Iterator[Record]:
    lines = path.read_text(encoding="utf-8").splitlines()
    for number, line in enumerate(lines, start=1):
        if not line.strip():
            continue
        try:
            yield _RECORD.validate_json(line)
        except ValidationError as exc:
            if number == len(lines):
                return  # a crash mid-write leaves a partial last line; drop it
            raise SessionError(f"{path}:{number} is corrupt: {exc}") from exc


def _title(messages: Sequence[Message]) -> str:
    for message in messages:
        if message.role == "user" and message.text.strip():
            first_line = message.text.strip().splitlines()[0]
            return first_line[:80]
    return "(empty)"
