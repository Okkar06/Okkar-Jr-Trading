"""ROADMAP 20 (SAFETY): guarded live orders. Fake Tiger clients only: no
network, no credentials, nothing is ever sent anywhere.

No real order may be placed unless EVERY lock is open: a signed ApprovedOrder,
live mode, LIVE_TRADING + --confirm-live, a passed live account check, and the
human's live_verification.yaml fully verified. Long only, whole shares.
"""

from __future__ import annotations

from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from zoneinfo import ZoneInfo

import pytest
import yaml

from tests.order_helpers import approved
from trading_bot import main
from trading_bot.execution.engine import TradeExecutor
from trading_bot.execution.tiger import (
    LIVE_VERIFICATION_FILE,
    OrderFill,
    TigerBroker,
    TigerOrderError,
    TigerOrderUncertain,
    load_live_verification,
)
from trading_bot.execution.tiger_live import TigerLiveBroker, position_mismatches
from trading_bot.fees import FeeModel
from trading_bot.risk.engine import RiskEngine

LIVE = "U1234567"
ET = ZoneInfo("America/New_York")
ITEMS = [
    "bar_time",
    "account_status",
    "whole_share_market_orders",
    "order_status_fields",
    "user_mark_accepted",
    "fees_match",
    "settlement_and_day_trading",
]


def checklist(tmp_path: Path, done: bool = True, **override: Any) -> Path:
    data: dict[str, Any] = {
        "verified_by": "Okkar",
        "verified_on": "2026-12-20",
        "items": dict.fromkeys(ITEMS, done),
    }
    data.update(override)
    path = tmp_path / "live_verification.yaml"
    path.write_text(yaml.safe_dump(data), encoding="utf-8")
    return path


class FakeTrade:
    def __init__(self, states: list[Any] | None = None, place: Any = 101) -> None:
        self.placed: list[Any] = []
        self.cancelled: list[int] = []
        self.states = states or [
            SimpleNamespace(active=False, filled=2, avg_fill_price=10.05, status="Filled")
        ]
        self.place = place
        self.cancel_error: Exception | None = None

    def place_order(self, order: Any) -> Any:
        self.placed.append(order)
        if isinstance(self.place, Exception):
            raise self.place
        return self.place

    def get_order(self, account: str, id: int) -> Any:
        state = self.states[0]
        if len(self.states) > 1:
            self.states.pop(0)
        if isinstance(state, Exception):
            raise state
        return state

    def cancel_order(self, account: str, id: int) -> Any:
        self.cancelled.append(id)
        if self.cancel_error is not None:
            raise self.cancel_error
        return id


def live_broker(
    tmp_path: Path, fake: FakeTrade, *, verified: bool = True, **kw: Any
) -> TigerBroker:
    broker = TigerBroker(
        kw.get("live_enabled", True),
        kw.get("confirm_live", True),
        trade_client=fake,
        account=LIVE,
        mode=kw.get("mode", "live"),
    )
    broker.account_checked = kw.get("checked", True)
    broker.verification_path = checklist(tmp_path, verified)
    clock = [0.0]
    broker.monotonic = lambda: clock[0]
    broker.sleep = lambda seconds: clock.__setitem__(0, clock[0] + seconds)
    return broker


# --- The human's checklist ----------------------------------------------------------------


def test_the_checklist_unlocks_only_when_complete(tmp_path: Path) -> None:
    assert load_live_verification(checklist(tmp_path)).missing() == []
    assert load_live_verification(checklist(tmp_path, done=False)).missing()[:7] == ITEMS
    assert load_live_verification(checklist(tmp_path, verified_by="")).missing() == ["verified_by"]
    assert load_live_verification(checklist(tmp_path, verified_on=" ")).missing() == ["verified_on"]


@pytest.mark.parametrize(
    "content",
    [
        "",
        "items: [",
        "verified_by: x",
        yaml.safe_dump({"verified_by": "x", "verified_on": "y", "items": {"bar_time": "yes"}}),
    ],
)
def test_an_unreadable_checklist_counts_as_nothing_verified(tmp_path: Path, content: str) -> None:
    path = tmp_path / "v.yaml"
    path.write_text(content, encoding="utf-8")
    assert len(load_live_verification(path).missing()) == 9
    assert len(load_live_verification(tmp_path / "missing.yaml").missing()) == 9


def test_the_shipped_checklist_has_the_expected_items() -> None:
    raw = yaml.safe_load(LIVE_VERIFICATION_FILE.read_text(encoding="utf-8"))
    assert sorted(raw["items"]) == sorted(ITEMS)


def test_the_bot_never_writes_the_checklist() -> None:
    """Only the human edits live_verification.yaml: no bot module that
    mentions it writes YAML or files."""
    root = Path(__file__).parents[2] / "trading_bot"
    for path in root.rglob("*.py"):
        text = path.read_text(encoding="utf-8")
        if "live_verification" in text:
            assert "safe_dump" not in text and "write_text" not in text, path.name


