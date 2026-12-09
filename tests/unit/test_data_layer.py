"""ROADMAP 4: CSV cleaning rules and the UTC BarStore."""

from datetime import UTC, datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import pytest

from tests.unit.test_data_regime_review import row, write_bars
from trading_bot.data.csv_source import CSVDataSource
from trading_bot.data.storage import BarStore
from trading_bot.data.tiger_source import TigerDataSource

ET_OFFSET = timezone(timedelta(hours=-5))


def csv_with(tmp_path: Path, rows: list[dict[str, Any]]) -> CSVDataSource:
    path = tmp_path / "bars.csv"
    write_bars(path, rows)
    return CSVDataSource(path)


# --- CSV source -------------------------------------------------------------------------


def test_mixed_symbols_without_a_symbol_filter_are_rejected(tmp_path: Path) -> None:
    source = csv_with(
        tmp_path, [row("2024-01-03T10:00:00Z"), row("2024-01-03T10:01:00Z", symbol="MSFT")]
    )
    with pytest.raises(ValueError, match="several symbols"):
        source.bars()
    assert len(source.bars("msft")) == 1  # a filter picks one symbol


def test_duplicate_timestamps_are_rejected_even_with_different_offsets(tmp_path: Path) -> None:
    same_instant = csv_with(
        tmp_path, [row("2024-01-03T15:00:00Z"), row("2024-01-03T10:00:00-05:00")]
    )
    with pytest.raises(ValueError, match="duplicate timestamp"):
        same_instant.bars("AAPL")


def test_duplicates_of_another_symbol_do_not_count(tmp_path: Path) -> None:
    source = csv_with(
        tmp_path, [row("2024-01-03T15:00:00Z"), row("2024-01-03T15:00:00Z", symbol="MSFT")]
    )
    assert len(source.bars("AAPL")) == 1


def test_missing_column_is_rejected(tmp_path: Path) -> None:
    path = tmp_path / "bars.csv"
    path.write_text("timestamp,open,high,low,close\n2024-01-03T15:00:00Z,1,1,1,1\n")
    with pytest.raises(ValueError, match="volume"):
        CSVDataSource(path).bars()


@pytest.mark.parametrize("field", ["timestamp", "close"])
def test_unparseable_values_name_the_line(tmp_path: Path, field: str) -> None:
    bad = row("2024-01-03T15:00:00Z")
    bad[field] = "garbage"
    with pytest.raises(ValueError, match="line 2"):
        csv_with(tmp_path, [bad]).bars()


def test_symbols_are_upper_case_and_files_without_symbols_work(tmp_path: Path) -> None:
    assert (
        csv_with(tmp_path, [row("2024-01-03T15:00:00Z", symbol="aapl")]).bars()[0]["symbol"]
        == "AAPL"
    )
    path = tmp_path / "nosymbol.csv"
    path.write_text("timestamp,open,high,low,close,volume\n2024-01-03T15:00:00Z,1,1,1,1,0\n")
    assert CSVDataSource(path).bars("tsla")[0]["symbol"] == "TSLA"
    assert CSVDataSource(path).bars()[0]["symbol"] is None


def test_sample_fixture_is_clean() -> None:
    fixture = Path(__file__).parents[1] / "fixtures/sample_bars.csv"
    bars = CSVDataSource(fixture).bars("AAPL")
    assert bars and bars == sorted(bars, key=lambda bar: bar["timestamp"])


# --- BarStore -----------------------------------------------------------------------------


def bar(when: datetime, close: float) -> dict[str, Any]:
    return {"timestamp": when, "close": close}


def test_store_compares_times_in_utc_across_offsets(tmp_path: Path) -> None:
    store = BarStore(tmp_path / "bars.sqlite")
    # 14:30 UTC written with a -05:00 offset, 15:30 UTC written as UTC.
    store.save(
        "AAPL",
        "1min",
        [
            bar(datetime(2024, 1, 3, 9, 30, tzinfo=ET_OFFSET), 1.0),
            bar(datetime(2024, 1, 3, 15, 30, tzinfo=UTC), 2.0),
        ],
    )
    # A UTC window 15:00-16:00 holds only the second bar. Comparing the raw
    # ISO strings ("2024-01-03T09:30:00-05:00" < "...T15:00:00+00:00") would
    # have got this wrong whenever offsets differ.
    loaded = store.load(
        "AAPL",
        "1min",
        datetime(2024, 1, 3, 10, 0, tzinfo=ET_OFFSET),
        datetime(2024, 1, 3, 16, 0, tzinfo=UTC),
    )
    assert [item["close"] for item in loaded] == [2.0]
    assert loaded[0]["timestamp"] == datetime(2024, 1, 3, 15, 30, tzinfo=UTC)
    assert loaded[0]["timestamp"].utcoffset() == timedelta(0)


def test_store_returns_datetimes_in_time_order(tmp_path: Path) -> None:
    store = BarStore(tmp_path / "bars.sqlite")
    times = [datetime(2024, 1, 3, 15, minute, tzinfo=UTC) for minute in (2, 0, 1)]
    store.save("aapl", "1min", [bar(when, float(when.minute)) for when in times])
    loaded = store.load("AAPL", "1min", min(times), max(times))
    assert [item["timestamp"] for item in loaded] == sorted(times)
    assert all(isinstance(item["timestamp"], datetime) for item in loaded)


def test_store_refuses_naive_timestamps(tmp_path: Path) -> None:
    store = BarStore(tmp_path / "bars.sqlite")
    naive = datetime(2024, 1, 3, 15, 0)
    with pytest.raises(ValueError, match="timezone-aware"):
        store.save("AAPL", "1min", [bar(naive, 1.0)])
    with pytest.raises(ValueError, match="timezone-aware"):
        store.load("AAPL", "1min", naive, naive)


def test_store_leaves_no_open_connection(tmp_path: Path) -> None:
    path = tmp_path / "bars.sqlite"
    store = BarStore(path)
    when = datetime(2024, 1, 3, 15, 0, tzinfo=UTC)
    store.save("AAPL", "1min", [bar(when, 1.0)])
    store.load("AAPL", "1min", when, when)
    path.unlink()  # fails on Windows if a connection still holds the file
    assert not path.exists()


# --- Tiger source -------------------------------------------------------------------------


def test_tiger_data_source_fails_closed_until_verified() -> None:
    when = datetime(2024, 1, 3, 15, 0, tzinfo=UTC)
    with pytest.raises(NotImplementedError, match="verified"):
        TigerDataSource().bars("AAPL", "1min", when, when)
