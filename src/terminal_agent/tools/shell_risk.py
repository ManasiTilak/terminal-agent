"""Classify shell commands before they run.

This is a guard rail, not a sandbox. It answers three questions for the permission
layer:

* Is the command plainly read-only? Then it may run without a prompt in default mode.
* Does it look destructive? Then it is never approved automatically.
* Which command words would an "always allow" answer cover?

The read-only check is an allowlist. A command qualifies only when every part of it is
a known reading program called without an option that writes files or runs other
programs, and the whole has no command substitution, output redirect or environment
override. Anything the parser does not understand needs approval.

The destructive check is a list of patterns. A model that wants to get around it can,
for example by writing a script and running that; the README says so plainly.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass

from terminal_agent.tools.shell_syntax import Part, parse

_DANGEROUS: tuple[tuple[re.Pattern[str], str], ...] = tuple(
    (re.compile(pattern), reason)
    for pattern, reason in (
        (r"\brm\s+(-[a-zA-Z]*[rRf][a-zA-Z]*\s+)+(/|~|\$HOME|\*|\.\.?)(\s|/?$)",
         "recursive delete of a root, home or whole directory"),
        (r"\bsudo\b|\bdoas\b", "runs as root"),
        (r"\bmkfs(\.\w+)?\b|\bfdisk\b|\bparted\b", "formats or partitions disks"),
        (r"\bdd\b[^|;&]*\bof=", "dd writing to a file or device"),
        (r">\s*/dev/(sd|nvme|disk|hd)", "writes to a raw disk device"),
        (r":\(\)\s*\{.*\};\s*:", "fork bomb"),
        (r"\b(curl|wget)\b[^|;&]*\|\s*(sudo\s+)?(ba|z|da)?sh\b", "pipes a download into a shell"),
        (r"\bchmod\s+(-[a-zA-Z]*R[a-zA-Z]*\s+)?0?777\b", "makes files world-writable"),
        (r"\bchown\s+-[a-zA-Z]*R", "recursive ownership change"),
        (r"\bgit\s+push\b[^;&|]*(\s--force\b|\s-f\b|\s--force-with-lease\b|\s\+\S)",
         "force push"),
        (r"\bgit\s+reset\s+--hard\b", "discards uncommitted work"),
        (r"\bgit\s+clean\s+-[a-zA-Z]*f", "deletes untracked files"),
        (r"\bgit\s+checkout\s+(--\s+)?\.(\s|$)", "discards uncommitted changes"),
        (r"\b(shutdown|reboot|halt|poweroff)\b", "powers off or reboots the machine"),
        (r"\bkill\s+-9\s+-1\b|\bkillall\b|\bpkill\b", "kills many processes"),
    )
)  # fmt: skip

# Programs that only read, provided their options pass the checks below. They must be
# named bare: "./cat" or "/tmp/x/cat" could be anything.
_READ_ONLY_PROGRAMS = frozenset(
    {
        "cat", "head", "tail", "wc", "ls", "pwd", "echo", "printf", "grep", "egrep", "rg",
        "ag", "tree", "file", "stat", "du", "df", "which", "whoami", "date", "uname", "diff",
        "cmp", "sort", "uniq", "cut", "tr", "basename", "dirname", "realpath", "find", "true",
        "false", "env", "printenv", "id", "nl", "column", "jq", "sha256sum", "md5sum", "type",
    }
)  # fmt: skip

# Options that make a reading program write files or run other programs. Long options
# also match their "--name=value" form and the abbreviations GNU tools accept.
_UNSAFE_OPTIONS: dict[str, tuple[str, ...]] = {
    "sort": ("-o", "--output", "--compress-program"),
    "rg": ("--pre",),
    "ag": ("--pager",),
    "tree": ("-o", "-R"),
    "file": ("-C", "--compile"),
    "date": ("-s", "--set"),
    "git diff": ("--output",),
    "git log": ("--output",),
    "git show": ("--output",),
    "git shortlog": ("--output",),
    "git grep": ("-O", "--open-files-in-pager"),
}

# find's actions are whole words rather than getopt-style options.
_FIND_ACTIONS = frozenset(
    {"-exec", "-execdir", "-ok", "-okdir", "-delete", "-fprint", "-fprint0", "-fprintf", "-fls"}
)

_READ_ONLY_GIT = frozenset(
    {"status", "diff", "log", "show", "blame", "ls-files", "rev-parse", "describe",
     "shortlog", "grep"}
)  # fmt: skip

# These git subcommands also create, delete or change things. Only their listing forms
# are read-only, so only these options are accepted.
_GIT_LISTING_OPTIONS: dict[str, frozenset[str]] = {
    "branch": frozenset(
        {"-a", "--all", "-r", "--remotes", "-v", "--verbose", "-l", "--list",
         "--show-current", "--sort", "--format", "--merged", "--no-merged", "--contains",
         "--no-contains", "--no-color", "--column", "--no-column"}
    ),
    "tag": frozenset(
        {"-l", "--list", "-n", "--sort", "--format", "--merged", "--no-merged",
         "--contains", "--no-contains", "--points-at", "--no-color", "--column",
         "--no-column"}
    ),
    "remote": frozenset({"-v", "--verbose"}),
    "config": frozenset(
        {"--get", "--get-all", "--get-regexp", "-l", "--list", "--show-origin",
         "--show-scope", "--global", "--local", "--system", "--name-only", "-z", "--null",
         "--all", "--regexp", "--show-names", "--includes", "--no-includes"}
    ),
}  # fmt: skip

# Options before the subcommand, such as -c or --exec-path, can make git run programs.
_GIT_SAFE_GLOBAL_OPTIONS = frozenset({"--no-pager", "-P", "--no-optional-locks"})

# Programs where a glob that expands to an option-like file name can change what runs.
_GLOB_SENSITIVE = frozenset(
    {name.split()[0] for name in _UNSAFE_OPTIONS} | {"find", "uniq", "env", "git"}
)

# Tools whose first argument names what they do, so rules are keyed on both words.
_SUBCOMMAND_TOOLS = frozenset(
    {"git", "npm", "pnpm", "yarn", "uv", "poetry", "cargo", "go", "docker", "pip"}
)
# ...and subcommands or tools that run a third, named program.
_RUNNER_SUBCOMMANDS = frozenset({"run", "exec", "x"})
_RUNNER_TOOLS = frozenset({"npx", "uvx", "pipx"})

# Environment overrides that cannot make a program run something else (unlike
# LD_PRELOAD, PAGER or GIT_EXTERNAL_DIFF).
_HARMLESS_ASSIGNMENT = re.compile(r"(LC_[A-Z]+|LANG|LANGUAGE|TZ|NO_COLOR|COLUMNS)=.*")
_SUBSTITUTIONS = ("$(", "`", "<(", ">(")


@dataclass(frozen=True, slots=True)
class CommandRisk:
    read_only: bool
    dangerous: bool
    reasons: tuple[str, ...]
    heads: tuple[str, ...] | None
    """The command words, such as ``pytest`` or ``git commit``, of the parts that are not
    read-only; "always allow" rules are keyed on them. None when the command cannot be
    split safely (substitutions, output redirects, environment overrides, unparseable
    input), in which case only the exact command can be remembered."""


def classify(command: str) -> CommandRisk:
    reasons = tuple(reason for pattern, reason in _DANGEROUS if pattern.search(command))
    dangerous = bool(reasons)
    parsed = parse(command)
    if parsed is None:
        return CommandRisk(False, dangerous, (*reasons, "could not be parsed"), None)

    opaque = (
        any(s in command for s in _SUBSTITUTIONS)
        or parsed.writes_files
        or any(not _HARMLESS_ASSIGNMENT.fullmatch(a) for p in parsed.parts for a in p.assignments)
    )
    reading = [_is_read_only(p) for p in parsed.parts]
    read_only = bool(parsed.parts) and all(reading) and not opaque and not dangerous

    heads: tuple[str, ...] | None = None
    if not opaque:
        pending = [p for p, r in zip(parsed.parts, reading, strict=True) if not r]
        found = [_head(p.words) for p in pending or parsed.parts]
        if found and all(h is not None for h in found):
            heads = tuple(sorted({h for h in found if h is not None}))
    return CommandRisk(read_only, dangerous, reasons, heads)


# --- arguments -------------------------------------------------------------------------


def _is_option(arg: str) -> bool:
    return arg.startswith("-") and len(arg) > 1


def _options(args: Sequence[str]) -> list[str]:
    found: list[str] = []
    for arg in args:
        if arg == "--":
            break
        if _is_option(arg):
            found.append(arg)
    return found


def _positional(args: Sequence[str]) -> list[str]:
    cut = args.index("--") if "--" in args else len(args)
    return [a for a in args[:cut] if not _is_option(a)] + list(args[cut + 1 :])


def _uses_option(args: Sequence[str], unsafe: Sequence[str]) -> bool:
    long = [u for u in unsafe if u.startswith("--")]
    short = {u[1] for u in unsafe if not u.startswith("--")}
    for option in _options(args):
        if option.startswith("--"):
            name = option.split("=", 1)[0]
            if any(u.startswith(name) for u in long):  # "--out" abbreviates "--output"
                return True
        elif short & set(option[1:]):  # "-uo" contains "-o"
            return True
    return False


def _only_options(args: Sequence[str], allowed: frozenset[str]) -> bool:
    for option in _options(args):
        if option.startswith("--"):
            if option.split("=", 1)[0] not in allowed:
                return False
        elif not all(f"-{c}" in allowed for c in option[1:]):
            return False
    return True


# --- classification ------------------------------------------------------------------


def _is_read_only(part: Part) -> bool:
    if not part.words:
        return False  # a bare assignment such as X=1 changes the shell's state
    name, args = part.words[0], part.words[1:]
    if part.expands and name in _GLOB_SENSITIVE:
        return False  # `rg x *` runs a program if a file is named --pre=sh
    if name == "git":
        return _git_is_read_only(args)
    if name not in _READ_ONLY_PROGRAMS:
        return False
    if name == "env":
        return not args  # `env CMD` runs CMD, and `env -S` splits a string into one
    if name == "find":
        return not any(a in _FIND_ACTIONS for a in args)
    if name == "uniq":
        return len(_positional(args)) <= 1  # a second file name is the output
    return not _uses_option(args, _UNSAFE_OPTIONS.get(name, ()))


def _git_is_read_only(args: Sequence[str]) -> bool:
    i = 0
    while i < len(args) and args[i] in _GIT_SAFE_GLOBAL_OPTIONS:
        i += 1
    if i == len(args) or args[i].startswith("-"):
        return False
    sub, rest = args[i], args[i + 1 :]
    if sub in _READ_ONLY_GIT:
        return not _uses_option(rest, _UNSAFE_OPTIONS.get(f"git {sub}", ()))
    positional = _positional(rest)
    if sub == "reflog":
        return not positional or positional[0] not in {"expire", "delete", "drop"}
    allowed = _GIT_LISTING_OPTIONS.get(sub)
    if allowed is None or not _only_options(rest, allowed):
        return False
    if sub in {"branch", "tag"}:  # with --list, the arguments are patterns
        return not positional or bool({"-l", "--list"} & set(_options(rest)))
    if sub == "remote":
        return not positional or positional[0] in {"show", "get-url"}
    # config: `git config get|list ...`, or the older `git config [--get] NAME [PATTERN]`.
    if positional and positional[0] in {"get", "list"}:
        return True
    getting = bool({"--get", "--get-all", "--get-regexp"} & set(_options(rest)))
    return len(positional) <= (2 if getting else 1)


def _head(words: Sequence[str]) -> str | None:
    """The words a session rule is keyed on, or None if they cannot be told apart from
    options (as in ``git -C dir status``)."""
    if not words:
        return None
    name, args = words[0], words[1:]
    if name in _RUNNER_TOOLS:
        return f"{name} {args[0]}" if args and not args[0].startswith("-") else None
    if name not in _SUBCOMMAND_TOOLS or not args:
        return name
    sub = args[0]
    if sub.startswith("-"):
        return None
    if sub in _RUNNER_SUBCOMMANDS:
        return f"{name} {sub} {args[1]}" if len(args) > 1 and not args[1].startswith("-") else None
    return f"{name} {sub}"
