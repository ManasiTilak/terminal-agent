"""Asks the user to approve a tool call in the terminal."""

from __future__ import annotations

from prompt_toolkit import PromptSession
from rich.console import Console
from rich.markup import escape
from rich.panel import Panel

from terminal_agent.permissions import Answer, ApprovalRequest, ApprovalResponse

_CHOICES = {"y": Answer.ONCE, "yes": Answer.ONCE, "a": Answer.ALWAYS, "always": Answer.ALWAYS}


class TerminalApprover:
    def __init__(self, console: Console) -> None:
        self._console = console
        self._prompt: PromptSession[str] = PromptSession()

    async def approve(self, request: ApprovalRequest) -> ApprovalResponse:
        assessment = request.assessment
        body = [f"[bold]{escape(assessment.summary)}[/]"]
        body += [f"[red]⚠ {escape(w)}[/]" for w in assessment.warnings]
        body.append(f"[dim]{escape(request.reason)}[/]")
        self._console.print(
            Panel("\n".join(body), title=f"Allow {escape(request.tool_name)}?", expand=False)
        )
        always = (
            ""
            if assessment.dangerous
            else f" / [a]lways allow {assessment.rule.label} this session"
        )
        question = f"  [y]es{always} / [n]o / [f] no, with feedback: "
        while True:
            try:
                answer = (await self._prompt.prompt_async(question)).strip().lower()
            except (KeyboardInterrupt, EOFError):
                return ApprovalResponse(Answer.DENY)
            if answer in _CHOICES and not (
                assessment.dangerous and _CHOICES[answer] is Answer.ALWAYS
            ):
                return ApprovalResponse(_CHOICES[answer])
            if answer in {"n", "no", ""}:
                return ApprovalResponse(Answer.DENY)
            if answer in {"f", "feedback"}:
                try:
                    feedback = await self._prompt.prompt_async("  Feedback for the agent: ")
                except (KeyboardInterrupt, EOFError):
                    feedback = ""
                return ApprovalResponse(Answer.DENY, feedback.strip() or None)
