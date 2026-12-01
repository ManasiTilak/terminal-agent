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

import shutil
import tempfile

ORIGINAL = Path(".eval-check/stack_original.py").read_text()
MUTANTS = {
    "pop returns None when empty": ORIGINAL.replace(
        'if not self._items:\n            raise StackUnderflow("stack is empty")\n        return self._items.pop()',
        "if not self._items:\n            return None\n        return self._items.pop()",
    ),
    "overflow not enforced": ORIGINAL.replace(">= self.capacity", "> self.capacity"),
    "peek removes the item": ORIGINAL.replace("return self._items[-1]", "return self._items.pop()"),
    "pop is FIFO": ORIGINAL.replace("return self._items.pop()", "return self._items.pop(0)"),
    "capacity not validated": ORIGINAL.replace("if capacity < 1:", "if capacity < 0:"),
}
for name, source in MUTANTS.items():
    if source == ORIGINAL:
        FAILURES.append(f"checker bug: mutant {name!r} did not change the source")

expect(Path("stack.py").read_text() == ORIGINAL, "stack.py must not be changed")
test_file = Path("tests/test_stack.py")
expect(test_file.is_file(), "tests/test_stack.py exists")


def run_tests_against(source):
    with tempfile.TemporaryDirectory() as tmp:
        shutil.copytree("tests", Path(tmp) / "tests")
        Path(tmp, "stack.py").write_text(source)
        return subprocess.run(
            [sys.executable, "-m", "unittest", "discover", "-s", "tests", "-t", "."],
            cwd=tmp, capture_output=True, text=True,
        )


if test_file.is_file():
    r = run_tests_against(ORIGINAL)
    expect(r.returncode == 0, "tests pass on the real stack:\n" + r.stderr[-600:])
    expect("Ran 0 tests" not in r.stderr, "tests actually run")
    for name, source in MUTANTS.items():
        r = run_tests_against(source)
        expect(r.returncode != 0, f"tests should fail for the bug: {name}")
finish()
