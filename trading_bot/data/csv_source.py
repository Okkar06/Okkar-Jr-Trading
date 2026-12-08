from __future__ import annotations

import csv
from datetime import datetime
from math import isfinite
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
            # Python 3.11+ parses a trailing "Z" as UTC.
            timestamp = datetime.fromisoformat(row["timestamp"])
            if timestamp.tzinfo is None or timestamp.utcoffset() is None:
                raise ValueError("CSV timestamps must include a timezone offset")
            values = {key: float(row[key]) for key in ("open", "high", "low", "close", "volume")}
            if not all(isfinite(value) for value in values.values()):
                raise ValueError("CSV bars must contain finite values")
            if (
                min(values["open"], values["high"], values["low"], values["close"]) <= 0
                or values["volume"] < 0
                or values["low"] > min(values["open"], values["close"])
                or values["high"] < max(values["open"], values["close"])
            ):
                raise ValueError("CSV bar OHLCV values are inconsistent")
            bars.append({"timestamp": timestamp, "symbol": bar_symbol, **values})
        return sorted(bars, key=lambda bar: bar["timestamp"])
