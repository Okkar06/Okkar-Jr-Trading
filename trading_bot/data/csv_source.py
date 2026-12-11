"""CSV bar source for backtests and tests.

Cleaning rules (fail closed: a bad file raises ValueError, nothing is guessed,
dropped or repaired):
  - Columns: timestamp, open, high, low, close, volume are required; symbol is
    optional. A missing column is an error.
  - Timestamps are ISO 8601 with a timezone offset ("Z" means UTC). A naive
    timestamp is an error.
  - Prices are finite and > 0; volume is finite and >= 0; low <= open, close
    <= high.
  - One symbol per result: with `symbol` given, other symbols' rows are
    skipped (case-insensitive); without it, a file holding more than one
    symbol is an error (mixed symbols would corrupt indicators).
  - Duplicate timestamps for the symbol (the same instant, even written with
    different offsets) are an error.
  - Output is sorted by time; symbols are upper case; timestamps keep their
    offset (consumers convert to New York or UTC as they need).
"""

from __future__ import annotations

import csv
from datetime import datetime
from math import isfinite
from pathlib import Path
from typing import Any

REQUIRED_COLUMNS = ("timestamp", "open", "high", "low", "close", "volume")
_NUMERIC = ("open", "high", "low", "close", "volume")


class CSVDataSource:
    def __init__(self, path: str | Path):
        self.path = Path(path)

    def bars(self, symbol: str | None = None) -> list[dict[str, Any]]:
        wanted = symbol.upper() if symbol else None
        with self.path.open(newline="", encoding="utf-8") as file:
            reader = csv.DictReader(file)
            missing = [
                column for column in REQUIRED_COLUMNS if column not in (reader.fieldnames or [])
            ]
            if missing:
                raise ValueError(f"CSV is missing required columns: {missing}")
            rows = list(reader)
        bars = []
        for line, row in enumerate(rows, start=2):
            bar_symbol = (row.get("symbol") or wanted or "").upper() or None
            if wanted and bar_symbol and bar_symbol != wanted:
                continue
            bars.append(_parse_row(row, bar_symbol, line))

        symbols = {bar["symbol"] for bar in bars if bar["symbol"]}
        if len(symbols) > 1:
            raise ValueError(f"CSV holds several symbols {sorted(symbols)}; pass a symbol")
        seen: set[datetime] = set()
        for bar in bars:
            if bar["timestamp"] in seen:  # aware datetimes compare as instants
                raise ValueError(f"duplicate timestamp {bar['timestamp'].isoformat()}")
            seen.add(bar["timestamp"])
        return sorted(bars, key=lambda bar: bar["timestamp"])


def _parse_row(row: dict[str, str], symbol: str | None, line: int) -> dict[str, Any]:
    try:
        # Python 3.11+ parses a trailing "Z" as UTC.
        timestamp = datetime.fromisoformat(row["timestamp"])
        values = {key: float(row[key]) for key in _NUMERIC}
    except (TypeError, ValueError) as error:
        raise ValueError(f"CSV line {line}: unparseable value ({error})") from error
    if timestamp.tzinfo is None or timestamp.utcoffset() is None:
        raise ValueError("CSV timestamps must include a timezone offset")
    check_ohlcv(values, "CSV")
    return {"timestamp": timestamp, "symbol": symbol, **values}


def check_ohlcv(values: dict[str, float], source: str) -> None:
    """The shared bar rules (CSV and Tiger bars): finite, positive prices,
    non-negative volume, and high/low bounding open and close."""
    if not all(isfinite(value) for value in values.values()):
        raise ValueError(f"{source} bars must contain finite values")
    if (
        min(values["open"], values["high"], values["low"], values["close"]) <= 0
        or values["volume"] < 0
        or values["low"] > min(values["open"], values["close"])
        or values["high"] < max(values["open"], values["close"])
    ):
        raise ValueError(f"{source} bar OHLCV values are inconsistent")
