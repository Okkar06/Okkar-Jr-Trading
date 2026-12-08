from __future__ import annotations

from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

ET = ZoneInfo("America/New_York")

# Unscheduled full-day NYSE closures since 2015 (national days of mourning).
# New ones are announced at short notice: the exchange_calendars cross-check
# test flags any the library knows about. Roadmap item 3 replaces this module
# with an exchange-calendar library.
SPECIAL_CLOSURES = frozenset(
    {
        date(2018, 12, 5),  # President George H. W. Bush
        date(2025, 1, 9),  # President Jimmy Carter
    }
)

DEFAULT_FLATTEN_MINUTES_BEFORE_CLOSE = 10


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
    """Gregorian Easter Sunday (anonymous / Meeus-Jones-Butcher algorithm)."""
    a = year % 19
    century, c = divmod(year, 100)
    d, e = divmod(century, 4)
    f = (century + 8) // 25
    g = (century - f + 1) // 3
    h = (19 * a + century - d - g + 15) % 30
    i, k = divmod(c, 4)
    weekday_offset = (32 + 2 * e + 2 * i - h - k) % 7
    m = (a + 11 * h + 22 * weekday_offset) // 451
    month, day = divmod(h + weekday_offset - 7 * m + 114, 31)
    return date(year, month, day + 1)


def _thanksgiving(year: int) -> date:
    return _nth_weekday(year, 11, 3, 4)


def market_holidays(year: int) -> set[date]:
    new_year = date(year, 1, 1)
    holidays = {
        _nth_weekday(year, 1, 0, 3),
        _nth_weekday(year, 2, 0, 3),
        _easter(year) - timedelta(days=2),
        _last_weekday(year, 5, 0),
        _observed(date(year, 7, 4)),
        _nth_weekday(year, 9, 0, 1),
        _thanksgiving(year),
        _observed(date(year, 12, 25)),
    }
    # NYSE rule: New Year's Day on a Saturday is not observed on the Friday
    # before (that Friday is Dec 31 of the prior year, a normal session).
    if new_year.weekday() != 5:
        holidays.add(_observed(new_year))
    if year >= 2022:
        holidays.add(_observed(date(year, 6, 19)))
    holidays.update(day for day in SPECIAL_CLOSURES if day.year == year)
    return holidays


def _local(when: datetime) -> datetime:
    if when.tzinfo is None or when.utcoffset() is None:
        raise ValueError("Market timestamps must be timezone-aware")
    return when.astimezone(ET)


def is_trading_day(day: date) -> bool:
    return day.weekday() < 5 and day not in market_holidays(day.year)


def session_close(day: date) -> time:
    if day == _thanksgiving(day.year) + timedelta(days=1):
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


def flatten_due(
    when: datetime,
    flatten_at: time = time(15, 50),
    minutes_before_close: int = DEFAULT_FLATTEN_MINUTES_BEFORE_CLOSE,
) -> bool:
    """True once positions must be flattened: at `flatten_at`, or
    `minutes_before_close` before the session close if that is earlier
    (early-close days), so exits fill before the bell."""
    if minutes_before_close <= 0:
        raise ValueError("minutes_before_close must be positive")
    local = _local(when)
    day = local.date()
    close = datetime.combine(day, session_close(day), ET)
    latest = (close - timedelta(minutes=minutes_before_close)).time()
    return is_trading_day(day) and local.time().replace(tzinfo=None) >= min(flatten_at, latest)
