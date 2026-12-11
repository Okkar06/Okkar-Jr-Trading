"""Atomic small-file writes for persisted state (risk state, paper state).

The text goes to a temporary file in the same folder, is flushed to disk, then
replaces the target in one step, so a crash mid-write leaves either the old
file or the new one, never half of each.

On Windows the replace can fail with PermissionError while another process
(antivirus, the search indexer, a backup tool) briefly holds the target open.
That is retried a few times with a short pause (about half a second in all).
If it still fails, the error is raised: the caller must not believe the state
was saved. The target is never left half written, and the temporary file is
removed.
"""

from __future__ import annotations

import os
import tempfile
import time
from collections.abc import Callable
from pathlib import Path

REPLACE_ATTEMPTS = 5
REPLACE_PAUSE_SECONDS = 0.1


def _replace_with_retry(
    source: str, target: Path, attempts: int, pause: float, sleep: Callable[[float], None]
) -> None:
    for attempt in range(1, attempts + 1):
        try:
            os.replace(source, target)  # atomic on the same filesystem
            return
        except PermissionError:
            if attempt == attempts:
                raise
            sleep(pause)


def atomic_write_text(
    path: Path,
    text: str,
    *,
    attempts: int = REPLACE_ATTEMPTS,
    pause: float = REPLACE_PAUSE_SECONDS,
    sleep: Callable[[float], None] | None = None,
) -> None:
    if attempts < 1:
        raise ValueError("attempts must be at least 1")
    path.parent.mkdir(parents=True, exist_ok=True)
    handle, temp_name = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".tmp")
    try:
        with os.fdopen(handle, "w", encoding="utf-8") as file:
            file.write(text)
            file.flush()
            os.fsync(file.fileno())
        _replace_with_retry(temp_name, path, attempts, pause, sleep or time.sleep)
    except BaseException:
        Path(temp_name).unlink(missing_ok=True)
        raise
