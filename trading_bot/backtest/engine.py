"""Intraday backtester (ROADMAP 11).

The backtest drives the same code as paper trading: a TradeExecutor with an
in-memory PaperBroker and RiskEngine. So sizing, fees, the fee hurdle, the
regime rules (CRASH blocks, JUMPY shrinks, the spec's allowed_regimes), the
entry time window, the daily loss limit, exposure caps, trades per day, the
drawdown kill switch, exact Decimal money and the shared exit rule are the
paper ones, not a copy.

Per bar, in time order:
  1. A new New York date: a position still open from the previous date is
     closed at that date's last close ("session end"); the day is reset.
  2. A signal on the previous bar enters at this bar's open (plus slippage)
     through TradeExecutor.enter, with the regime of the session's closes up
     to the signal bar. Refusals are counted by reason.
  3. An open position is managed with this bar (TradeExecutor.manage_bar):
     stop, target, gaps, trailing stop. Then the flatten time closes it.
  4. The decision for the next bar uses this bar's signal (no look-ahead).
At the end of the data an open position is closed at the last close.
"""

from __future__ import annotations

import math
from dataclasses import asdict, dataclass, field
from datetime import date, datetime, time
from decimal import Decimal
from typing import Any

from trading_bot.config.loaders import load_risk_limits
from trading_bot.config.settings import Settings
from trading_bot.execution.engine import TradeExecutor
from trading_bot.execution.exits import exit_trigger, ratchet_trailing_stop
from trading_bot.execution.paper import PaperBroker
from trading_bot.fees import ZERO_FEE_MODEL, FeeSchedule
from trading_bot.logging_setup import DecisionLogger
from trading_bot.market import ET, flatten_due
from trading_bot.regime.classifier import classify, session_closes
from trading_bot.risk.engine import RiskEngine, RiskLimits
from trading_bot.strategies.spec_engine import StrategySpec, evaluate

# Defaults come from the config schemas (ROADMAP 2), not repeated literals.
_SETTINGS = Settings()
_LIMITS = load_risk_limits()

# The exit rule is shared with paper through TradeExecutor.manage_bar; these
# are the functions it uses (tests/safety/test_paper_exits.py checks this).
SHARED_EXIT_RULE = (exit_trigger, ratchet_trailing_stop)


@dataclass
class BacktestReport:
    initial_equity: float
    final_equity: float
    net_return_pct: float
    sharpe: float
    max_drawdown_pct: float
    win_rate_pct: float
    profit_factor: float | None
    average_win: float
    average_loss: float
    trades: int
    total_fees: float
    fee_skipped_pct: float
    buy_and_hold_return_pct: float
    trades_detail: list[dict]
    # Entries refused by sizing or the risk engine, by reason.
    skipped_by_reason: dict[str, int] = field(default_factory=dict)

    def to_dict(self) -> dict:
        return asdict(self)


def _atr(spec: StrategySpec, bars: list[dict], index: int, values: dict) -> float:
    """ATR at bars[index]: the spec's first ATR indicator if it has a value,
    else a 14-bar average true range ending at that bar."""
    indicator = next((item for item in spec.indicators if item.type == "ATR"), None)
    if indicator is not None and values.get(indicator.id) is not None:
        return float(values[indicator.id])
    period = 14
    recent = bars[max(0, index + 1 - period) : index + 1]
    ranges = []
    for position, bar in enumerate(recent):
        previous = recent[position - 1]["close"] if position else bar["close"]
        ranges.append(
            max(bar["high"] - bar["low"], abs(bar["high"] - previous), abs(bar["low"] - previous))
        )
    return sum(ranges) / len(ranges) if ranges else 0


def _distance(exit_config, entry: float, risk: float, atr: float) -> float:
    kind, value = exit_config.type, float(exit_config.value)
    if kind == "percent":
        return entry * value
    if kind == "atr":
        return atr * value
    if kind == "r_multiple":
        return risk * value
    raise ValueError(f"Unknown exit type: {kind}")


