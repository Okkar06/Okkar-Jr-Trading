from __future__ import annotations

import csv
from datetime import datetime
from pathlib import Path


class CSVDataSource:
    def __init__(self, path: str | Path):
        self.path = Path(path)

    def bars(self, symbol: str | None = None) -> list[dict]:
        with self.path.open(newline="", encoding="utf-8") as file:
            rows = list(csv.DictReader(file))
        bars = []
        for row in rows:
            bar_symbol = row.get("symbol", symbol)
            if symbol and bar_symbol and bar_symbol.upper() != symbol.upper():
                continue
            timestamp = datetime.fromisoformat(row["timestamp"].replace("Z", "+00:00"))
            bars.append(
                {
                    "timestamp": timestamp,
                    "symbol": bar_symbol,
                    **{key: float(row[key]) for key in ("open", "high", "low", "close", "volume")},
                }
            )
        return sorted(bars, key=lambda bar: bar["timestamp"])
