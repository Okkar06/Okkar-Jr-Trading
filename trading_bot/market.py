"""NYSE trading calendar and intraday time windows.

The calendar comes from the exchange_calendars library (XNYS), which replaced
the hand-written holiday rules (ROADMAP 3). It covers holidays, early closes
and unscheduled closures (e.g. national days of mourning); keep the library
up to date (dependabot) so newly announced closures are known.

Fail closed: a date outside the supported range raises instead of guessing.
The range ends in 2030 on purpose: from 2038 the library returns summer close
times an hour early (it stops applying daylight saving time). Extend
CALENDAR_END, after checking the library, before trading past it.

Time windows (entry buffer after the open and before the close, the flatten
time, the early-close flatten margin) default to the values in Settings.
"""

from __future__ import annotations

import warnings
from datetime import date, datetime, time, timedelta
from functools import lru_cache
from zoneinfo import ZoneInfo

from trading_bot.config.settings import Settings

ET = ZoneInfo("America/New_York")
CALENDAR_START = date(2000, 1, 3)
CALENDAR_END = date(2030, 12, 31)

_SETTINGS = Settings()
DEFAULT_FLATTEN_MINUTES_BEFORE_CLOSE = _SETTINGS.flatten_minutes_before_close


@lru_cache(maxsize=1)
def _sessions() -> dict[date, tuple[time, time]]:
    """Every XNYS session in range: date -> (open, close) in New York time."""
    import exchange_calendars as xc

    with warnings.catch_warnings():
        warnings.simplefilter("ignore")  # library notices about its own data range
        calendar = xc.get_calendar(
            "XNYS", start=CALENDAR_START.isoformat(), end=CALENDAR_END.isoformat()
        )
    return {
        session.date(): (opened.tz_convert(ET).time(), closed.tz_convert(ET).time())
        for session, opened, closed in zip(
            calendar.sessions, calendar.opens, calendar.closes, strict=True
        )
    }


def _check_range(day: date) -> None:
    if not CALENDAR_START <= day <= CALENDAR_END:
        raise ValueError(
            f"{day} is outside the supported market calendar "
            f"({CALENDAR_START} to {CALENDAR_END}); refusing to guess"
        )


def _local(when: datetime) -> datetime:
    if when.tzinfo is None or when.utcoffset() is None:
        raise ValueError("Market timestamps must be timezone-aware")
    return when.astimezone(ET)


def is_trading_day(day: date) -> bool:
    _check_range(day)
    return day in _sessions()


def session_open(day: date) -> time:
    """Regular-session open (09:30 ET on normal days). Raises on a closed day."""
    _check_range(day)
    if day not in _sessions():
        raise ValueError(f"{day} is not a trading day")
    return _sessions()[day][0]


def session_close(day: date) -> time:
    """Regular-session close: 16:00 ET, or 13:00 ET on early-close days.
    Returns 16:00 for a closed day (callers check is_trading_day first)."""
    _check_range(day)
    session = _sessions().get(day)
    return session[1] if session else time(16)


def market_is_open(when: datetime) -> bool:
    local = _local(when)
    day = local.date()
    if not is_trading_day(day):
        return False
    opened, closed = _sessions()[day]
    return opened <= local.time().replace(tzinfo=None) < closed


def entry_time_allowed(
    when: datetime,
    minutes_after_open: int = _SETTINGS.no_entry_minutes_after_open,
    minutes_before_close: int = _SETTINGS.no_entry_minutes_before_close,
) -> bool:
    local = _local(when)
    if not market_is_open(local):
        return False
    day = local.date()
    opening = datetime.combine(day, session_open(day), ET) + timedelta(minutes=minutes_after_open)
    closing = datetime.combine(day, session_close(day), ET) - timedelta(
        minutes=minutes_before_close
    )
    return opening <= local < closing


def flatten_due(
    when: datetime,
    flatten_at: time = _SETTINGS.flatten_time,
    minutes_before_close: int = DEFAULT_FLATTEN_MINUTES_BEFORE_CLOSE,
) -> bool:
    """True once positions must be flattened: at `flatten_at`, or
    `minutes_before_close` before the session close if that is earlier
    (early-close days), so exits fill before the bell."""
    if minutes_before_close <= 0:
        raise ValueError("minutes_before_close must be positive")
    local = _local(when)
    day = local.date()
    if not is_trading_day(day):
        return False
    close = datetime.combine(day, session_close(day), ET)
    latest = (close - timedelta(minutes=minutes_before_close)).time()
    return local.time().replace(tzinfo=None) >= min(flatten_at, latest)