def _enter(
    spec: StrategySpec,
    executor: TradeExecutor,
    symbol: str,
    bars: list[dict],
    index: int,
    values: dict,
    buy: float,
) -> dict[str, Any] | None:
    """Enter at bars[index]'s open for the signal on bars[index - 1]. Levels
    are set from the expected fill (the open plus slippage), as before."""
    entry_bar = bars[index]
    entry = float(entry_bar["open"]) * buy
    atr = _atr(spec, bars, index - 1, values)
    risk_distance = _distance(spec.exit.stop_loss, entry, entry * 0.01, atr)
    target_distance = _distance(spec.exit.take_profit, entry, risk_distance, atr)
    trailing = (
        _distance(spec.exit.trailing_stop, entry, risk_distance, atr)
        if spec.exit.trailing_stop
        else None
    )
    # The broker sets the trailing stop from the actual fill; the position's
    # active stop is the tighter of the two (as in paper).
    stop = entry - risk_distance
    try:
        regime = classify(session_closes(bars, index - 1))
    except ValueError:
        regime = None  # fail closed: the risk engine refuses an unknown regime
    result = executor.enter(
        symbol,
        entry_price=float(entry_bar["open"]),
        stop_price=stop,
        take_profit=entry + target_distance,
        trailing_distance=trailing,
        when=entry_bar["timestamp"],
        data_age_seconds=0.0,
        halted=False,
        regime=None if regime is None else regime.value,
        allowed_regimes=spec.allowed_regimes,
    )
    if result is None:
        return None
    return {
        "entry_time": entry_bar["timestamp"].isoformat(),
        "entry_price": result["fill_price"],
        "quantity": result["quantity"],
        "regime": regime.value if regime is not None else None,
        "_entry_fee": result["fee"],
    }


class _SkipRecorder(DecisionLogger):
    """Collects the executor's skip reasons instead of logging each one."""

    def __init__(self) -> None:
        super().__init__()
        self.skips: dict[str, int] = {}

    def log(self, *, symbol: str, decision: str, reason: str, inputs: dict, outcome: str) -> None:
        if decision == "SKIP":
            self.skips[reason] = self.skips.get(reason, 0) + 1


def _is_fee_skip(reason: str) -> bool:
    return reason == "fees too high" or (
        reason.startswith("position size is zero") and "fee" in reason
    )


