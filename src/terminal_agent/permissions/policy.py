"""Permission modes and the rules that map a tool call to allow, ask or deny.

The policy is a pure function of the mode, the call's :class:`Assessment` and the
rules the user granted earlier in the session. It never prompts and never runs
anything, which is what makes it exhaustively testable.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum

from terminal_agent.tools import Assessment, ToolEffect


class PermissionMode(StrEnum):
    READ_ONLY = "read-only"
    """Only reads. Writes, commands and MCP tools are refused without asking."""
    DEFAULT = "default"
    """Reads run freely; every write, command and MCP call asks first."""
    ACCEPT_EDITS = "accept-edits"
    """Reads and file edits run freely; commands and MCP calls ask."""
    FULL_AUTO = "full-auto"
    """Everything runs without asking, except calls flagged as dangerous."""


class Verdict(StrEnum):
    ALLOW = "allow"
    ASK = "ask"
    DENY = "deny"


@dataclass(frozen=True, slots=True)
class Decision:
    verdict: Verdict
    reason: str


_AUTO_ALLOWED: dict[PermissionMode, frozenset[ToolEffect]] = {
    PermissionMode.READ_ONLY: frozenset({ToolEffect.READ}),
    PermissionMode.DEFAULT: frozenset({ToolEffect.READ}),
    PermissionMode.ACCEPT_EDITS: frozenset({ToolEffect.READ, ToolEffect.WRITE}),
    PermissionMode.FULL_AUTO: frozenset(ToolEffect),
}


def decide(
    mode: PermissionMode, assessment: Assessment, session_rules: frozenset[str] = frozenset()
) -> Decision:
    if mode is PermissionMode.READ_ONLY and assessment.effect is not ToolEffect.READ:
        return Decision(Verdict.DENY, "read-only mode allows only reading tools")
    if assessment.dangerous:
        return Decision(Verdict.ASK, "flagged as dangerous: " + "; ".join(assessment.warnings))
    if assessment.effect in _AUTO_ALLOWED[mode]:
        return Decision(Verdict.ALLOW, f"{assessment.effect} is allowed in {mode} mode")
    if assessment.rule.keys <= session_rules:
        return Decision(Verdict.ALLOW, f"allowed for this session ({assessment.rule.label})")
    return Decision(Verdict.ASK, f"{assessment.effect} needs approval in {mode} mode")
