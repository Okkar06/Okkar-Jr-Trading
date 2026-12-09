"""SQLite bar cache.

Timestamps are stored in UTC with a fixed-width ISO format, so text order is
time order and a range query is correct whatever offset the caller used (the
old code compared ISO strings with mixed offsets, which is wrong). Naive
timestamps are refused. Loaded bars get their timestamp back as an aware UTC
datetime. Each call opens and closes its own connection, so the file is
never left open or locked.
"""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Iterator
from contextlib import closing, contextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

_FORMAT = "%Y-%m-%dT%H:%M:%S.%f+00:00"


def _utc_key(when: datetime) -> str:
    if when.tzinfo is None or when.utcoffset() is None:
        raise ValueError("BarStore timestamps must be timezone-aware")
    return when.astimezone(UTC).strftime(_FORMAT)


class BarStore:
    def __init__(self, path: str | Path):
        self.path = Path(path)
        with self._connect() as connection:
            connection.execute(
                """CREATE TABLE IF NOT EXISTS bars (
                    symbol TEXT, timeframe TEXT, timestamp TEXT, payload TEXT,
                    PRIMARY KEY(symbol, timeframe, timestamp)
                )"""
            )

    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        with closing(sqlite3.connect(self.path)) as connection, connection:
            yield connection

    def save(self, symbol: str, timeframe: str, bars: list[dict[str, Any]]) -> None:
        rows = []
        for bar in bars:
            key = _utc_key(bar["timestamp"])
            payload = {k: v for k, v in bar.items() if k != "timestamp"}
            rows.append((symbol.upper(), timeframe, key, json.dumps(payload, default=str)))
        with self._connect() as connection:
            connection.executemany("INSERT OR REPLACE INTO bars VALUES (?, ?, ?, ?)", rows)

    def load(
        self, symbol: str, timeframe: str, start: datetime, end: datetime
    ) -> list[dict[str, Any]]:
        with self._connect() as connection:
            rows = connection.execute(
                "SELECT timestamp, payload FROM bars WHERE symbol=? AND timeframe=? "
                "AND timestamp>=? AND timestamp<=? ORDER BY timestamp",
                (symbol.upper(), timeframe, _utc_key(start), _utc_key(end)),
            ).fetchall()
        return [
            {"timestamp": datetime.fromisoformat(key), **json.loads(payload)}
            for key, payload in rows
        ]
