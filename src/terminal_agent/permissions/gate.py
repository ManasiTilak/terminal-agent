"""Combines the policy with an :class:`Approver` that asks the user when needed."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from terminal_agent.permissions.policy import PermissionMode, Verdict, decide
from terminal_agent.tools import Assessment


class Answer(StrEnum):
    ONCE = "once"
    ALWAYS = "always"
    """Allow, and allow calls with the same rule key for the rest of the session."""
    DENY = "deny"


@dataclass(frozen=True, slots=True)
class ApprovalRequest:
    tool_name: str
    assessment: Assessment
    reason: str


@dataclass(frozen=True, slots=True)
class ApprovalResponse:
    answer: Answer
    feedback: str | None = None
    """Optional words for the model, such as "use pytest -x instead"."""


class Approver(Protocol):
    async def approve(self, request: ApprovalRequest) -> ApprovalResponse: ...


@dataclass(frozen=True, slots=True)
class Authorization:
    allowed: bool
    message: str
    """Why it was refused (sent to the model), or why it was allowed (for logs)."""


class PermissionGate:
    def __init__(self, mode: PermissionMode, approver: Approver) -> None:
        self.mode = mode
        self._approver = approver
        self._session_rules: set[str] = set()

    @property
    def session_rules(self) -> frozenset[str]:
        return frozenset(self._session_rules)

    async def authorize(self, tool_name: str, assessment: Assessment) -> Authorization:
        decision = decide(self.mode, assessment, self.session_rules)
        if decision.verdict is Verdict.ALLOW:
            return Authorization(True, decision.reason)
        if decision.verdict is Verdict.DENY:
            return Authorization(False, f"Not permitted: {decision.reason}.")

        response = await self._approver.approve(
            ApprovalRequest(tool_name, assessment, decision.reason)
        )
        if response.answer is Answer.DENY:
            message = "The user declined this tool call."
            if response.feedback:
                message += f" Their feedback: {response.feedback}"
            return Authorization(False, message)
        if response.answer is Answer.ALWAYS and not assessment.dangerous:
            self._session_rules |= assessment.rule.keys
        return Authorization(True, "approved by the user")


class ScriptedApprover:
    """Answers from a fixed list; for tests and headless runs."""

    def __init__(self, answers: list[ApprovalResponse]) -> None:
        self._answers = list(answers)
        self.requests: list[ApprovalRequest] = []

    async def approve(self, request: ApprovalRequest) -> ApprovalResponse:
        self.requests.append(request)
        if not self._answers:
            return ApprovalResponse(Answer.DENY, "no scripted answer left")
        return self._answers.pop(0)


class DenyingApprover:
    """For non-interactive runs: anything that would need a prompt is refused."""

    def __init__(self, hint: str = "") -> None:
        self._hint = hint
        self.requests: list[ApprovalRequest] = []

    async def approve(self, request: ApprovalRequest) -> ApprovalResponse:
        self.requests.append(request)
        feedback = "This run is non-interactive, so calls that need approval are refused."
        if self._hint:
            feedback += f" {self._hint}"
        return ApprovalResponse(Answer.DENY, feedback)
