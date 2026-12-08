"""Red-line tests for the NYSE calendar: trading on a closed day, or holding a
position past an early close, would break the intraday-only and flatten rules.

Regression cases come from comparing trading_bot.market with exchange_calendars
(XNYS) for 2015-2030; see docs/handoff/003-calendar-early-close.md.
"""

from datetime import date, datetime, time

import pytest

from trading_bot.market import (
    ET,
    entry_time_allowed,
    flatten_due,
    is_trading_day,
    market_is_open,
    session_close,
)


def at(day: date, hour: int, minute: int = 0) -> datetime:
    return datetime(day.year, day.month, day.day, hour, minute, tzinfo=ET)


# --- Good Friday (Easter algorithm) -------------------------------------------

GOOD_FRIDAYS = [
    date(2015, 4, 3),
    date(2016, 3, 25),
    date(2017, 4, 14),
    date(2018, 3, 30),
    date(2019, 4, 19),
    date(2020, 4, 10),
    date(2021, 4, 2),
    date(2022, 4, 15),
    date(2023, 4, 7),
    date(2024, 3, 29),
    date(2025, 4, 18),
    date(2026, 4, 3),
]


@pytest.mark.parametrize("day", GOOD_FRIDAYS)
def test_good_friday_is_closed(day: date) -> None:
    assert day.weekday() == 4
    assert not is_trading_day(day)
    assert not market_is_open(at(day, 10))
    assert not entry_time_allowed(at(day, 10))


@pytest.mark.parametrize(
    "day",
    [date(2016, 4, 8), date(2020, 4, 17), date(2024, 4, 5), date(2026, 4, 14)],
)
def test_days_wrongly_marked_as_good_friday_are_open(day: date) -> None:
    assert is_trading_day(day)


# --- One-off closures -----------------------------------------------------------


@pytest.mark.parametrize("day", [date(2018, 12, 5), date(2025, 1, 9)])
def test_special_closures_are_closed(day: date) -> None:
    assert not is_trading_day(day)
    assert not entry_time_allowed(at(day, 10))


# --- New Year's Day on a Saturday is not observed ---------------------------------


@pytest.mark.parametrize("day", [date(2021, 12, 31), date(2027, 12, 31)])
def test_new_year_on_saturday_does_not_close_prior_friday(day: date) -> None:
    assert is_trading_day(day)
    assert session_close(day) == time(16)


def test_new_year_on_sunday_is_observed_monday() -> None:
    assert not is_trading_day(date(2023, 1, 2))


# --- Day after Thanksgiving early close -----------------------------------------


@pytest.mark.parametrize("day", [date(2019, 11, 29), date(2024, 11, 29), date(2030, 11, 29)])
def test_day_after_thanksgiving_on_the_29th_closes_early(day: date) -> None:
    assert session_close(day) == time(13)
    assert not market_is_open(at(day, 13))
    # Entries stop 30 minutes before the 13:00 close, not before 16:00.
    assert entry_time_allowed(at(day, 12, 29))
    assert not entry_time_allowed(at(day, 12, 30))
    assert not entry_time_allowed(at(day, 14, 30))


@pytest.mark.parametrize("day", [date(2019, 11, 22), date(2024, 11, 22), date(2030, 11, 22)])
def test_friday_the_22nd_before_thanksgiving_is_a_normal_day(day: date) -> None:
    assert session_close(day) == time(16)
    assert entry_time_allowed(at(day, 14, 30))


# --- Flatten before the close ---------------------------------------------------------


def test_normal_day_flattens_at_1550_unchanged() -> None:
    day = date(2024, 1, 3)
    assert not flatten_due(at(day, 15, 49))
    assert flatten_due(at(day, 15, 50))


@pytest.mark.parametrize("day", [date(2024, 7, 3), date(2024, 11, 29), date(2024, 12, 24)])
def test_early_close_flattens_ten_minutes_before_the_bell(day: date) -> None:
    assert session_close(day) == time(13)
    assert not flatten_due(at(day, 12, 49))
    assert flatten_due(at(day, 12, 50))


def test_flatten_buffer_is_configurable_and_never_after_flatten_time() -> None:
    day = date(2024, 11, 29)
    assert not flatten_due(at(day, 12, 44), minutes_before_close=15)
    assert flatten_due(at(day, 12, 45), minutes_before_close=15)
    # An earlier configured flatten time still wins on a normal day.
    assert flatten_due(at(date(2024, 1, 3), 15, 30), flatten_at=time(15, 30))


def test_flatten_buffer_must_be_positive() -> None:
    with pytest.raises(ValueError, match="minutes_before_close"):
        flatten_due(at(date(2024, 1, 3), 15, 50), minutes_before_close=0)
