"""Deterministic providers for tests, demos and offline replays.

``ScriptedProvider`` returns pre-built completions in order and records every request
it received, so tests can assert on exactly what the agent sent. ``RecordingProvider``
wraps a real provider and writes each completion to a JSONL cassette that
:func:`load_cassette` turns back into a ``ScriptedProvider``.
"""

from __future__ import annotations

import json
from collections.abc import Callable, Iterable
from pathlib import Path
from typing import Any

from terminal_agent.domain import Message, StopReason, Usage
from terminal_agent.llm.base import (
    Completion,
    CompletionRequest,
    DeltaHandler,
    Provider,
    ProviderError,
    TextDelta,
)

type ScriptStep = Completion | Exception | Callable[[CompletionRequest], Completion]


class ScriptExhaustedError(ProviderError):
    pass


class ScriptedProvider:
    def __init__(
        self, steps: Iterable[ScriptStep], *, model: str = "scripted", name: str = "scripted"
    ) -> None:
        self._steps = list(steps)
        self._model = model
        self._name = name
        self.requests: list[CompletionRequest] = []

    @property
    def name(self) -> str:
        return self._name

    @property
    def model(self) -> str:
        return self._model

    @property
    def remaining(self) -> int:
        return len(self._steps)

    async def complete(
        self, request: CompletionRequest, on_delta: DeltaHandler | None = None
    ) -> Completion:
        self.requests.append(request)
        if not self._steps:
            raise ScriptExhaustedError("scripted provider has no more responses")
        step = self._steps.pop(0)
        if isinstance(step, Exception):
            raise step
        completion = step(request) if callable(step) else step
        if on_delta is not None and completion.message.text:
            on_delta(TextDelta(completion.message.text))
        return completion


class RecordingProvider:
    """Pass-through provider that appends every completion to a cassette file."""

    def __init__(self, inner: Provider, cassette: Path) -> None:
        self._inner = inner
        self._cassette = cassette

    @property
    def name(self) -> str:
        return self._inner.name

    @property
    def model(self) -> str:
        return self._inner.model

    async def complete(
        self, request: CompletionRequest, on_delta: DeltaHandler | None = None
    ) -> Completion:
        completion = await self._inner.complete(request, on_delta)
        with self._cassette.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(completion_to_record(completion)) + "\n")
        return completion


def completion_to_record(completion: Completion) -> dict[str, Any]:
    return {
        "message": completion.message.model_dump(mode="json"),
        "stop_reason": completion.stop_reason.value,
        "usage": completion.usage.model_dump(mode="json"),
        "model": completion.model,
        "stop_detail": completion.stop_detail,
    }


def completion_from_record(record: dict[str, Any]) -> Completion:
    return Completion(
        message=Message.model_validate(record["message"]),
        stop_reason=StopReason(record["stop_reason"]),
        usage=Usage.model_validate(record["usage"]),
        model=record["model"],
        stop_detail=record.get("stop_detail"),
    )


def load_cassette(path: Path) -> ScriptedProvider:
    lines = path.read_text(encoding="utf-8").splitlines()
    completions = [completion_from_record(json.loads(line)) for line in lines if line.strip()]
    model = completions[0].model if completions else "scripted"
    return ScriptedProvider(completions, model=model, name="replay")
