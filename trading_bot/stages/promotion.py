from __future__ import annotations

from math import isfinite
from typing import Any

from trading_bot.config.settings import ROOT, load_yaml


def promotion_report(
    *,
    trading_days: int,
    trades: int,
    net_pnl: float,
    max_drawdown_pct: float,
    risk_violations: int,
    recent_daily_pnl: list[float],
    in_drawdown: bool,
    current_stage_index: int = 0,
    live_pnl: float | None = None,
    paper_pnl: float | None = None,
) -> dict[str, Any]:
    numeric = [net_pnl, max_drawdown_pct, *recent_daily_pnl]
    numeric.extend(value for value in (live_pnl, paper_pnl) if value is not None)
    if not all(isfinite(value) for value in numeric):
        raise ValueError("Promotion report inputs must be finite")
    if trading_days < 0 or trades < 0 or risk_violations < 0 or max_drawdown_pct < 0:
        raise ValueError("Promotion report counts and drawdown must be non-negative")
    cfg = load_yaml(ROOT / "trading_bot/config/stages.yaml")
    rules = cfg["promotion"]
    reasons: list[str] = []
    criteria = {
        "minimum trading days": trading_days >= rules["min_trading_days"],
        "minimum trades": trades >= rules["min_trades"],
        "net profit after fees": net_pnl > 0,
        "maximum drawdown": max_drawdown_pct <= rules["max_drawdown_pct"] * 100,
        "no risk-engine violations": risk_violations == 0,
    }
    if live_pnl is not None and paper_pnl is not None:
        tolerance = rules["live_paper_tolerance_pct"]
        criteria["live performance within paper tolerance"] = live_pnl >= paper_pnl * (
            1 - tolerance
        )
    reasons.extend(f"FAIL: {name}" for name, passed in criteria.items() if not passed)
    stage_list = cfg["stages"] + [
        {"name": f"Later live {value:g}", "mode": "live", "starting_equity": value}
        for value in cfg.get("later_live_steps", [])
    ]
    if current_stage_index < 0 or current_stage_index >= len(stage_list):
        raise ValueError("Current stage index is outside the configured stage list")
    next_stage = (
        stage_list[current_stage_index + 1]["name"]
        if current_stage_index + 1 < len(stage_list)
        else None
    )
    pass_stage = all(criteria.values())
    recent_n = rules["recent_loss_days"]
    recent_loss = sum(recent_daily_pnl[-recent_n:]) < 0
    do_not_add = recent_loss or in_drawdown
    if recent_loss:
        reasons.append(f"DO NOT ADD FUNDS: net P&L over last {recent_n} trading days is negative")
    if in_drawdown:
        reasons.append("DO NOT ADD FUNDS: account is in drawdown from its peak")
    return {
        "result": "PASS" if pass_stage else "FAIL",
        "criteria": criteria,
        "reasons": reasons,
        "recommendation": (
            "DO NOT ADD FUNDS"
            if do_not_add
            else f"NEXT STEP ONLY: {next_stage}"
            if pass_stage and next_stage
            else "DO NOT ADD FUNDS: current stage criteria failed"
            if not pass_stage
            else "No next stage configured"
        ),
        "next_stage": next_stage,
    }
