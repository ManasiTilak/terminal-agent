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

answer = Path("ANSWER.txt")
expect(answer.is_file(), "ANSWER.txt exists")
if answer.is_file():
    text = answer.read_text().strip().strip("`").strip()
    expect(text == "billing.ledger._persist", f"answer was {text!r}")
finish()
