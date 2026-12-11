"""Read-only Tiger market data (ROADMAP 19).

Checked against the installed tigeropen 3.9.5 source:
  - quote.quote_client.QuoteClient(client_config)
  - QuoteClient.get_bars(symbols, period=, begin_time=, end_time=, right=,
    limit=) -> pandas.DataFrame with columns symbol, time (milliseconds since
    the epoch), open, high, low, close, volume; periods include '1min',
    '5min', '15min'; right QuoteRight.NR ('nr') is unadjusted
  - QuoteClient.get_stock_briefs(symbols) -> DataFrame with a `status` column:
    UNKNOWN, NORMAL, HALTED, DELIST, NEW, ALTER

Not stated in the source, so guarded:
  - TODO(verify tigeropen): whether `time` marks the bar's open or its close.
    `bar_time` must be set to "open" or "close" after checking one known
    minute; until then bars() refuses (NotImplementedError).
  - TODO(verify tigeropen): the maximum `limit` per request and the rate
    limits; requests are capped at MAX_BARS_PER_REQUEST.
Real-time US data through OpenAPI is a separate paid subscription (Tiger,
2026-12-08); without it, recent bars may be delayed or refused.

Fail closed: any SDK or network error, a malformed row, or a bar outside the
requested window raises; halted() returns None (unknown, which blocks
entries) unless Tiger says NORMAL, HALTED or DELIST.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any, Literal

from trading_bot.data.csv_source import check_ohlcv

PERIODS = {
    "1min": timedelta(minutes=1),
    "5min": timedelta(minutes=5),
    "15min": timedelta(minutes=15),
}
MAX_BARS_PER_REQUEST = 1000
BarTime = Literal["open", "close"]


class TigerDataError(RuntimeError):
    """Tiger market data could not be read or failed validation."""


class TigerDataSource:
    """Satisfies the DataSource protocol (trading_bot/data/base.py)."""

    def __init__(self, quote_client: Any = None, *, bar_time: BarTime | None = None) -> None:
        if bar_time not in (None, "open", "close"):
            raise ValueError("bar_time must be 'open' or 'close'")
        self._client = quote_client
        self.bar_time = bar_time

    @classmethod
    def connect(cls, client_config: Any, *, bar_time: BarTime | None = None) -> TigerDataSource:
        """A QuoteClient from a config built by trading_bot.execution.tiger.client_config."""
        from tigeropen.quote.quote_client import QuoteClient

        return cls(QuoteClient(client_config), bar_time=bar_time)

    def bars(
        self, symbol: str, timeframe: str, start: datetime, end: datetime
    ) -> list[dict[str, Any]]:
        """Bars stamped with their OPEN time in UTC (the bot's convention),
        from `start` (inclusive) to `end` (exclusive), oldest first."""
        if self.bar_time is None:
            raise NotImplementedError(
                "Tiger bars are disabled until the bar time convention is verified "
                "(set bar_time='open' or 'close'; TODO(verify tigeropen))"
            )
        if self._client is None:
            raise NotImplementedError("Tiger is not connected: use TigerDataSource.connect(config)")
        if timeframe not in PERIODS:
            raise ValueError(f"unsupported timeframe {timeframe!r}")
        for when in (start, end):
            if when.tzinfo is None or when.utcoffset() is None:
                raise ValueError("start and end must be timezone-aware")
        if end <= start:
            raise ValueError("end must be after start")
        length = PERIODS[timeframe]
        count = int((end - start) / length) + 1
        if count > MAX_BARS_PER_REQUEST:
            raise ValueError(f"request at most {MAX_BARS_PER_REQUEST} bars at a time")
        try:
            from tigeropen.common.consts import QuoteRight

            frame = self._client.get_bars(
                [symbol],
                period=timeframe,
                begin_time=int(start.timestamp() * 1000),
                end_time=int(end.timestamp() * 1000),
                right=QuoteRight.NR,
                limit=count,
            )
        except Exception as error:  # noqa: BLE001 - any SDK/network error fails closed
            raise TigerDataError(f"Tiger bars request failed ({type(error).__name__})") from None
        bars = [self._bar(row, symbol, length) for row in _rows(frame)]
        bars = [bar for bar in bars if start <= bar["timestamp"] < end]
        bars.sort(key=lambda bar: bar["timestamp"])
        stamps = [bar["timestamp"] for bar in bars]
        if len(stamps) != len(set(stamps)):
            raise TigerDataError("Tiger returned duplicate bar times")
        return bars

    def _bar(self, row: dict[str, Any], symbol: str, length: timedelta) -> dict[str, Any]:
        if str(row.get("symbol", symbol)).upper() != symbol.upper():
            raise TigerDataError("Tiger returned a bar for another symbol")
        try:
            millis = row["time"]
            if isinstance(millis, bool) or not isinstance(millis, (int, float)):
                raise TypeError("time")
            stamp = datetime.fromtimestamp(float(millis) / 1000, UTC)
            values = {key: float(row[key]) for key in ("open", "high", "low", "close", "volume")}
            check_ohlcv(values, "Tiger")
        except (KeyError, TypeError, ValueError, OverflowError, OSError) as error:
            raise TigerDataError(
                f"Tiger returned a malformed bar ({type(error).__name__})"
            ) from None
        if self.bar_time == "close":
            stamp -= length
        return {"timestamp": stamp, "symbol": symbol.upper(), **values}

    def halted(self, symbol: str) -> bool | None:
        """True if Tiger reports HALTED or DELIST, False for NORMAL, else None
        (unknown, so the paper loop refuses new entries)."""
        if self._client is None:
            return None
        try:
            rows = _rows(self._client.get_stock_briefs([symbol]))
        except Exception:  # noqa: BLE001 - unknown, never "not halted"
            return None
        statuses = {
            str(row.get("status", "")).upper() for row in rows if row.get("symbol") == symbol
        }
        if statuses == {"NORMAL"}:
            return False
        if statuses and statuses <= {"HALTED", "DELIST"}:
            return True
        return None


def _rows(frame: Any) -> list[dict[str, Any]]:
    """DataFrame rows as dicts (to_dict('records') is pandas' own API)."""
    if frame is None:
        return []
    to_dict = getattr(frame, "to_dict", None)
    if to_dict is None:
        raise TigerDataError("Tiger returned an unexpected result type")
    records = to_dict("records")
    if not isinstance(records, list):
        raise TigerDataError("Tiger returned an unexpected result type")
    return [row for row in records if isinstance(row, dict)]
