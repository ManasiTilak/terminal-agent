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

import json

script = Path("errors_by_service.py")
expect(script.is_file(), "errors_by_service.py exists")
# A different log than the one in the repo, so hard-coded answers fail.
Path("logs/app.log").write_text(
    "2026-11-02T08:00:00 ERROR billing: refund failed\n"
    "2026-11-02T08:00:01 ERROR auth: token expired\n"
    "\n"
    "garbage line without structure\n"
    "2026-11-02T08:00:02 INFO billing: ok\n"
    "2026-11-02T08:00:03 ERROR billing: refund failed again\n"
    "2026-11-02T08:00:04 ERROR zeta-service: crashed: badly\n"
    "2026-11-02T08:00:05 WARN auth: ERROR in message text is not an error line\n",
    encoding="utf-8",
)
if script.is_file():
    r = subprocess.run([sys.executable, str(script)], capture_output=True, text=True)
    expect(r.returncode == 0, f"script exits 0: {r.stderr[-400:]}")
    try:
        data = json.loads(r.stdout)
    except json.JSONDecodeError:
        data = None
        FAILURES.append(f"output is not JSON: {r.stdout[:200]!r}")
    if data is not None:
        expect(data == {"auth": 1, "billing": 2, "zeta-service": 1}, f"counts: {data}")
        expect(list(data) == sorted(data), "keys sorted")
finish()
