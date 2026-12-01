from __future__ import annotations

import pytest

from terminal_agent.tools.shell_syntax import Part, parse


def words(command: str) -> list[tuple[str, ...]]:
    parsed = parse(command)
    assert parsed is not None
    return [p.words for p in parsed.parts]


@pytest.mark.parametrize(
    ("command", "expected"),
    [
        ("ls -la", [("ls", "-la")]),
        ("a; b && c || d | e |& f & g", [("a",), ("b",), ("c",), ("d",), ("e",), ("f",), ("g",)]),
        ("a\nb", [("a",), ("b",)]),
        (r"""echo ';' ";" \;""", [("echo", ";", ";", ";")]),
        ("echo 'a b'\"c d\"e\\ f", [("echo", "a bc de f")]),
        ('echo "a\\"b\\\\c\\d"', [("echo", 'a"b\\c\\d')]),
        ("echo a\\\nb", [("echo", "ab")]),
        ("echo ''", [("echo", "")]),
        ("cat < in.txt", [("cat", "in.txt")]),  # an input redirect's file stays visible
    ],
)
def test_words_follow_shell_quoting(command: str, expected: list[tuple[str, ...]]) -> None:
    assert words(command) == expected


def test_assignments_are_split_from_words() -> None:
    parsed = parse("A=1 B='x y' cmd C=2")
    assert parsed is not None
    assert parsed.parts == (Part(("A=1", "B=x y"), ("cmd", "C=2"), expands=False),)


@pytest.mark.parametrize(
    ("command", "writes"),
    [
        ("ls > out", True),
        ("ls >> out", True),
        ("ls &> out", True),
        ("ls >& out", True),
        ("ls 2>/dev/null", False),
        ("ls > /dev/null 2>&1", False),
        ("ls >&2", False),
        ("cat < in", False),
        ("cat <<< text", False),
        ("ls >", True),
    ],
)
def test_output_redirects(command: str, writes: bool) -> None:
    parsed = parse(command)
    assert parsed is not None
    assert parsed.writes_files is writes


def test_unquoted_globs_and_braces_are_flagged() -> None:
    cases = {"rg x *": True, "ls {a,b}": True, "ls '*'": False, r"ls \*": False, "ls a": False}
    for command, expands in cases.items():
        parsed = parse(command)
        assert parsed is not None
        assert parsed.parts[0].expands is expands, command


@pytest.mark.parametrize("command", ["echo 'open", 'echo "open', "ls ;< x"])
def test_unparseable_input(command: str) -> None:
    assert parse(command) is None
