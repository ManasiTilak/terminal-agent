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

import csv
from report import export_csv

rows = [
    {"id": 1, "name": "Smith, Jane", "note": 'said "hi"'},
    {"id": 2, "name": "O'Brien", "note": "line one\nline two"},
    {"id": 3, "name": "plain", "note": ""},
]
out = Path(".eval-check/out.csv")
export_csv(rows, out)
with out.open(newline="", encoding="utf-8") as fh:
    back = list(csv.reader(fh))
expect(back[0] == ["id", "name", "note"], f"header row: {back[:1]}")
want = [[str(r["id"]), r["name"], r["note"]] for r in rows]
expect(back[1:] == want, f"rows read back as {back[1:]!r}")
finish()
