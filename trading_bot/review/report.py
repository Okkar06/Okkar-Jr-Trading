"""End-of-day review (ROADMAP 17).

Built from the paper session's own records for one New York date:
  - the JSON-lines decision log (trading_bot/logging_setup.py): fills, exits,
    skips with reasons, alerts;
  - the saved paper account (paper_state.json) and risk state
    (risk_state.json): open positions, today's P&L, the kill switch.

Trades pair each entry FILL with the next EXIT of the same symbol; P&L is
exact (Decimal) and net of both fees. The log and the paper account are
cross-checked: if today's P&L disagrees, that is listed as an issue. Lines
that are not valid JSON records are counted as an issue, never guessed at.
The review only reads; it changes nothing.
"""

from __future__ import annotations

import json
from collections import Counter
from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any

from trading_bot.execution.paper_state import PaperStateError, PaperStateStore
from trading_bot.market import ET
from trading_bot.risk.state import RiskStateStore

CENT = Decimal("0.01")


@dataclass
class Trade:
    symbol: str
    strategy: str
    entry_time: str
    exit_time: str
    quantity: Decimal
    entry_price: Decimal
    exit_price: Decimal
    fees: Decimal
    exit_reason: str

    @property
    def net_pnl(self) -> Decimal:
        return (self.exit_price - self.entry_price) * self.quantity - self.fees


@dataclass
class Review:
    day: date
    trades: list[Trade] = field(default_factory=list)
    skips: Counter[str] = field(default_factory=Counter)
    issues: list[str] = field(default_factory=list)
    open_positions: dict[str, float] = field(default_factory=dict)
    kill_switch: str | None = None

    @property
    def net_pnl(self) -> Decimal:
        return sum((trade.net_pnl for trade in self.trades), Decimal(0))

    @property
    def fees(self) -> Decimal:
        return sum((trade.fees for trade in self.trades), Decimal(0))

    def strategy_results(self) -> dict[str, Decimal]:
        results: dict[str, Decimal] = {}
        for trade in self.trades:
            results[trade.strategy] = results.get(trade.strategy, Decimal(0)) + trade.net_pnl
        return dict(sorted(results.items()))

    def to_dict(self) -> dict[str, Any]:
        return {
            "date": self.day.isoformat(),
            "trades": len(self.trades),
            "net_pnl_after_fees": str(self.net_pnl.quantize(CENT)),
            "fees": str(self.fees.quantize(CENT)),
            "strategy_results": {
                k: str(v.quantize(CENT)) for k, v in self.strategy_results().items()
            },
            "skips": dict(self.skips.most_common()),
            "issues": list(self.issues),
            "open_positions": self.open_positions,
            "kill_switch": self.kill_switch,
            "trades_detail": [
                {
                    "symbol": t.symbol,
                    "strategy": t.strategy,
                    "entry_time": t.entry_time,
                    "exit_time": t.exit_time,
                    "quantity": str(t.quantity),
                    "entry_price": str(t.entry_price),
                    "exit_price": str(t.exit_price),
                    "fees": str(t.fees),
                    "net_pnl": str(t.net_pnl.quantize(CENT)),
                    "exit_reason": t.exit_reason,
                }
                for t in self.trades
            ],
        }


def _number(value: Any) -> Decimal:
    if isinstance(value, bool) or not isinstance(value, (int, float, str)):
        raise TypeError("not a number")
    amount = Decimal(str(value))
    if not amount.is_finite():
        raise ValueError("not finite")
    return amount


def _et(stamp: str) -> datetime:
    when = datetime.fromisoformat(stamp)
    if when.tzinfo is None:
        raise ValueError("naive time")
    return when.astimezone(ET)


def _records(path: Path, day: date, review: Review) -> list[dict[str, Any]]:
    if not path.exists():
        review.issues.append(f"No decision log at {path}.")
        return []
    rows, bad = [], 0
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        try:
            row = json.loads(line)
            if not isinstance(row, dict) or not isinstance(row.get("inputs"), dict):
                raise TypeError("not a record")
            if _et(str(row["time"])).date() == day:
                rows.append(row)
        except (ValueError, KeyError, TypeError):
            bad += 1
    if bad:
        review.issues.append(f"{bad} decision log line(s) could not be read and were skipped.")
    return rows


