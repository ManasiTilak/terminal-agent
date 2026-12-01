from __future__ import annotations

import pytest

from terminal_agent.permissions import (
    Answer,
    ApprovalResponse,
    DenyingApprover,
    PermissionGate,
    PermissionMode,
    ScriptedApprover,
    Verdict,
    decide,
)
from terminal_agent.tools import Assessment, Rule, ToolEffect


def assess(
    effect: ToolEffect, *, dangerous: bool = False, key: str = "k", keys: set[str] | None = None
) -> Assessment:
    rule = Rule(frozenset(keys or {key}), "label")
    return Assessment(effect, "summary", rule, ("risky",) if dangerous else (), dangerous)


R, W, X, E = ToolEffect.READ, ToolEffect.WRITE, ToolEffect.EXECUTE, ToolEffect.EXTERNAL
A, Q, D = Verdict.ALLOW, Verdict.ASK, Verdict.DENY

# mode -> expected verdict for (read, write, execute, external)
MATRIX = {
    PermissionMode.READ_ONLY: (A, D, D, D),
    PermissionMode.DEFAULT: (A, Q, Q, Q),
    PermissionMode.ACCEPT_EDITS: (A, A, Q, Q),
    PermissionMode.FULL_AUTO: (A, A, A, A),
}


@pytest.mark.parametrize("mode", list(PermissionMode))
def test_policy_matrix(mode: PermissionMode) -> None:
    got = tuple(decide(mode, assess(effect)).verdict for effect in (R, W, X, E))
    assert got == MATRIX[mode]


@pytest.mark.parametrize("mode", [m for m in PermissionMode if m is not PermissionMode.READ_ONLY])
def test_dangerous_calls_always_ask(mode: PermissionMode) -> None:
    decision = decide(mode, assess(X, dangerous=True), frozenset({"k"}))
    assert decision.verdict is Verdict.ASK
    assert "dangerous" in decision.reason


def test_read_only_denies_dangerous_without_asking() -> None:
    assert decide(PermissionMode.READ_ONLY, assess(X, dangerous=True)).verdict is Verdict.DENY


def test_session_rule_allows_matching_key_only() -> None:
    rules = frozenset({"run_shell:pytest"})
    assert decide(PermissionMode.DEFAULT, assess(X, key="run_shell:pytest"), rules).verdict is A
    assert decide(PermissionMode.DEFAULT, assess(X, key="run_shell:rm"), rules).verdict is Q


def test_session_rule_must_cover_every_key() -> None:
    rules = frozenset({"run_shell:pytest"})
    both = assess(X, keys={"run_shell:pytest", "run_shell:rm"})
    assert decide(PermissionMode.DEFAULT, both, rules).verdict is Q
    assert decide(PermissionMode.DEFAULT, both, rules | {"run_shell:rm"}).verdict is A


def test_rule_needs_a_key() -> None:
    with pytest.raises(ValueError, match="at least one key"):
        Rule(frozenset(), "nothing")


async def test_gate_remembers_always_answers() -> None:
    approver = ScriptedApprover([ApprovalResponse(Answer.ALWAYS)])
    gate = PermissionGate(PermissionMode.DEFAULT, approver)
    first = await gate.authorize("run_shell", assess(X, key="run_shell:pytest"))
    second = await gate.authorize("run_shell", assess(X, key="run_shell:pytest"))
    assert first.allowed
    assert second.allowed
    assert len(approver.requests) == 1


async def test_gate_never_remembers_dangerous_calls() -> None:
    approver = ScriptedApprover([ApprovalResponse(Answer.ALWAYS), ApprovalResponse(Answer.DENY)])
    gate = PermissionGate(PermissionMode.DEFAULT, approver)
    assert (await gate.authorize("run_shell", assess(X, dangerous=True))).allowed
    assert not (await gate.authorize("run_shell", assess(X, dangerous=True))).allowed
    assert gate.session_rules == frozenset()


async def test_gate_passes_feedback_to_the_model() -> None:
    approver = ScriptedApprover([ApprovalResponse(Answer.DENY, "use pytest -x")])
    gate = PermissionGate(PermissionMode.DEFAULT, approver)
    auth = await gate.authorize("run_shell", assess(X))
    assert not auth.allowed
    assert "use pytest -x" in auth.message


async def test_gate_does_not_prompt_for_allowed_or_denied_calls() -> None:
    approver = ScriptedApprover([])
    assert (
        await PermissionGate(PermissionMode.DEFAULT, approver).authorize("t", assess(R))
    ).allowed
    denied = await PermissionGate(PermissionMode.READ_ONLY, approver).authorize("t", assess(W))
    assert not denied.allowed
    assert approver.requests == []


async def test_denying_approver_explains_itself() -> None:
    gate = PermissionGate(PermissionMode.DEFAULT, DenyingApprover("Use --mode full-auto."))
    auth = await gate.authorize("write_file", assess(W))
    assert not auth.allowed
    assert "non-interactive" in auth.message
    assert "--mode full-auto" in auth.message
