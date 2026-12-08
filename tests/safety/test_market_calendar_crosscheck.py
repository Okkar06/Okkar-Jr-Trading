"""Cross-check trading_bot.market against exchange_calendars (XNYS), offline.

Any disagreement on trading days or close times from 2015 through 2030 fails
the test, so a calendar bug (or a newly announced closure that the library
knows about) is caught before the bot trades on the wrong day.

The range stops at 2030 on purpose: from 2038 the reference library returns
summer close times one hour early (it stops applying daylight saving time),
which would be a false failure. Trading days were also checked to match for
2031-2050.
"""

import warnings
from datetime import date, timedelta

import pytest

from trading_bot.market import is_trading_day, session_close

xc = pytest.importorskip("exchange_calendars")

START, END = date(2015, 1, 1), date(2030, 12, 31)


def test_trading_days_and_close_times_match_xnys() -> None:
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        calendar = xc.get_calendar("XNYS", start=START.isoformat(), end=END.isoformat())
    closes = {
        session.date(): close.tz_convert("America/New_York").time()
        for session, close in zip(calendar.sessions, calendar.closes, strict=True)
    }
    mismatches = []
    day = START
    while day <= END:
        ours = is_trading_day(day)
        if ours != (day in closes):
            mismatches.append(f"{day} trading day: ours={ours} xnys={day in closes}")
        elif ours and session_close(day) != closes[day]:
            mismatches.append(f"{day} close: ours={session_close(day)} xnys={closes[day]}")
        day += timedelta(days=1)
    assert mismatches == []