def run_backtest(
    spec: StrategySpec,
    bars: list[dict],
    *,
    starting_equity: float = 100.0,
    fees: FeeSchedule = ZERO_FEE_MODEL,
    risk_fraction: float = _LIMITS.risk_per_trade_pct,
    fractional: bool = _SETTINGS.fractional_shares,
    fractional_precision: int = _SETTINGS.fractional_precision,
    max_position_fraction: float = _LIMITS.max_stock_exposure_pct,
    min_order_value: float = _SETTINGS.fractional_min_order_value,
    slippage_bps: float = 5.0,
    flatten_at: time = _SETTINGS.flatten_time,
    max_trades_per_day: int = _SETTINGS.max_trades_per_day,
    symbol: str = "BACKTEST",
) -> BacktestReport:
    """Run a single-symbol intraday backtest through the paper execution path
    (see the module docstring). Long only: a short spec is refused."""
    if spec.side != "long":
        raise ValueError("The backtester is long-only (ALLOW_SHORTS=false)")
    bars = sorted(bars, key=lambda bar: bar["timestamp"])
    if any(bar["timestamp"].tzinfo is None or bar["timestamp"].utcoffset() is None for bar in bars):
        raise ValueError("Backtest timestamps must be timezone-aware")
    limits = RiskLimits(
        risk_per_trade_pct=risk_fraction, max_stock_exposure_pct=max_position_fraction
    )
    broker = PaperBroker(
        starting_equity,
        fee_model=fees,
        slippage_bps=slippage_bps,
        fractional_shares=fractional,
    )
    risk = RiskEngine(limits)
    recorder = _SkipRecorder()
    executor = TradeExecutor(
        broker,
        risk,
        fees,
        max_trades_per_day=max_trades_per_day,
        fractional=fractional,
        precision=fractional_precision,
        fractional_min_order_value=min_order_value,
        decision_logger=recorder,
    )
    buy = 1 + slippage_bps / 10_000
    # One pass; evaluations[i] uses only bars[: i + 1] (ROADMAP 10).
    evaluations = evaluate(spec, bars)
    equity_curve = [starting_equity]
    trades: list[dict] = []
    open_trade: dict[str, Any] | None = None
    realized_before = Decimal(0)
    day: date | None = None

    def close_trade(result: dict[str, Any], when: datetime, reason: str) -> None:
        nonlocal open_trade, realized_before
        assert open_trade is not None
        realized = broker.ledger()["realized_pnl"]
        trades.append(
            {
                **open_trade,
                "exit_time": when.isoformat(),
                "exit_price": result["fill_price"],
                "net_pnl": float(realized - realized_before),
                "fees": open_trade.pop("_entry_fee") + result["fee"],
                "exit_reason": reason,
            }
        )
        realized_before = realized
        open_trade = None
        equity_curve.append(broker.equity())

    def force_close(index: int, reason: str) -> None:
        """Close at bars[index]'s close through a reduce-only ApprovedOrder."""
        position = broker.positions_by_symbol[symbol]
        order = risk.approve_exit(
            symbol=symbol,
            position_quantity=position.quantity,
            quantity=abs(position.quantity),
            reason=reason,
        )
        result = broker.execute(order, float(bars[index]["close"]))
        close_trade(result, bars[index]["timestamp"], reason)

    for j, bar in enumerate(bars):
        when: datetime = bar["timestamp"]
        local = when.astimezone(ET)
        if local.date() != day:
            if open_trade is not None:
                force_close(j - 1, "session end")
            if day is not None:
                executor.reset_day()
            day = local.date()
        signal_index = j - 1
        if (
            open_trade is None
            and signal_index >= 0
            and evaluations[signal_index].signal
            and bars[signal_index]["timestamp"].astimezone(ET).date() == day
        ):
            open_trade = _enter(
                spec, executor, symbol, bars, j, evaluations[signal_index].values, buy
            )
            if open_trade is not None:
                realized_before = broker.ledger()["realized_pnl"]
        if open_trade is not None:
            result = executor.manage_bar(symbol, bar)
            if result is not None:
                close_trade(result, when, result["exit_reason"])
            elif flatten_due(local, flatten_at):
                closed = executor.flatten(when, {symbol: float(bar["close"])}, flatten_at)
                close_trade(closed[0], when, "flatten")
    if open_trade is not None:
        force_close(len(bars) - 1, "data end")

    cash = broker.cash
    skipped = sum(count for reason, count in recorder.skips.items() if _is_fee_skip(reason))
    returns = [
        trades[index]["net_pnl"]
        / max(starting_equity + sum(t["net_pnl"] for t in trades[:index]), 1e-12)
        for index in range(len(trades))
    ]
    mean_return = sum(returns) / len(returns) if returns else 0
    variance = sum((value - mean_return) ** 2 for value in returns) / max(len(returns) - 1, 1)
    sharpe = mean_return / math.sqrt(variance) * math.sqrt(len(returns)) if variance else 0.0
    peak, max_drawdown = starting_equity, 0.0
    for value in equity_curve:
        peak = max(peak, value)
        if peak:
            max_drawdown = max(max_drawdown, (peak - value) / peak)
    wins = [trade["net_pnl"] for trade in trades if trade["net_pnl"] > 0]
    losses = [-trade["net_pnl"] for trade in trades if trade["net_pnl"] < 0]
    gross_loss = sum(losses)
    fees_total = sum(trade["fees"] for trade in trades)
    start_price = bars[0]["close"] if bars else 0
    hold_return = (bars[-1]["close"] / start_price - 1) * 100 if start_price and bars else 0
    return BacktestReport(
        initial_equity=starting_equity,
        final_equity=cash,
        net_return_pct=(cash / starting_equity - 1) * 100 if starting_equity else 0,
        sharpe=sharpe,
        max_drawdown_pct=max_drawdown * 100,
        win_rate_pct=len(wins) / len(trades) * 100 if trades else 0,
        profit_factor=sum(wins) / gross_loss if gross_loss else (None if wins else 0),
        average_win=sum(wins) / len(wins) if wins else 0,
        average_loss=-sum(losses) / len(losses) if losses else 0,
        trades=len(trades),
        total_fees=fees_total,
        fee_skipped_pct=skipped / max(skipped + len(trades), 1) * 100,
        buy_and_hold_return_pct=hold_return,
        trades_detail=trades,
        skipped_by_reason=dict(sorted(recorder.skips.items())),
    )
