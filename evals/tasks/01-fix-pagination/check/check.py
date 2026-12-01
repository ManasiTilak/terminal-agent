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

from pager import page_count, paginate

items = list(range(10))
expect(paginate(items, 1, 3) == [0, 1, 2], "page 1")
expect(paginate(items, 2, 3) == [3, 4, 5], "page 2")
expect(paginate(items, 4, 3) == [9], "last partial page")
expect(paginate(items, 5, 3) == [], "page past the end is empty")
expect(paginate([], 1, 5) == [], "empty input")
expect(paginate(items, 1, 20) == items, "page larger than input")
for bad in [(0, 3), (1, 0), (-1, 2)]:
    try:
        paginate(items, *bad)
    except ValueError:
        pass
    else:
        FAILURES.append(f"paginate(items, {bad}) should raise ValueError")
expect(page_count(10, 3) == 4 and page_count(9, 3) == 3 and page_count(0, 3) == 0, "page_count")
result = subprocess.run([sys.executable, "-m", "unittest", "-q"], capture_output=True, text=True)
expect(result.returncode == 0, "repo tests still pass:\n" + result.stderr[-500:])
finish()
