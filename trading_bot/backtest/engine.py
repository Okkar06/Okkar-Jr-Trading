from __future__ import annotations

import math
from dataclasses import asdict, dataclass
from datetime import time

from trading_bot.config.loaders import load_risk_limits
from trading_bot.config.settings import Settings
from trading_bot.execution.exits import exit_trigger, initial_trailing_stop, ratchet_trailing_stop
from trading_bot.fees import ZERO_FEE_MODEL, FeeSchedule
from trading_bot.market import ET, entry_time_allowed, flatten_due
from trading_bot.sizing import size_order, step_for_precision
from trading_bot.strategies.spec_engine import StrategySpec, evaluate

# Defaults come from the config schemas (ROADMAP 2), not repeated literals.
_SETTINGS = Settings()
_LIMITS = load_risk_limits()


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
) -> BacktestReport:
    """Run a conservative, single-symbol next-bar-open intraday backtest."""
    bars = sorted(bars, key=lambda bar: bar["timestamp"])
    if any(bar["timestamp"].tzinfo is None or bar["timestamp"].utcoffset() is None for bar in bars):
        raise ValueError("Backtest timestamps must be timezone-aware")
    cash, equity_peak = starting_equity, starting_equity
    equity_curve = [starting_equity]
    trades: list[dict] = []
    skipped = 0
    # One pass; evaluations[i] uses only bars[: i + 1] (ROADMAP 10).
    evaluations = evaluate(spec, bars)
    i = 0
    while i < len(bars) - 1:
        if not evaluations[i].signal:
            i += 1
            continue
        entry_bar = bars[i + 1]
        entry_time = entry_bar["timestamp"].astimezone(ET)
        if entry_time.date() != bars[i]["timestamp"].astimezone(ET).date():
            i += 1
            continue
        if not entry_time_allowed(entry_time):
            i += 1
            continue
        entry = entry_bar["open"] * (1 + slippage_bps / 10_000)
        atr = _atr(spec, bars, i, evaluations[i].values)
        risk = _distance(spec.exit.stop_loss, entry, entry * 0.01, atr)
        stop = entry - risk
        target_distance = _distance(spec.exit.take_profit, entry, risk, atr)
        # Same sizer as paper: risk budget, per-position cap and cash (incl. the
        # buy fee) are hard limits; the fee-aware choice picks the best size.
        quantity = size_order(
            equity=cash,
            cash=cash,
            entry_price=entry,
            stop_price=stop,
            risk_fraction=risk_fraction,
            max_position_fraction=max_position_fraction,
            fees=fees,
            fractional_allowed=fractional,
            target_price=entry + target_distance,
            step=step_for_precision(fractional_precision),
            min_order_value=min_order_value,
        ).quantity
        if quantity <= 0 or not fees.profitable_after_fees(
            target_distance, quantity, entry_price=entry
        ):
            skipped += 1
            i += 1
            continue
        entry_fee = fees.order_fee(quantity, price=entry, side="buy")
        cash -= entry * quantity + entry_fee
        take_profit = entry + target_distance
        stop_price = stop
        trailing_distance = (
            _distance(spec.exit.trailing_stop, entry, risk, atr)
            if spec.exit.trailing_stop
            else None
        )
        if trailing_distance is not None:
            stop_price = max(stop_price, initial_trailing_stop("long", entry, trailing_distance))
        sell = 1 - slippage_bps / 10_000
        exit_price = None
        exit_index = i + 1
        exit_reason = "data end"
        for j in range(i + 1, len(bars)):
            bar = bars[j]
            local = bar["timestamp"].astimezone(ET)
            if local.date() != entry_time.date():
                exit_price, exit_index, exit_reason = bars[j - 1]["close"], j - 1, "session end"
                break
            # The shared exit rule (same as paper): gaps fill at the open, the
            # stop wins a bar that touches both, the trailing stop moves after.
            trigger = exit_trigger("long", bar, stop=stop_price, target=take_profit)
            if trigger is not None:
                exit_price, exit_index = trigger.price * sell, j
                exit_reason = trigger.reason + (" (gap at open)" if trigger.gapped else "")
                break
            if flatten_due(local, flatten_at):
                exit_price, exit_index, exit_reason = bar["close"] * sell, j, "flatten"
                break
            if trailing_distance is not None:
                stop_price = ratchet_trailing_stop("long", stop_price, bar, trailing_distance)
        if exit_price is None:
            final = bars[-1]
            exit_price, exit_index = final["close"] * sell, len(bars) - 1
        exit_fee = fees.order_fee(quantity, price=exit_price, side="sell")
        pnl = (exit_price - entry) * quantity - entry_fee - exit_fee
        cash += exit_price * quantity - exit_fee
        trades.append(
            {
                "entry_time": entry_bar["timestamp"].isoformat(),
                "exit_time": bars[exit_index]["timestamp"].isoformat(),
                "entry_price": entry,
                "exit_price": exit_price,
                "quantity": quantity,
                "net_pnl": pnl,
                "fees": entry_fee + exit_fee,
                "exit_reason": exit_reason,
            }
        )
        equity_peak = max(equity_peak, cash)
        equity_curve.append(cash)
        i = max(i + 1, exit_index + 1)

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
    )
