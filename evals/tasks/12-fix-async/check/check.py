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

import asyncio
import time
import warnings

warnings.simplefilter("error", RuntimeWarning)  # "coroutine was never awaited"
import fetcher

urls = [f"u{i}" for i in range(8)]
start = time.perf_counter()
try:
    result = asyncio.run(fetcher.fetch_all(urls))
except Exception as exc:  # noqa: BLE001
    result = f"raised {exc!r}"
elapsed = time.perf_counter() - start
expect(result == [f"content of {u}" for u in urls], f"results in order: {result!r:.200}")
expect(elapsed < 0.8, f"8 fetches took {elapsed:.2f}s; they should run concurrently (~0.2s)")
expect(asyncio.run(fetcher.fetch_all([])) == [], "empty input gives []")
finish()
