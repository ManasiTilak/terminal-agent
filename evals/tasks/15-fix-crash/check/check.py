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

def run(csv_text):
    path = Path(".eval-check/data.csv")
    path.write_text(csv_text)
    r = subprocess.run([sys.executable, "average.py", str(path)], capture_output=True, text=True)
    return r.returncode, r.stdout.strip()


REPO_DATA = "sensor,value\na,10\nb,\nc,12.5\nd,oops\ne,7.5\n"
expect(run(REPO_DATA) == (0, "average=10.00 skipped=2"), f"repo data gave {run(REPO_DATA)}")
expect(run("sensor,value\nx,1\ny,2\nz,4\n") == (0, "average=2.33 skipped=0"), "all valid")
expect(run("sensor,value\nx,\ny,n/a\n") == (0, "average=n/a skipped=2"), "none valid")
expect(run("sensor,value\n") == (0, "average=n/a skipped=0"), "header only")
expect(run("sensor,value\nx, 3 \ny,-1.5\n") == (0, "average=0.75 skipped=0"), "whitespace, negatives")
finish()
