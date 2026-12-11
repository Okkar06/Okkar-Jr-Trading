"""ROADMAP 19: fetch-bars writes CSVs that the CSV source reads back."""

from __future__ import annotations

from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

from trading_bot import main
from trading_bot.data.csv_source import CSVDataSource
from trading_bot.data.fetch import fetch_to_csv


class Source:
    def __init__(self) -> None:
        self.windows: list[tuple[datetime, datetime]] = []

    def bars(
        self, symbol: str, timeframe: str, start: datetime, end: datetime
    ) -> list[dict[str, Any]]:
        self.windows.append((start, end))
        if start.date() == date(2024, 1, 4):
            return []  # beyond the history
        return [
            {
                "timestamp": start + timedelta(minutes=m),
                "open": 10.0,
                "high": 10.5,
                "low": 9.5,
                "close": 10.2,
                "volume": 100.0,
            }
            for m in range(3)
        ]


def test_fetch_writes_readable_csv_for_trading_days_only(tmp_path: Path) -> None:
    source = Source()
    out = tmp_path / "AAPL.csv"
    count, empty = fetch_to_csv(source, "aapl", "1min", date(2024, 1, 3), date(2024, 1, 7), out)
    assert count == 6 and empty == [date(2024, 1, 4)]
    assert len(source.windows) == 3  # Wed, Thu, Fri; not the weekend
    start, end = source.windows[0]
    assert (start.hour, start.minute, end.hour) == (9, 30, 16)
    bars = CSVDataSource(out).bars("AAPL")
    assert len(bars) == 6 and bars[0]["symbol"] == "AAPL"


@pytest.mark.parametrize(
    ("first", "last"), [(date(2024, 1, 5), date(2024, 1, 3)), (date(2022, 1, 1), date(2024, 1, 1))]
)
def test_bad_ranges_are_refused(tmp_path: Path, first: date, last: date) -> None:
    with pytest.raises(ValueError):
        fetch_to_csv(Source(), "AAPL", "1min", first, last, tmp_path / "x.csv")


def test_cli_needs_the_bar_time(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(main.Settings, "from_env", classmethod(lambda cls, env_file=None: cls()))
    args = ["fetch-bars", "--symbol", "AAPL", "--start", "2024-01-03", "--end", "2024-01-05"]
    assert main.main(args) == 2
    assert "TIGER_BAR_TIME" in capsys.readouterr().err
