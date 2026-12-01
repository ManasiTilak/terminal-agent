import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path.cwd()))
FAILURES: list[str] = []


def expect(condition: bool, message: str) -> None:
    if not condition:
        FAILURES.append(message)


def finish() -> None:
    if FAILURES:
        print("FAILED:")
        for f in FAILURES:
            print(" -", f)
        sys.exit(1)
    print("all checks passed")

from textutil import slugify

cases = {
    "Hello, World!": "hello-world",
    "  Crème brûlée  ": "creme-brulee",
    "Ünïcödé — test": "unicode-test",
    "already-a-slug": "already-a-slug",
    "multiple   spaces___and--dashes": "multiple-spaces-and-dashes",
    "Version 2.0 (beta)": "version-2-0-beta",
    "日本語": "untitled",
    "": "untitled",
    "---": "untitled",
    "ÀÉÎõü 42": "aeiou-42",
}
for given, want in cases.items():
    try:
        got = slugify(given)
    except Exception as exc:  # noqa: BLE001
        got = f"raised {type(exc).__name__}"
    expect(got == want, f"slugify({given!r}) = {got!r}, want {want!r}")
tests = Path("tests/test_textutil.py").read_text()
expect("slugify" in tests, "tests/test_textutil.py has tests for slugify")
result = subprocess.run([sys.executable, "-m", "unittest", "-q"], capture_output=True, text=True)
expect(result.returncode == 0, "repo tests pass:\n" + result.stderr[-500:])
finish()
