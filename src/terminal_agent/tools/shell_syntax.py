"""Just enough shell syntax to classify a command: words, operators and redirects.

This follows bash's quoting rules (single quotes, double quotes, backslashes), because
the difference between ``;`` and ``";"`` is the difference between two commands and one
argument. It does not expand anything: variables, globs and substitutions stay as
written, and the classifier treats them as opaque.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

_ASSIGNMENT = re.compile(r"[A-Za-z_][A-Za-z0-9_]*=.*")
_OPERATOR_CHARS = ";&|<>"
_SEPARATOR_CHARS = frozenset(";&|")
_REDIRECTS = frozenset({">", ">>", ">|", "&>", "&>>", "<>", ">&", "<", "<<", "<<<", "<&"})


@dataclass(frozen=True, slots=True)
class _Token:
    text: str
    operator: bool = False
    expands: bool = False
    """The word has unquoted glob or brace characters, so the shell may turn it into
    other words, including file names that look like options (``--pre=sh``)."""


@dataclass(frozen=True, slots=True)
class Part:
    """One simple command of a list or pipeline."""

    assignments: tuple[str, ...]
    words: tuple[str, ...]
    expands: bool


@dataclass(frozen=True, slots=True)
class Parsed:
    parts: tuple[Part, ...]
    writes_files: bool
    """An output redirect to something other than /dev/null or another descriptor."""


def _tokenize(command: str) -> list[_Token] | None:
    """Split into words and operators the way the shell does, keeping track of what was
    quoted: ``";"`` is an argument, ``;`` a separator. None if a quote is left open."""
    tokens: list[_Token] = []
    chars: list[str] = []
    started = expands = False

    def end_word() -> None:
        nonlocal started, expands
        if started:
            tokens.append(_Token("".join(chars), expands=expands))
        chars.clear()
        started = expands = False

    i, n = 0, len(command)
    while i < n:
        c = command[i]
        if c == "'":
            close = command.find("'", i + 1)
            if close < 0:
                return None
            chars.append(command[i + 1 : close])
            started, i = True, close + 1
        elif c == '"':
            i += 1
            while i < n and command[i] != '"':
                if command[i] == "\\" and command[i + 1 : i + 2] in ('"', "\\", "$", "`"):
                    i += 1
                chars.append(command[i])
                i += 1
            if i >= n:
                return None
            started, i = True, i + 1
        elif c == "\\":
            if command[i + 1 : i + 2] not in ("", "\n"):  # backslash-newline joins lines
                chars.append(command[i + 1])
                started = True
            i += 2
        elif c in _OPERATOR_CHARS:
            end_word()
            close = i
            while close < n and command[close] in _OPERATOR_CHARS:
                close += 1
            tokens.append(_Token(command[i:close], operator=True))
            i = close
        elif c in " \t\n":
            end_word()
            if c == "\n":
                tokens.append(_Token(";", operator=True))
            i += 1
        else:
            chars.append(c)
            started = True
            expands = expands or c in "*?[{"
            i += 1
    end_word()
    return tokens


def parse(command: str) -> Parsed | None:
    """Split a command into simple commands, or None if it cannot be understood."""
    tokens = _tokenize(command)
    if tokens is None:
        return None
    parts: list[Part] = []
    words: list[_Token] = []
    writes_files = False
    i = 0
    while i < len(tokens):
        token = tokens[i]
        if not token.operator:
            words.append(token)
        elif set(token.text) <= _SEPARATOR_CHARS:  # ; & && | || |& ;;
            parts.append(_part(words))
            words = []
        elif token.text in _REDIRECTS:
            # An input redirect's file name stays a word: it is only read, and counting
            # it keeps `uniq < in out` recognisable as writing `out`.
            if ">" in token.text:
                target = tokens[i + 1] if i + 1 < len(tokens) else None
                if target is None or target.operator:
                    writes_files = True
                else:
                    writes_files |= not _harmless_output(token.text, target.text)
                    i += 1
        else:
            return None  # a run of operators such as ";<" that the shell reads as two
        i += 1
    parts.append(_part(words))
    return Parsed(tuple(p for p in parts if p.words or p.assignments), writes_files)


def _part(tokens: list[_Token]) -> Part:
    i = 0
    while i < len(tokens) and _ASSIGNMENT.fullmatch(tokens[i].text):
        i += 1
    return Part(
        assignments=tuple(t.text for t in tokens[:i]),
        words=tuple(t.text for t in tokens[i:]),
        expands=any(t.expands for t in tokens[i:]),
    )


def _harmless_output(operator: str, target: str) -> bool:
    if target == "/dev/null":
        return True
    # ">&2" duplicates a descriptor; ">&file" writes the file.
    return operator == ">&" and (target.isdigit() or target == "-")
