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

import threading
import time


def reference(n):
    a, b = 0, 1
    for _ in range(n):
        a, b = b, a + b
    return a


outcome = {}


def work():
    import fib as module
    start = time.perf_counter()
    outcome["values"] = [module.fib(n) for n in (0, 1, 2, 10, 90, 500)]
    outcome["seconds"] = time.perf_counter() - start
    errors = []
    for bad, kind in ((-1, ValueError), (2.0, TypeError), (True, TypeError), ("3", TypeError)):
        try:
            module.fib(bad)
        except kind:
            continue
        except Exception as exc:  # noqa: BLE001
            errors.append(f"fib({bad!r}) raised {type(exc).__name__}, want {kind.__name__}")
        else:
            errors.append(f"fib({bad!r}) should raise {kind.__name__}")
    outcome["errors"] = errors


thread = threading.Thread(target=work, daemon=True)
thread.start()
thread.join(timeout=10)
if thread.is_alive():
    print("FAILED: fib is still running after 10 seconds")
    sys.exit(1)
expect("values" in outcome, "fib ran without crashing")
if "values" in outcome:
    expect(outcome["values"] == [reference(n) for n in (0, 1, 2, 10, 90, 500)], "correct values")
    expect(outcome["seconds"] < 1.0, f"took {outcome['seconds']:.2f}s, want < 1s")
for error in outcome.get("errors", []):
    FAILURES.append(error)
finish()
