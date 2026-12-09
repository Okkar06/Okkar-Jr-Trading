import csv
from datetime import datetime

import pytest

from trading_bot.data.csv_source import CSVDataSource
from trading_bot.data.storage import BarStore
from trading_bot.regime.classifier import Regime, classify
from trading_bot.review.report import write_review


def write_bars(path, rows):
    with path.open("w", newline="", encoding="utf-8") as file:
        writer = csv.DictWriter(
            file,
            fieldnames=["timestamp", "symbol", "open", "high", "low", "close", "volume"],
        )
        writer.writeheader()
        writer.writerows(rows)


def row(timestamp, symbol="AAPL", *, open_=10, high=11, low=9, close=10, volume=100):
    return {
        "timestamp": timestamp,
        "symbol": symbol,
        "open": open_,
        "high": high,
        "low": low,
        "close": close,
        "volume": volume,
    }


def test_csv_source_filters_symbols_and_sorts_timezone_aware_bars(tmp_path):
    path = tmp_path / "bars.csv"
    write_bars(
        path,
        [
            row("2024-01-03T10:01:00-05:00"),
            row("2024-01-03T10:00:00-05:00", symbol="MSFT"),
            row("2024-01-03T09:59:00-05:00"),
        ],
    )

    bars = CSVDataSource(path).bars("aapl")

    assert [bar["timestamp"].minute for bar in bars] == [59, 1]
    assert all(bar["symbol"] == "AAPL" for bar in bars)


@pytest.mark.parametrize(
    "bad_row",
    [
        row("2024-01-03T10:00:00"),
        row("2024-01-03T10:00:00Z", close="nan"),
        row("2024-01-03T10:00:00Z", low=12),
        row("2024-01-03T10:00:00Z", volume=-1),
    ],
)
def test_csv_source_rejects_invalid_timestamp_or_ohlcv(tmp_path, bad_row):
    path = tmp_path / "invalid.csv"
    write_bars(path, [bad_row])

    with pytest.raises(ValueError):
        CSVDataSource(path).bars()


def test_bar_store_round_trips_filtered_time_ranges(tmp_path):
    store = BarStore(tmp_path / "bars.sqlite")
    start = datetime.fromisoformat("2024-01-03T10:00:00-05:00")
    end = datetime.fromisoformat("2024-01-03T10:01:00-05:00")
    bars = [
        {"timestamp": start, "close": 10},
        {"timestamp": end, "close": 11},
        {"timestamp": datetime.fromisoformat("2024-01-03T10:02:00-05:00"), "close": 12},
    ]
    store.save("AAPL", "1min", bars)

    loaded = store.load("AAPL", "1min", start, end)

    assert [bar["close"] for bar in loaded] == [10, 11]
    assert store.load("MSFT", "1min", start, end) == []


@pytest.mark.parametrize(
    ("closes", "expected"),
    [
        ([], None),  # unknown: fail closed
        ([100], None),
        ([100, 94], Regime.CRASH),
        ([100, 104], Regime.JUMPY),
        ([100, 100.5], Regime.SIDEWAYS),
        ([100, 102], Regime.CALM_TREND),
        ([100, 0, 100], None),  # a non-positive close is bad data
    ],
)
def test_classifier_maps_market_changes_to_known_regimes(closes, expected):
    assert classify(closes) is expected


def test_review_report_formats_net_results_and_empty_issue_list(tmp_path):
    target = write_review(
        tmp_path / "nested" / "review.md",
        trades=[{"symbol": "AAPL"}],
        net_pnl=2.5,
        fees=0.5,
        strategy_results={"opening-range": 2.5},
        issues=[],
    )

    report = target.read_text(encoding="utf-8")
    assert "- Trades: 1" in report
    assert "- Net P&L after fees: $2.50" in report
    assert "- Fees: $0.50" in report
    assert "- None recorded." in report
