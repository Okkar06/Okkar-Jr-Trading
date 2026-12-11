"""A live bar feed from Tiger for the paper loop (ROADMAP 19).

Implements paper_loop.BarFeed on top of TigerDataSource. Each poll asks Tiger
only for bars that can have completed since the last one returned (a bar is
complete once its open time + bar length has passed), so a 5-second poll
costs one request per symbol per bar, not per poll.

Fail closed: a request error is logged and that symbol gets no new bars this
poll, so its data turns stale and the risk engine refuses entries; the
dashboard shows it as stale. Bars never go backwards; a gap shows up as a
missing bar, which the loop refuses to enter on.
"""

from __future__ import annotations

import logging
from collections.abc import Iterable
from datetime import UTC, datetime, timedelta
from typing import Any

from trading_bot.data.tiger_source import (
    MAX_BARS_PER_REQUEST,
    PERIODS,
    TigerDataError,
    TigerDataSource,
)

_log = logging.getLogger("trading_bot.data")


def period_floor(when: datetime, length: timedelta) -> datetime:
    """The start of the bar period containing `when` (UTC, aligned to the hour)."""
    utc = when.astimezone(UTC).replace(second=0, microsecond=0)
    minutes = int(length.total_seconds() // 60)
    return utc - timedelta(minutes=utc.minute % minutes)


class TigerBarFeed:
    def __init__(self, source: TigerDataSource, symbols: Iterable[str], timeframe: str) -> None:
        if timeframe not in PERIODS:
            raise ValueError(f"unsupported timeframe {timeframe!r}")
        self.source = source
        self.timeframe = timeframe
        self.length = PERIODS[timeframe]
        self.symbols = sorted(set(symbols))
        self._last: dict[str, datetime | None] = {symbol: None for symbol in self.symbols}

    def history(self, symbol: str, start: datetime, now: datetime) -> list[dict[str, Any]]:
        """Completed bars from `start` up to `now` (for warming up indicators).
        Marks them as seen, so new_bars continues after the last one."""
        end = period_floor(now, self.length)
        if end <= start:
            return []
        start = max(start, end - self.length * MAX_BARS_PER_REQUEST)
        bars = self.source.bars(symbol, self.timeframe, start, end)
        if bars:
            self._last[symbol] = bars[-1]["timestamp"]
        return bars

    def new_bars(self, now: datetime) -> list[tuple[str, dict[str, Any]]]:
        end = period_floor(now, self.length)  # bars opening before this are complete
        ready: list[tuple[str, dict[str, Any]]] = []
        for symbol in self.symbols:
            last = self._last[symbol]
            start = last + self.length if last is not None else end - self.length
            if start >= end:
                continue  # the next bar is not complete yet: no request
            start = max(start, end - self.length * MAX_BARS_PER_REQUEST)
            try:
                bars = self.source.bars(symbol, self.timeframe, start, end)
            except (TigerDataError, ValueError) as error:
                _log.warning("No new %s bars this poll (%s)", symbol, type(error).__name__)
                continue
            fresh = [bar for bar in bars if last is None or bar["timestamp"] > last]
            if fresh:
                self._last[symbol] = fresh[-1]["timestamp"]
                ready.extend((symbol, bar) for bar in fresh)
        ready.sort(key=lambda item: (item[1]["timestamp"], item[0]))
        return ready

    def halted(self, symbol: str) -> bool | None:
        return self.source.halted(symbol)
