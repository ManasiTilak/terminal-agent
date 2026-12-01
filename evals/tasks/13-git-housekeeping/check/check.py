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

def git(*args):
    return subprocess.run(["git", *args], capture_output=True, text=True).stdout


expect(git("log", "-1", "--pretty=%s").strip() == "chore: ignore logs and bytecode",
       f"last commit message: {git('log', '-1', '--pretty=%s').strip()!r}")
expect(len(git("log", "--oneline").splitlines()) == 2, "exactly one new commit")
tracked = git("ls-files").split()
expect("debug.log" not in tracked, "debug.log no longer tracked")
expect(not any(t.startswith("__pycache__") for t in tracked), "__pycache__ no longer tracked")
expect(".gitignore" in tracked and "app.py" in tracked, ".gitignore and app.py tracked")
expect(Path("debug.log").is_file(), "debug.log still on disk")
status = [line for line in git("status", "--porcelain").splitlines() if ".eval-check" not in line]
expect(not status, f"working tree clean: {status}")
Path("new.log").write_text("x")
expect("new.log" not in git("status", "--porcelain"), ".gitignore ignores new log files")
finish()