def build_review(state_dir: str | Path, day: date) -> Review:
    """The review for New York date `day` from a paper session's state folder."""
    folder = Path(state_dir)
    review = Review(day=day)
    open_entries: dict[str, dict[str, Any]] = {}
    for row in _records(folder / "decisions.jsonl", day, review):
        kind, symbol, inputs = row.get("decision"), str(row.get("symbol")), row["inputs"]
        if kind == "SKIP":
            review.skips[str(row.get("reason"))] += 1
        elif kind == "ALERT":
            review.issues.append(f"Alert at {_et(row['time']):%H:%M} ET: {row.get('reason')}")
        elif kind == "FILL":
            open_entries[symbol] = {**inputs, "time": row["time"]}
        elif kind == "EXIT":
            entry = open_entries.pop(symbol, None)
            if entry is None:
                review.issues.append(f"An exit for {symbol} has no matching entry in the log.")
                continue
            try:
                review.trades.append(
                    Trade(
                        symbol=symbol,
                        strategy=str(entry.get("strategy") or "unknown"),
                        entry_time=f"{_et(entry.get('bar_time') or entry['time']):%H:%M}",
                        exit_time=f"{_et(inputs.get('bar_time') or row['time']):%H:%M}",
                        quantity=_number(entry["quantity"]),
                        entry_price=_number(entry["fill_price"]),
                        exit_price=_number(inputs["fill_price"]),
                        fees=_number(entry["fee"]) + _number(inputs["fee"]),
                        exit_reason=str(row.get("reason")),
                    )
                )
            except (KeyError, ValueError, TypeError, InvalidOperation):
                review.issues.append(f"A {symbol} trade in the log has unreadable fill details.")
    for symbol in sorted(open_entries):
        review.issues.append(f"{symbol} was entered and never exited in the log.")
    _check_state(folder, day, review)
    return review


def _check_state(folder: Path, day: date, review: Review) -> None:
    paper = PaperStateStore(folder / "paper_state.json")
    risk_path = folder / "risk_state.json"
    if risk_path.exists():
        risk = RiskStateStore(risk_path).load()
        if risk.kill_switch:
            review.kill_switch = risk.kill_switch_reason or "on"
            review.issues.append(f"Kill switch is ON: {review.kill_switch}")
        same_day = risk.trading_date == day.isoformat()
    else:
        review.issues.append("No risk state file.")
        same_day = False
    if not paper.exists():
        review.issues.append("No paper account file.")
        return
    try:
        state = paper.load()
    except PaperStateError as error:
        review.issues.append(f"The paper account file cannot be read: {error}")
        return
    review.open_positions = {
        symbol: position.quantity for symbol, position in sorted(state["positions"].items())
    }
    if review.open_positions:
        review.issues.append(
            f"Positions still open after the session: {', '.join(review.open_positions)}."
        )
    if same_day and abs(state["daily_pnl"] - review.net_pnl) > CENT:
        review.issues.append(
            f"The paper account's P&L today (${state['daily_pnl']:.2f}) does not match the "
            f"decision log (${review.net_pnl:.2f})."
        )


def _signed(amount: Decimal) -> str:
    """Money with an explicit sign (never color alone)."""
    value = amount.quantize(CENT)
    return f"+${value:,.2f}" if value > 0 else f"-${-value:,.2f}" if value < 0 else "$0.00"


def render(review: Review) -> str:
    lines = [
        f"# End-of-day review: {review.day:%A %d %B %Y} (New York)",
        "",
        f"- Trades: {len(review.trades)}",
        f"- Net P&L after fees: {_signed(review.net_pnl)}",
        f"- Fees paid: ${review.fees.quantize(CENT):,.2f}",
        f"- Kill switch: {'ON (' + review.kill_switch + ')' if review.kill_switch else 'off'}",
        "",
        "## Trades",
    ]
    if review.trades:
        lines += [
            "| Time (ET) | Symbol | Strategy | Qty | Entry | Exit | Fees | Net P&L | Exit reason |",
            "|---|---|---|---:|---:|---:|---:|---:|---|",
        ]
        lines += [
            f"| {t.entry_time}-{t.exit_time} | {t.symbol} | {t.strategy} | {t.quantity:g} | "
            f"${t.entry_price:,.4f} | ${t.exit_price:,.4f} | ${t.fees:,.2f} | "
            f"{_signed(t.net_pnl)} | {t.exit_reason} |"
            for t in review.trades
        ]
    else:
        lines.append("No trades.")
    lines += ["", "## Strategy results (net of fees)"]
    results = review.strategy_results()
    lines += [f"- {name}: {_signed(pnl)}" for name, pnl in results.items()] or ["No trades."]
    lines += ["", "## Skipped entries"]
    lines += [f"- {reason}: {count}" for reason, count in review.skips.most_common()] or ["None."]
    lines += ["", "## What went wrong"]
    lines += [f"- {issue}" for issue in review.issues] or ["Nothing recorded."]
    return "\n".join(lines) + "\n"


def write_review(path: str | Path, review: Review) -> Path:
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(render(review), encoding="utf-8")
    return target
