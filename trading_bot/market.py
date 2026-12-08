from __future__ import annotations

from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

ET = ZoneInfo("America/New_York")


def _observed(day: date) -> date:
    if day.weekday() == 5:
        return day - timedelta(days=1)
    if day.weekday() == 6:
        return day + timedelta(days=1)
    return day


def _nth_weekday(year: int, month: int, weekday: int, n: int) -> date:
    first = date(year, month, 1)
    return first + timedelta(days=(weekday - first.weekday()) % 7 + 7 * (n - 1))


def _last_weekday(year: int, month: int, weekday: int) -> date:
    last = date(year + (month == 12), month % 12 + 1, 1) - timedelta(days=1)
    return last - timedelta(days=(last.weekday() - weekday) % 7)


def _easter(year: int) -> date:
    a, b = year % 19, year // 100
    c, d, e = year % 100, year // 4, year % 4
    g = (b - (b + 8) // 25 + 1) // 3
    h = (19 * a + b - d - g + 15) % 30
    i, k = c // 4, c % 4
    weekday_offset = (32 + 2 * e + 2 * i - h - k) % 7
    m = (a + 11 * h + 22 * weekday_offset) // 451
    month = (h + weekday_offset - 7 * m + 114) // 31
    return date(year, month, (h + weekday_offset - 7 * m + 114) % 31 + 1)


def market_holidays(year: int) -> set[date]:
    holidays = {
        _observed(date(year, 1, 1)),
        _nth_weekday(year, 1, 0, 3),
        _nth_weekday(year, 2, 0, 3),
        _easter(year) - timedelta(days=2),
        _last_weekday(year, 5, 0),
        _observed(date(year, 7, 4)),
        _nth_weekday(year, 9, 0, 1),
        _nth_weekday(year, 11, 3, 4),
        _observed(date(year, 12, 25)),
    }
    if year >= 2022:
        holidays.add(_observed(date(year, 6, 19)))
    if _observed(date(year + 1, 1, 1)).year == year:
        holidays.add(_observed(date(year + 1, 1, 1)))
    return holidays


def _local(when: datetime) -> datetime:
    if when.tzinfo is None or when.utcoffset() is None:
        raise ValueError("Market timestamps must be timezone-aware")
    return when.astimezone(ET)


def is_trading_day(day: date) -> bool:
    return day.weekday() < 5 and day not in market_holidays(day.year)


def session_close(day: date) -> time:
    if day.weekday() == 4 and day.month == 11 and 22 <= day.day <= 28:
        return time(13)
    if day.month == 12 and day.day == 24 and day.weekday() < 5:
        return time(13)
    if (
        day.month == 7
        and day.day == 3
        and day.weekday() < 5
        and date(day.year, 7, 4).weekday() not in (5, 6)
    ):
        return time(13)
    return time(16)


def market_is_open(when: datetime) -> bool:
    local = _local(when)
    return is_trading_day(local.date()) and time(9, 30) <= local.time().replace(
        tzinfo=None
    ) < session_close(local.date())


def entry_time_allowed(
    when: datetime, minutes_after_open: int = 5, minutes_before_close: int = 30
) -> bool:
    local = _local(when)
    if not market_is_open(local):
        return False
    opening = datetime.combine(local.date(), time(9, 30), ET) + timedelta(
        minutes=minutes_after_open
    )
    closing = datetime.combine(local.date(), session_close(local.date()), ET) - timedelta(
        minutes=minutes_before_close
    )
    return opening <= local < closing


def flatten_due(when: datetime, flatten_at: time = time(15, 50)) -> bool:
    local = _local(when)
    close = session_close(local.date())
    return is_trading_day(local.date()) and local.time().replace(tzinfo=None) >= min(
        flatten_at, close
    )
