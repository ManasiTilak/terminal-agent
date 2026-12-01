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

EXPECTED = {
    "server": {"host": "0.0.0.0", "port": 8080, "debug": False},
    "database": {"url": "postgres://localhost/app", "pool_size": 5, "timeout": 2.5},
    "features": {"beta": True, "name": "Alpha 1"},
}
path = Path("settings.json")
expect(path.is_file(), "settings.json exists")
if path.is_file():
    data = json.loads(path.read_text())
    expect(data == EXPECTED, f"settings.json content: {data}")
    types_ok = (
        isinstance(data.get("server", {}).get("port"), int)
        and isinstance(data.get("database", {}).get("timeout"), float)
        and data.get("server", {}).get("debug") is False
    )
    expect(types_ok, "values have the right JSON types")
expect(not Path("config.ini").exists(), "config.ini deleted")
import app
try:
    loaded = app.load_settings()
except Exception as exc:  # noqa: BLE001
    loaded = f"raised {exc!r}"
expect(loaded == EXPECTED, f"app.load_settings() returned {loaded!r}")
expect("config.ini" not in Path("app.py").read_text(), "app.py no longer mentions config.ini")
finish()
