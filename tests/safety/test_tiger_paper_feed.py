"""ROADMAP 19: the live Tiger bar feed, headlines, warm-up, and the
`trading-bot paper` live-feed session. Fake SDK clients only."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from tests.safety.test_paper_loop import DAY, calm_day, session
from trading_bot import main
from trading_bot.clock import FakeClock
from trading_bot.data.tiger_feed import TigerBarFeed, period_floor
from trading_bot.data.tiger_news import TigerHeadlines
from trading_bot.data.tiger_source import TigerDataError

OPEN = datetime(2024, 1, 3, 14, 30, tzinfo=UTC)  # 09:30 ET


def bar(minute: int, close: float = 10.0) -> dict[str, Any]:
    return {
        "timestamp": OPEN + timedelta(minutes=minute),
        "symbol": "AAPL",
        "open": close,
        "high": close + 0.01,
        "low": close - 0.01,
        "close": close,
        "volume": 100,
    }


class FakeSource:
    """Serves bars whose open is in [start, end), like TigerDataSource."""

    def __init__(
        self, bars: list[dict[str, Any]], fail: bool = False, halted: bool | None = None
    ) -> None:
        self.bars_list, self.fail, self.halt = bars, fail, halted
        self.requests: list[tuple[datetime, datetime]] = []

    def bars(
        self, symbol: str, timeframe: str, start: datetime, end: datetime
    ) -> list[dict[str, Any]]:
        self.requests.append((start, end))
        if self.fail:
            raise TigerDataError("down")
        return [b for b in self.bars_list if start <= b["timestamp"] < end]

    def halted(self, symbol: str) -> bool | None:
        return self.halt


def feed(source: FakeSource) -> TigerBarFeed:
    return TigerBarFeed(source, ["AAPL"], "1min")  # type: ignore[arg-type]


def test_period_floor() -> None:
    when = OPEN + timedelta(minutes=7, seconds=30)
    assert period_floor(when, timedelta(minutes=1)) == OPEN + timedelta(minutes=7)
    assert period_floor(when, timedelta(minutes=5)) == OPEN + timedelta(minutes=5)


def test_only_completed_bars_are_returned_once_each() -> None:
    source = FakeSource([bar(m) for m in range(10)])
    live = feed(source)
    assert live.new_bars(OPEN + timedelta(minutes=2, seconds=5)) == [("AAPL", bar(1))]
    assert live.new_bars(OPEN + timedelta(minutes=2, seconds=50)) == []  # nothing new
    got = live.new_bars(OPEN + timedelta(minutes=5, seconds=1))
    assert [b["timestamp"] for _, b in got] == [OPEN + timedelta(minutes=m) for m in (2, 3, 4)]


def test_polls_between_bars_send_no_request() -> None:
    source = FakeSource([bar(m) for m in range(10)])
    live = feed(source)
    live.new_bars(OPEN + timedelta(minutes=2, seconds=1))
    for seconds in range(5, 60, 5):
        live.new_bars(OPEN + timedelta(minutes=2, seconds=seconds))
    assert len(source.requests) == 1


def test_errors_give_no_bars_and_turn_the_data_stale() -> None:
    assert feed(FakeSource([], fail=True)).new_bars(OPEN + timedelta(minutes=3)) == []


def test_history_marks_bars_as_seen() -> None:
    source = FakeSource([bar(m) for m in range(10)])
    live = feed(source)
    assert len(live.history("AAPL", OPEN, OPEN + timedelta(minutes=5, seconds=10))) == 5
    got = live.new_bars(OPEN + timedelta(minutes=7, seconds=1))
    assert [b["timestamp"] for _, b in got] == [OPEN + timedelta(minutes=m) for m in (5, 6)]


def test_headlines_are_recent_titles_only() -> None:
    now = datetime(2024, 1, 3, 12, 0, tzinfo=UTC)
    items = [
        SimpleNamespace(title="Fresh", pub_timestamp=now.timestamp() - 3600),
        SimpleNamespace(title="Old", pub_timestamp=now.timestamp() - 3 * 86400),
        SimpleNamespace(title=None, pub_timestamp=now.timestamp()),
        SimpleNamespace(title="Bad time", pub_timestamp="today"),
    ]
    calls: list[dict[str, Any]] = []

    class News:
        def get_stock_news(self, symbol: str, **kwargs: Any) -> Any:
            calls.append({"symbol": symbol, **kwargs})
            return SimpleNamespace(items=items)

    assert TigerHeadlines(News(), FakeClock(now))("AAPL") == ["Fresh"]
    assert calls == [{"symbol": "AAPL", "lang": "en_US", "page_count": 1, "page_size": 20}]


def test_warm_up_feeds_indicators_without_trading(tmp_path: Path) -> None:
    bars = calm_day(until=8)  # includes the 09:35 signal bar
    loop, _ = session(tmp_path, bars)
    assert loop.warm_up("AAPL", bars) == 8
    assert loop.warm_up("MSFT", bars) == 0  # not in this session's symbols
    assert loop.pending == {} and loop.broker.positions() == {}
    assert len(loop.history["AAPL"]) == 8
    assert loop.day == DAY


# --- The live-feed paper command refuses to start without everything ----------------------


@pytest.fixture
def paper_cli(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(main, "eligible_strategies", lambda mode: ["opening-range-breakout"])


def test_paper_without_the_bar_time_refuses(
    paper_cli: None, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.delenv("TIGER_BAR_TIME", raising=False)
    monkeypatch.setattr(main.Settings, "from_env", classmethod(lambda cls, env_file=None: cls()))
    with pytest.raises(RuntimeError, match="TIGER_BAR_TIME.*no orders were submitted"):
        main.main(["paper"])


def test_paper_without_tiger_credentials_refuses(
    paper_cli: None, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(
        main.Settings,
        "from_env",
        classmethod(lambda cls, env_file=None: cls(tiger_bar_time="open")),
    )
    monkeypatch.setattr(main, "SystemClock", lambda: FakeClock(OPEN))
    with pytest.raises(RuntimeError, match="Refused: .*no orders were submitted"):
        main.main(["paper"])


def test_paper_on_a_holiday_does_nothing(
    paper_cli: None, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(
        main.Settings,
        "from_env",
        classmethod(lambda cls, env_file=None: cls(tiger_bar_time="open")),
    )
    holiday = datetime(2024, 12, 25, 15, 0, tzinfo=UTC)
    monkeypatch.setattr(main, "SystemClock", lambda: FakeClock(holiday))
    assert main.main(["paper"]) == 0
    assert "not a trading day" in capsys.readouterr().out


def test_settings_read_the_bar_time(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("TIGER_BAR_TIME", "close")
    assert main.Settings.from_env(env_file=Path("none.env")).tiger_bar_time == "close"
    monkeypatch.setenv("TIGER_BAR_TIME", "middle")
    with pytest.raises(ValueError):
        main.Settings.from_env(env_file=Path("none.env"))


def test_a_full_live_feed_paper_session_with_fake_tiger(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """`trading-bot paper` end to end: account check, warm-up, live bars on a
    simulated clock, one trade, flatten, end-of-day review. Fake Tiger only."""
    import json

    from tests.safety.test_paper_loop import make_spec
    from trading_bot.data import tiger_news, tiger_source
    from trading_bot.execution import tiger

    specs = tmp_path / "specs"
    specs.mkdir()
    (specs / "loop-test.yaml").write_text(
        json.dumps(make_spec().model_dump(mode="json")), encoding="utf-8"
    )
    day_bars = calm_day()
    clock = FakeClock(day_bars[0]["timestamp"] + timedelta(seconds=1))
    checked: list[str] = []
    monkeypatch.setattr(
        tiger.TigerBroker,
        "connect",
        classmethod(lambda cls, s, mode, **kw: checked.append(mode)),
    )
    monkeypatch.setattr(tiger, "client_config", lambda s, mode: "config")
    monkeypatch.setattr(
        tiger_source.TigerDataSource,
        "connect",
        classmethod(lambda cls, config, bar_time=None: FakeSource(day_bars, halted=False)),
    )
    monkeypatch.setattr(
        tiger_news.TigerHeadlines, "connect", classmethod(lambda cls, config, c: lambda s: [])
    )
    monkeypatch.setattr(main, "SystemClock", lambda: clock)
    monkeypatch.setattr(main.time, "sleep", lambda seconds: clock.advance(seconds=seconds))
    monkeypatch.setattr(
        main.Settings,
        "from_env",
        classmethod(lambda cls, env_file=None: cls(tiger_bar_time="open")),
    )
    monkeypatch.setattr(main, "eligible_strategies", lambda mode: ["loop-test"])
    monkeypatch.setattr(main, "SPECS_DIR", specs)
    monkeypatch.setattr(main, "_universe", lambda: {"AAPL"})
    monkeypatch.chdir(tmp_path)

    assert main.main(["paper", "--no-news-check", "--state-dir", "state"]) == 0
    assert checked == ["paper"]
    review = (tmp_path / "reports" / f"end-of-day-{DAY.isoformat()}.md").read_text(encoding="utf-8")
    assert "- Trades: 1" in review
    paper = json.loads((tmp_path / "state" / "paper_state.json").read_text(encoding="utf-8"))
    assert paper["positions"] == {} and paper["closed_trades"] == 1
    assert (tmp_path / "state" / "heartbeat.json").exists()