# --- Every lock must be open ----------------------------------------------------------------


@pytest.mark.parametrize(
    ("kw", "reason"),
    [
        ({"mode": "paper"}, "not in live mode"),
        ({"live_enabled": False}, "LIVE_TRADING"),
        ({"confirm_live": False}, "LIVE_TRADING"),
        ({"checked": False}, "account check"),
        ({"verified": False}, "not verified"),
    ],
)
def test_no_order_reaches_tiger_with_any_lock_closed(
    tmp_path: Path, kw: dict[str, Any], reason: str
) -> None:
    fake = FakeTrade()
    broker = live_broker(tmp_path, fake, **kw)
    with pytest.raises(RuntimeError, match=f"disabled.*{reason}"):
        broker.execute(approved("AAPL", "buy", 2), 10)
    assert fake.placed == []


@pytest.mark.parametrize("order", [("AAPL", "buy", 1), {"symbol": "AAPL"}, None])
def test_only_approved_orders_reach_tiger(tmp_path: Path, order: Any) -> None:
    fake = FakeTrade()
    with pytest.raises(PermissionError):
        live_broker(tmp_path, fake).execute(order, 10)
    assert fake.placed == []


@pytest.mark.parametrize(
    ("side", "quantity", "message"),
    [
        ("short", 1, "long only"),
        ("cover", 1, "long only"),
        ("buy", 1.5, "whole shares"),
        ("buy", 0.5, "whole shares"),
    ],
)
def test_shorts_and_fractional_orders_never_reach_tiger(
    tmp_path: Path, side: str, quantity: float, message: str
) -> None:
    fake = FakeTrade()
    with pytest.raises(TigerOrderError, match=message):
        live_broker(tmp_path, fake).execute(approved("AAPL", side, quantity), 10)
    assert fake.placed == []


# --- The order and its fill ----------------------------------------------------------------


def test_a_whole_share_market_order_with_the_client_order_id(tmp_path: Path) -> None:
    fake = FakeTrade()
    order = approved("AAPL", "buy", 2)
    fill = live_broker(tmp_path, fake).execute(order, 10)
    assert fill == OrderFill(101, 2.0, 10.05)
    [sent] = fake.placed
    assert (sent.account, sent.action, sent.order_type, sent.quantity) == (LIVE, "BUY", "MKT", 2)
    assert (sent.contract.symbol, sent.contract.currency, sent.time_in_force) == (
        "AAPL",
        "USD",
        "DAY",
    )
    assert sent.user_mark == "okj-" + order.decision_id


def test_a_slow_order_is_cancelled_and_a_partial_fill_kept(tmp_path: Path) -> None:
    working = SimpleNamespace(active=True, filled=0, avg_fill_price=0, status="Submitted")
    partial = SimpleNamespace(active=False, filled=1, avg_fill_price=10.1, status="Cancelled")
    fake = FakeTrade([working] * 61 + [partial])  # 30 s of polls, then the cancel
    fill = live_broker(tmp_path, fake).execute(approved("AAPL", "buy", 2), 10)
    assert fake.cancelled == [101] and fill.quantity == 1.0


def test_an_unfilled_order_is_an_error_not_a_position(tmp_path: Path) -> None:
    fake = FakeTrade([SimpleNamespace(active=False, filled=0, avg_fill_price=0, status="Inactive")])
    with pytest.raises(TigerOrderError, match="without a fill"):
        live_broker(tmp_path, fake).execute(approved("AAPL", "buy", 2), 10)


@pytest.mark.parametrize(
    "setup",
    [
        lambda f: setattr(f, "place", TimeoutError("network")),
        lambda f: setattr(f, "place", None),
        lambda f: setattr(f, "place", True),
        lambda f: (
            setattr(f, "states", [SimpleNamespace(active=True, filled=0, avg_fill_price=0)]),
            setattr(f, "cancel_error", OSError("x")),
        ),
        lambda f: setattr(f, "states", [SimpleNamespace(active=True, filled=0, avg_fill_price=0)]),
        lambda f: setattr(
            f, "states", [SimpleNamespace(active=False, filled="2", avg_fill_price=10)]
        ),
        lambda f: setattr(
            f, "states", [SimpleNamespace(active=False, filled=2, avg_fill_price=float("nan"))]
        ),
    ],
)
def test_unclear_outcomes_raise_uncertain(tmp_path: Path, setup: Any) -> None:
    fake = FakeTrade()
    setup(fake)
    with pytest.raises(TigerOrderUncertain, match="check"):
        live_broker(tmp_path, fake).execute(approved("AAPL", "buy", 2), 10)


# --- The live broker books what Tiger filled ------------------------------------------------


class FakeTiger:
    def __init__(self, result: Any) -> None:
        self.result = result
        self.orders: list[Any] = []

    def execute(self, order: Any, price: float) -> Any:
        self.orders.append(order)
        if isinstance(self.result, Exception):
            raise self.result
        return self.result


