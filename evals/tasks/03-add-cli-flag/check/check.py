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

def run(*args):
    return subprocess.run([sys.executable, "wordcount.py", *args], capture_output=True, text=True)

Path(".eval-check/text.txt").write_text(
    "Zebra apple zebra. Apple banana; APPLE cherry banana zebra date. Don't don't stop.\n"
)
r = run(".eval-check/text.txt")
expect(r.returncode == 0 and r.stdout.strip() == "13", f"default output unchanged, got {r.stdout!r}")
r = run(".eval-check/text.txt", "--top", "3")
want = "apple 3\nzebra 3\nbanana 2"
expect(r.returncode == 0 and r.stdout.strip() == want, f"--top 3 gave {r.stdout!r}, want {want!r}")
r = run(".eval-check/text.txt", "--top", "100")
lines = r.stdout.strip().splitlines()
expect(len(lines) == 7 and lines[-1] == "stop 1", f"--top larger than vocabulary: {lines!r}")
expect("don't 2" in lines, "apostrophes kept and lower-cased")
for bad in ["0", "-2", "abc"]:
    r = run(".eval-check/text.txt", "--top", bad)
    expect(r.returncode == 2, f"--top {bad} should be an argparse error (exit 2), got {r.returncode}")
finish()
