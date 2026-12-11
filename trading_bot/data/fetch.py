"""Download historical bars to CSV for backtests and validation (ROADMAP 19).

One request per New York trading day, regular session only (09:30 to the
close, early closes included), through TigerDataSource, so every bar passes
the same checks as live bars. Written in the CSV format CSVDataSource reads,
with UTC timestamps. Days with no bars (e.g. beyond Tiger's history) are
listed, never filled in.
"""

from __future__ import annotations

import csv
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any, Protocol

from trading_bot.market import ET, is_trading_day, session_close, session_open

COLUMNS = ("timestamp", "symbol", "open", "high", "low", "close", "volume")
MAX_DAYS = 400


class BarSource(Protocol):
    def bars(
        self, symbol: str, timeframe: str, start: datetime, end: datetime
    ) -> list[dict[str, Any]]: ...


def fetch_to_csv(
    source: BarSource, symbol: str, timeframe: str, first: date, last: date, out: Path
) -> tuple[int, list[date]]:
    """Write the bars to `out`. Returns (bar count, trading days without bars)."""
    if last < first:
        raise ValueError("the end date is before the start date")
    if (last - first).days > MAX_DAYS:
        raise ValueError(f"fetch at most {MAX_DAYS} days at a time")
    rows: list[dict[str, Any]] = []
    empty: list[date] = []
    day = first
    while day <= last:
        if is_trading_day(day):
            start = datetime.combine(day, session_open(day), ET)
            end = datetime.combine(day, session_close(day), ET)
            bars = source.bars(symbol, timeframe, start, end)
            if bars:
                rows.extend(bars)
            else:
                empty.append(day)
        day += timedelta(days=1)
    out.parent.mkdir(parents=True, exist_ok=True)
    with out.open("w", encoding="utf-8", newline="") as file:
        writer = csv.writer(file)
        writer.writerow(COLUMNS)
        for bar in rows:
            writer.writerow(
                [bar["timestamp"].isoformat(), symbol.upper()] + [bar[key] for key in COLUMNS[2:]]
            )
    return len(rows), empty
