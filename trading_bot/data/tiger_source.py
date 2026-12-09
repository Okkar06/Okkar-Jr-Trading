"""Read-only Tiger market data source: not implemented yet.

Red line 7: never invent tigeropen methods. Until the historical-bars call,
its intervals, time zone and limits are verified against the tigeropen
source and docs (ROADMAP 19), every call fails closed. Tiger confirmed
(2026-12-08) that real-time US data through OpenAPI is a separate paid
subscription; price it before choosing a feed.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any


class TigerDataSource:
    """Satisfies the DataSource protocol; refuses every request for now."""

    def bars(
        self, symbol: str, timeframe: str, start: datetime, end: datetime
    ) -> list[dict[str, Any]]:
        # TODO(verify tigeropen): historical bars API (QuoteClient), intervals,
        # time zone of returned timestamps, and request limits.
        raise NotImplementedError(
            "Tiger data source is disabled until the tigeropen bars API is verified"
        )
