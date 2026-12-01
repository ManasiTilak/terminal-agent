"""The system prompt.

Built once when a session starts and stored with the session, never rebuilt
mid-session: any byte change would invalidate the prompt cache and, on Anthropic,
every earlier thinking block.
"""

from __future__ import annotations

import platform
from datetime import date
from pathlib import Path

PROJECT_NOTES_FILES = ("AGENTS.md", "CLAUDE.md")
MAX_PROJECT_NOTES_CHARS = 20_000

_BASE = """\
You are a coding agent working in a terminal on the user's machine. You help with \
software engineering tasks by reading code, editing files and running commands in the \
workspace below.

How to work:
- Investigate before changing anything: find the relevant code with grep and \
list_files, and read files before editing them.
- Make the smallest change that fully solves the task, in the style of the surrounding \
code. Do not reformat or refactor unrelated code.
- Prefer edit_file for changes to existing files; use write_file for new files or full \
rewrites.
- After changing code, verify it: run the relevant tests, type checks or the program \
itself. If verification fails, fix the cause rather than the symptom.
- Never weaken or delete tests to make them pass unless the user asks.
- Commands that need approval may be declined. If that happens, adapt; do not retry \
the same command.
- When the task is done, reply with a short summary of what changed and how you \
verified it. If something is unfinished or uncertain, say so plainly.

Environment:
- Workspace root: {workspace}
- Platform: {platform}
- Date: {today}"""

_NOTES = """

Project notes from {name} (written by the project's maintainers):
<project-notes>
{notes}
</project-notes>"""


def build_system_prompt(workspace: Path, today: date | None = None) -> str:
    prompt = _BASE.format(
        workspace=workspace,
        platform=f"{platform.system()} {platform.release()}",
        today=(today or date.today()).isoformat(),
    )
    notes = _project_notes(workspace)
    if notes is not None:
        name, text = notes
        prompt += _NOTES.format(name=name, notes=text)
    return prompt


def _project_notes(workspace: Path) -> tuple[str, str] | None:
    for name in PROJECT_NOTES_FILES:
        path = workspace / name
        if not path.is_file():
            continue
        try:
            text = path.read_text(encoding="utf-8").strip()
        except (OSError, UnicodeDecodeError):
            continue
        if len(text) > MAX_PROJECT_NOTES_CHARS:
            text = text[:MAX_PROJECT_NOTES_CHARS] + "\n[... truncated]"
        return name, text
    return None
