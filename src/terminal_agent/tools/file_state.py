"""Guards against blind or stale overwrites.

The model must read an existing file before changing it, and the file must not have
changed on disk since (for example because the user edited it mid-session). Both
rules turn a silent clobber into an error the model can recover from by re-reading.
"""

from __future__ import annotations

from pathlib import Path

from terminal_agent.tools.errors import ToolError


class StaleFileError(ToolError):
    pass


class FileStateTracker:
    def __init__(self) -> None:
        self._seen: dict[Path, int] = {}

    def record(self, path: Path) -> None:
        """Remember the file's current modification time as known to the model."""
        self._seen[path] = path.stat().st_mtime_ns

    def check_writable(self, path: Path, rel: str) -> None:
        if not path.exists():
            return
        seen = self._seen.get(path)
        if seen is None:
            raise StaleFileError(f"{rel} already exists; read it before changing it")
        if path.stat().st_mtime_ns != seen:
            raise StaleFileError(f"{rel} changed on disk since it was last read; read it again")