def live(tiger: FakeTiger, cash: float = 1000, **kw: Any) -> TigerLiveBroker:
    return TigerLiveBroker(cash, FeeModel(minimum_per_order_usd=1), tiger=tiger, **kw)  # type: ignore[arg-type]


def test_fills_are_booked_at_tigers_price_and_quantity() -> None:
    broker = live(FakeTiger(OrderFill(7, 2.0, 10.05)))
    order = approved("AAPL", "buy", 3, stop_loss=9.0)
    result = broker.execute(order, 10)
    assert result["tiger_order_id"] == 7 and result["fill_price"] == 10.05
    assert broker.positions() == {"AAPL": 2.0}  # a partial fill is booked as filled
    assert broker.cash == pytest.approx(1000 - 2 * 10.05 - 1)
    with pytest.raises(PermissionError):
        broker.execute(order, 10)  # the same approval can never trade twice


@pytest.mark.parametrize(
    ("order", "cash", "message"),
    [
        (approved("AAPL", "sell", 1), 1000, "No long position"),
        (approved("AAPL", "buy", 99), 1000, "Insufficient cash"),
        (approved("AAPL", "short", 1), 1000, "long only"),
    ],
)
def test_bad_orders_are_refused_before_tiger(order: Any, cash: float, message: str) -> None:
    tiger = FakeTiger(OrderFill(1, 1.0, 10.0))
    with pytest.raises(ValueError, match=message):
        live(tiger, cash).execute(order, 10.5)
    assert tiger.orders == []


def test_an_unclear_outcome_trips_the_kill_switch_and_is_never_resent() -> None:
    risk = RiskEngine()
    tiger = FakeTiger(TigerOrderUncertain("network"))
    broker = live(tiger, on_uncertain=risk.trip_kill_switch)
    order = approved("AAPL", "buy", 1)
    with pytest.raises(TigerOrderUncertain):
        broker.execute(order, 10)
    assert risk.kill_switch and broker.positions() == {}
    with pytest.raises(PermissionError):
        broker.execute(order, 10)
    assert len(tiger.orders) == 1


def test_a_fill_that_cannot_be_booked_trips_the_kill_switch() -> None:
    risk = RiskEngine()
    broker = live(FakeTiger(OrderFill(9, 5.0, 10.0)), on_uncertain=risk.trip_kill_switch)
    with pytest.raises(TigerOrderUncertain, match="could not be booked"):
        broker.execute(approved("AAPL", "buy", 2), 10)  # Tiger "filled" more than approved
    assert risk.kill_switch


def test_executor_round_trip_through_the_live_broker() -> None:
    tiger = FakeTiger(OrderFill(1, 0, 0))
    broker = live(tiger)
    executor = TradeExecutor(broker, RiskEngine(), FeeModel(minimum_per_order_usd=1))
    tiger.result = OrderFill(1, 2.0, 100.0)  # the risk engine sizes 2 shares
    result = executor.enter(
        "AAPL",
        entry_price=100,
        stop_price=96,
        take_profit=110,
        when=datetime(2024, 1, 3, 10, 0, tzinfo=ET),
        data_age_seconds=0,
        halted=False,
        regime="CALM_TREND",
        live_mode=True,
    )
    assert result is not None and broker.positions() == {"AAPL": 2.0}
    tiger.result = OrderFill(2, 2.0, 95.5)
    closed = executor.manage_bar("AAPL", {"open": 97, "high": 97, "low": 95, "close": 96})
    assert closed is not None and closed["fill_price"] == 95.5
    assert [order.side for order in tiger.orders] == ["buy", "sell"]
    assert broker.positions() == {}


def test_position_mismatches() -> None:
    assert position_mismatches({"AAPL": 2}, {"AAPL": 2.0}) == []
    assert position_mismatches({"AAPL": 2}, {}) == ["AAPL: bot 2, Tiger 0"]
    assert position_mismatches({}, {"MSFT": 1}) == ["MSFT: bot 0, Tiger 1"]


# --- The live command -------------------------------------------------------------------------


def test_live_without_both_guards_never_connects(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(main.Settings, "from_env", classmethod(lambda cls, env_file=None: cls()))
    calls: list[str] = []
    monkeypatch.setattr(TigerBroker, "connect", classmethod(lambda cls, *a, **k: calls.append("c")))
    with pytest.raises(RuntimeError, match="LIVE_TRADING"):
        main.main(["live", "--confirm-live"])
    assert calls == []


def test_live_with_an_incomplete_checklist_refuses(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setattr(
        main.Settings, "from_env", classmethod(lambda cls, env_file=None: cls(live_trading=True))
    )
    broker = live_broker(tmp_path, FakeTrade(), verified=False)
    monkeypatch.setattr(TigerBroker, "connect", classmethod(lambda cls, *a, **k: broker))
    with pytest.raises(RuntimeError, match="remains disabled.*not verified"):
        main.main(["live", "--confirm-live"])
