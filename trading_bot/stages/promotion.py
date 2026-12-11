"""Stage promotion report (ROADMAP 16). REPORT ONLY.

The report says whether the current stage's criteria are met and whether
adding funds is advisable. It never moves money, changes a stage, enables
live trading or promotes a strategy: those are manual human actions. Nothing
here writes a file.

Units: money is Decimal (net of fees); drawdown is a FRACTION of peak equity
(0.15 = 15%), the same unit as stages.yaml and risk_limits.yaml.
Criteria (all must pass), from stages.yaml `promotion`:
  - minimum trading days        trading_days >= min_trading_days
  - minimum trades              trades >= min_trades
  - net profit after fees       net_pnl > 0
  - maximum drawdown            max_drawdown <= max_drawdown_pct
  - no risk-engine violations   risk_violations == 0
  - live within paper tolerance (when both are given)
        live_pnl >= paper_pnl - |paper_pnl| * live_paper_tolerance_pct
"DO NOT ADD FUNDS" when the last `recent_loss_days` daily P&Ls sum below zero,
when the account is in drawdown, or when the criteria fail.
"""

from __future__ import annotations

from collections.abc import Sequence
from decimal import Decimal, InvalidOperation
from typing import Any

from trading_bot.stages.config import StagesConfig, load_stages

Money = Decimal | int | float | str


def _money(value: Money, name: str) -> Decimal:
    if isinstance(value, bool):
        raise TypeError(f"{name} must be an amount, not a boolean")
    try:
        amount = Decimal(str(value)) if isinstance(value, float) else Decimal(value)
    except (InvalidOperation, TypeError, ValueError) as error:
        raise ValueError(f"{name} is not a valid amount") from error
    if not amount.is_finite():
        raise ValueError(f"{name} must be finite")
    return amount


def _count(value: int, name: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise ValueError(f"{name} must be a non-negative whole number")
    return value


def _fraction(value: Money, name: str) -> Decimal:
    fraction = _money(value, name)
    if not Decimal(0) <= fraction <= Decimal(1):
        raise ValueError(f"{name} must be a fraction between 0 and 1 (0.15 = 15%)")
    return fraction


def promotion_report(
    *,
    trading_days: int,
    trades: int,
    net_pnl: Money,
    max_drawdown: Money,
    risk_violations: int,
    recent_daily_pnl: Sequence[Money],
    in_drawdown: bool,
    current_stage_index: int = 0,
    live_pnl: Money | None = None,
    paper_pnl: Money | None = None,
    config: StagesConfig | None = None,
) -> dict[str, Any]:
    """Report on the current stage. Invalid inputs raise ValueError (no report
    is better than a wrong one)."""
    cfg = config or load_stages()
    rules = cfg.promotion
    days = _count(trading_days, "trading_days")
    trade_count = _count(trades, "trades")
    violations = _count(risk_violations, "risk_violations")
    pnl = _money(net_pnl, "net_pnl")
    drawdown = _fraction(max_drawdown, "max_drawdown")
    daily = [_money(value, "recent_daily_pnl") for value in recent_daily_pnl]
    if not isinstance(in_drawdown, bool):
        raise TypeError("in_drawdown must be true or false")
    if (live_pnl is None) != (paper_pnl is None):
        raise ValueError("live_pnl and paper_pnl must be given together")

    criteria = {
        "minimum trading days": days >= rules.min_trading_days,
        "minimum trades": trade_count >= rules.min_trades,
        "net profit after fees": pnl > 0,
        "maximum drawdown": drawdown <= Decimal(str(rules.max_drawdown_pct)),
        "no risk-engine violations": violations == 0,
    }
    if live_pnl is not None and paper_pnl is not None:
        live, paper = _money(live_pnl, "live_pnl"), _money(paper_pnl, "paper_pnl")
        tolerance = Decimal(str(rules.live_paper_tolerance_pct))
        criteria["live performance within paper tolerance"] = live >= paper - abs(paper) * tolerance

    stage_names = [stage.name for stage in cfg.stages] + [
        f"Later live {value:g}" for value in cfg.later_live_steps
    ]
    if isinstance(current_stage_index, bool) or not 0 <= current_stage_index < len(stage_names):
        raise ValueError("Current stage index is outside the configured stage list")
    next_stage = (
        stage_names[current_stage_index + 1] if current_stage_index + 1 < len(stage_names) else None
    )

    reasons = [f"FAIL: {name}" for name, passed in criteria.items() if not passed]
    pass_stage = all(criteria.values())
    window = rules.recent_loss_days
    recent_loss = sum(daily[-window:], Decimal(0)) < 0
    if recent_loss:
        reasons.append(f"DO NOT ADD FUNDS: net P&L over last {window} trading days is negative")
    if in_drawdown:
        reasons.append("DO NOT ADD FUNDS: account is in drawdown from its peak")
    if recent_loss or in_drawdown:
        recommendation = "DO NOT ADD FUNDS"
    elif not pass_stage:
        recommendation = "DO NOT ADD FUNDS: current stage criteria failed"
    elif next_stage:
        recommendation = f"NEXT STEP ONLY: {next_stage}"
    else:
        recommendation = "No next stage configured"
    return {
        "result": "PASS" if pass_stage else "FAIL",
        "criteria": criteria,
        "reasons": reasons,
        "recommendation": recommendation,
        "current_stage": stage_names[current_stage_index],
        "next_stage": next_stage,
        "action": "report only: the bot never moves money or changes stages",
    }
