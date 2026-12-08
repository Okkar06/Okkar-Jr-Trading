from datetime import datetime
from typing import Protocol


class DataSource(Protocol):
    def bars(self, symbol: str, timeframe: str, start: datetime, end: datetime) -> list[dict]: ...
