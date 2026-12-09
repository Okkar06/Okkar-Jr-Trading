"""Atomic small-file writes for persisted state (risk state, paper state).

The text goes to a temporary file in the same folder, is flushed to disk, then
replaces the target in one step, so a crash mid-write leaves either the old
file or the new one, never half of each.
"""

from __future__ import annotations

import os
import tempfile
from pathlib import Path


def atomic_write_text(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    handle, temp_name = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".tmp")
    try:
        with os.fdopen(handle, "w", encoding="utf-8") as file:
            file.write(text)
            file.flush()
            os.fsync(file.fileno())
        os.replace(temp_name, path)  # atomic on the same filesystem
    except BaseException:
        Path(temp_name).unlink(missing_ok=True)
        raise
