"""Persisted paper account and startup reconciliation (ROADMAP 8).

The paper broker's ledger (cash, realized P&L, fees, today's P&L; exact
decimal strings) and open positions are written atomically to a JSON file
(default data/paper_state.json, gitignored) after every change.

At startup `open_paper_broker` restores that file and reconciles it with the
persisted risk state (trading_bot/risk/state.py). Fail closed: on any problem
the kill switch is turned on, with the reason, and only the human can reset
it. Exits stay allowed, so restored positions can still be closed. Problems:
  - the paper file is unreadable, corrupt or invalid (then the broker starts
    with no positions and the configured starting cash, and trading is blocked);
  - the paper file is missing although the risk state has history (a peak
    equity or trades today): the paper account was lost;
  - the paper file exists but the risk state is fresh: the risk state was lost
    (its kill switch, peak equity and trade count would be wrong);
  - restored shorts while shorts are disabled.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from decimal import Decimal, InvalidOperation
from math import isfinite
from pathlib import Path
from typing import Any

from trading_bot.atomic_file import atomic_write_text
from trading_bot.execution.paper import PaperBroker, Position, to_decimal
from trading_bot.fees import ZERO_FEE_MODEL, FeeSchedule
from trading_bot.risk.engine import RiskEngine

DEFAULT_PAPER_STATE_PATH = Path("data/paper_state.json")
STATE_VERSION = 1
_MONEY = ("cash", "realized_pnl", "total_fees", "daily_pnl")
_POSITION_FIELDS = frozenset(Position.__dataclass_fields__)
_OPTIONAL_LEVELS = ("stop_loss", "take_profit", "trailing_stop", "trailing_distance")


class PaperStateError(ValueError):
    """The paper state file cannot be trusted."""


class PaperStateStore:
    """Reads and atomically writes the paper account as JSON."""

    def __init__(self, path: str | Path = DEFAULT_PAPER_STATE_PATH) -> None:
        self.path = Path(path)

    def exists(self) -> bool:
        return self.path.exists()

    def save(self, broker: PaperBroker) -> None:
        payload = {
            "version": STATE_VERSION,
            **{name: str(value) for name, value in broker.ledger().items()},
            "closed_trades": broker.closed_trades,
            "positions": {
                symbol: {name: getattr(position, name) for name in sorted(_POSITION_FIELDS)}
                for symbol, position in sorted(broker.positions_by_symbol.items())
            },
        }
        atomic_write_text(self.path, json.dumps(payload, indent=2, sort_keys=True))

    def load(self) -> dict[str, Any]:
        """The validated state. Raises PaperStateError if it cannot be trusted."""
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
            return _validate(raw)
        except (OSError, ValueError, TypeError, InvalidOperation) as error:
            raise PaperStateError(
                f"paper state file {self.path} unreadable ({type(error).__name__})"
            ) from error


def _number(value: Any, name: str, *, positive: bool) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not isfinite(value):
        raise ValueError(f"{name} must be a finite number")
    if positive and value <= 0:
        raise ValueError(f"{name} must be positive")
    return float(value)


def _validate(raw: Any) -> dict[str, Any]:
    expected = {"version", *_MONEY, "closed_trades", "positions"}
    if not isinstance(raw, dict) or set(raw) != expected:
        raise ValueError("paper state must have exactly the expected keys")
    if raw["version"] != STATE_VERSION:
        raise ValueError(f"unsupported paper state version {raw['version']!r}")
    money: dict[str, Decimal] = {}
    for name in _MONEY:
        if not isinstance(raw[name], str):
            raise TypeError(f"{name} must be a decimal string")
        money[name] = to_decimal(raw[name])
    if money["cash"] < 0 or money["total_fees"] < 0:
        raise ValueError("cash and fees cannot be negative")
    closed = raw["closed_trades"]
    if isinstance(closed, bool) or not isinstance(closed, int) or closed < 0:
        raise ValueError("invalid closed trade count")
    if not isinstance(raw["positions"], dict):
        raise TypeError("positions must be an object")
    positions: dict[str, Position] = {}
    for symbol, fields in raw["positions"].items():
        if not isinstance(symbol, str) or not symbol:
            raise ValueError("invalid position symbol")
        if not isinstance(fields, dict) or set(fields) != _POSITION_FIELDS:
            raise ValueError(f"position {symbol} must have exactly the expected fields")
        quantity = _number(fields["quantity"], "quantity", positive=False)
        if quantity == 0:
            raise ValueError(f"position {symbol} has zero quantity")
        levels = {
            name: None
            if fields[name] is None
            else _number(fields[name], f"{symbol} {name}", positive=True)
            for name in _OPTIONAL_LEVELS
        }
        positions[symbol] = Position(
            quantity=quantity,
            average_price=_number(fields["average_price"], "average price", positive=True),
            entry_fees=_number(fields["entry_fees"], "entry fees", positive=False),
            **levels,
        )
        if positions[symbol].entry_fees < 0:
            raise ValueError(f"position {symbol} has negative entry fees")
    return {**money, "closed_trades": closed, "positions": positions}


def reconcile(
    store: PaperStateStore, risk: RiskEngine, *, allow_shorts: bool
) -> tuple[dict[str, Any] | None, list[str]]:
    """Restored state (None when there is none or it is untrusted) and every
    problem found, comparing the paper file with the risk state."""
    risk_has_history = risk.state.peak_equity > 0 or risk.state.trades_today > 0
    if not store.exists():
        if risk_has_history:
            return None, ["paper state file is missing but the risk state has history"]
        return None, []
    try:
        state = store.load()
    except PaperStateError as error:
        return None, [str(error)]
    problems = []
    if not risk_has_history:
        problems.append("paper state exists but the risk state is fresh (risk state lost?)")
    shorts = sorted(symbol for symbol, pos in state["positions"].items() if pos.quantity < 0)
    if shorts and not allow_shorts:
        problems.append(f"restored short positions {shorts} while shorts are disabled")
    return state, problems


def open_paper_broker(
    store: PaperStateStore,
    risk: RiskEngine,
    *,
    starting_cash: float | Decimal = 100.0,
    fee_model: FeeSchedule = ZERO_FEE_MODEL,
    slippage_bps: float = 5.0,
    allow_shorts: bool = False,
    fractional_shares: bool = True,
    broker_factory: Callable[..., PaperBroker] = PaperBroker,
) -> PaperBroker:
    """Start the paper broker for a session: restore the saved account,
    reconcile it with the risk state, and turn the kill switch on (with the
    reasons) if anything does not match. Saves the state it starts from.
    `broker_factory` builds the broker (the live session passes one that
    sends each order to Tiger; ROADMAP 20)."""
    state, problems = reconcile(store, risk, allow_shorts=allow_shorts)
    broker = broker_factory(
        starting_cash=state["cash"] if state else starting_cash,
        fee_model=fee_model,
        slippage_bps=slippage_bps,
        allow_shorts=allow_shorts,
        fractional_shares=fractional_shares,
    )
    if state is not None:
        broker.restore(
            realized_pnl=state["realized_pnl"],
            total_fees=state["total_fees"],
            daily_pnl=state["daily_pnl"],
            closed_trades=state["closed_trades"],
            positions=state["positions"],
        )
    if problems:
        risk.trip_kill_switch("paper reconciliation failed: " + "; ".join(problems))
    else:
        # Record the starting equity now, so the risk state has history as soon
        # as a paper file exists (a crash before the first trade must not look
        # like a lost risk state on the next start).
        risk.record_equity(broker.equity())
    untrusted_file = state is None and store.exists()
    if not untrusted_file:  # never overwrite a file the human must inspect
        broker.attach_store(store)
    return broker
