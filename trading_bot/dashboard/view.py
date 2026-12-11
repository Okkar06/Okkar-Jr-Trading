"""Dashboard view model (ROADMAP 18).

Everything the dashboard shows, computed from the paper session's own files
(the same ones the end-of-day review reads) plus config and an injected
clock. Pure and read-only, so it is tested without a browser; the Streamlit
page (app.py) only renders it.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any

from trading_bot.clock import Clock
from trading_bot.config.loaders import load_risk_limits
from trading_bot.execution.paper_state import PaperStateError, PaperStateStore
from trading_bot.market import ET, market_is_open
from trading_bot.review.report import build_review
from trading_bot.risk.state import RiskStateStore

STALE_AFTER_SECONDS = 300  # no decision for 5 minutes while the market is open
RECENT_DECISIONS = 15


@dataclass
class DashboardView:
    mode: str  # "PAPER" or "LIVE"
    stage: str
    status: str  # "Running", "Kill switch active", "No recent activity", "Market closed"
    kill_switch_reason: str | None
    now_et: str
    last_update_et: str | None
    stale: bool
    equity: Decimal | None
    net_pnl_today: Decimal
    fees_today: Decimal
    daily_loss_limit: Decimal | None
    loss_limit_used: float  # 0..1 of the daily loss limit used (0 when in profit)
    drawdown: float  # fraction below the peak
    max_drawdown: float
    positions: dict[str, float] = field(default_factory=dict)
    decisions: list[dict[str, str]] = field(default_factory=list)
    alerts: list[str] = field(default_factory=list)
    equity_curve: list[tuple[str, Decimal]] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)


def _last_records(path: Path, count: int) -> tuple[list[dict[str, Any]], int]:
    if not path.exists():
        return [], 0
    records, bad = [], 0
    for line in path.read_text(encoding="utf-8").splitlines()[-2000:]:
        try:
            row = json.loads(line)
            if isinstance(row, dict) and isinstance(row.get("time"), str):
                records.append(row)
            else:
                bad += 1
        except ValueError:
            bad += 1
    return records[-count:], bad


def _heartbeat(path: Path, errors: list[str]) -> datetime | None:
    """When the last bar the paper loop handled ended (data freshness)."""
    if not path.exists():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        stamp = data.get("last_bar") if isinstance(data, dict) else None
        if stamp is None:
            return None
        bar = datetime.fromisoformat(str(stamp))
        if bar.tzinfo is None:
            raise ValueError("naive time")
        return (bar + timedelta(minutes=1)).astimezone(ET)
    except (OSError, ValueError, TypeError):
        errors.append("The paper loop's heartbeat can't be read.")
        return None


def build_view(
    state_dir: str | Path, clock: Clock, *, mode: str = "PAPER", stage: str = "Stage 1"
) -> DashboardView:
    folder = Path(state_dir)
    now = clock.now().astimezone(ET)
    limits = load_risk_limits()
    errors: list[str] = []

    risk = None
    risk_path = folder / "risk_state.json"
    if risk_path.exists():
        try:
            risk = RiskStateStore(risk_path).load()
        except (OSError, ValueError) as error:
            errors.append(
                f"The risk state can't be read ({type(error).__name__}). Check {risk_path}."
            )
    else:
        errors.append(f"No risk state in {folder}. Start a paper session first.")

    equity: Decimal | None = None
    daily = Decimal(0)
    positions: dict[str, float] = {}
    paper = PaperStateStore(folder / "paper_state.json")
    if paper.exists():
        try:
            state = paper.load()
            positions = {
                symbol: position.quantity for symbol, position in sorted(state["positions"].items())
            }
            cost = sum(
                (
                    Decimal(str(p.average_price)) * Decimal(str(p.quantity))
                    for p in state["positions"].values()
                ),
                Decimal(0),
            )
            equity = state["cash"] + cost  # at entry prices; marks are not saved
            if risk is not None and risk.trading_date == now.date().isoformat():
                daily = state["daily_pnl"]
        except PaperStateError as error:
            errors.append(f"The paper account can't be read: {error}")
    else:
        errors.append(f"No paper account in {folder}.")

    review = build_review(folder, now.date())
    records, bad = _last_records(folder / "decisions.jsonl", RECENT_DECISIONS)
    if bad:
        errors.append(f"{bad} decision log line(s) couldn't be read.")
    last_dt = _heartbeat(folder / "heartbeat.json", errors)
    is_open = market_is_open(now)
    stale = bool(
        is_open and (last_dt is None or (now - last_dt).total_seconds() > STALE_AFTER_SECONDS)
    )

    kill = (risk.kill_switch_reason or "on") if risk is not None and risk.kill_switch else None
    if kill:
        status = "Kill switch active"
    elif not is_open:
        status = "Market closed"
    elif stale:
        status = "No recent activity"
    else:
        status = "Running"

    limit = equity * Decimal(str(limits.daily_loss_limit_pct)) if equity else None
    used = float(min(Decimal(1), max(Decimal(0), -daily / limit))) if limit else 0.0
    peak = Decimal(str(risk.peak_equity)) if risk is not None and risk.peak_equity else None
    drawdown = (
        float(max(Decimal(0), (peak - equity) / peak)) if peak and equity is not None else 0.0
    )

    curve: list[tuple[str, Decimal]] = []
    running = Decimal(0)
    for trade in review.trades:
        running += trade.net_pnl
        curve.append((trade.exit_time, running))

    return DashboardView(
        mode=mode,
        stage=stage,
        status=status,
        kill_switch_reason=kill,
        now_et=f"{now:%H:%M} ET",
        last_update_et=f"{last_dt:%H:%M} ET" if last_dt else None,
        stale=stale,
        equity=equity,
        net_pnl_today=daily,
        fees_today=review.fees,
        daily_loss_limit=limit,
        loss_limit_used=used,
        drawdown=drawdown,
        max_drawdown=limits.max_drawdown_pct,
        positions=positions,
        decisions=[
            {
                "time": f"{datetime.fromisoformat(row['time']).astimezone(ET):%H:%M}",
                "symbol": str(row.get("symbol", "")),
                "decision": str(row.get("decision", "")),
                "reason": str(row.get("reason", "")),
            }
            for row in reversed(records)
        ],
        alerts=[issue for issue in review.issues if issue.startswith(("Alert", "Kill switch"))],
        equity_curve=curve,
        errors=errors,
    )


def signed_money(amount: Decimal) -> str:
    """Money with an explicit sign, so gain and loss never rely on color."""
    value = amount.quantize(Decimal("0.01"))
    if value > 0:
        return f"+${value:,.2f}"
    if value < 0:
        return f"−${-value:,.2f}"
    return "$0.00"
