import json
import sqlite3
from datetime import datetime
from pathlib import Path


class BarStore:
    def __init__(self, path: str | Path):
        self.connection = sqlite3.connect(path)
        self.connection.execute(
            """CREATE TABLE IF NOT EXISTS bars (
                symbol TEXT, timeframe TEXT, timestamp TEXT, payload TEXT,
                PRIMARY KEY(symbol, timeframe, timestamp)
            )"""
        )

    def save(self, symbol: str, timeframe: str, bars: list[dict]) -> None:
        with self.connection:
            self.connection.executemany(
                "INSERT OR REPLACE INTO bars VALUES (?, ?, ?, ?)",
                [
                    (symbol, timeframe, bar["timestamp"].isoformat(), json.dumps(bar, default=str))
                    for bar in bars
                ],
            )

    def load(self, symbol: str, timeframe: str, start: datetime, end: datetime) -> list[dict]:
        rows = self.connection.execute(
            "SELECT payload FROM bars WHERE symbol=? AND timeframe=? AND timestamp>=? AND timestamp<=? ORDER BY timestamp",
            (symbol, timeframe, start.isoformat(), end.isoformat()),
        )
        return [json.loads(row[0]) for row in rows]
