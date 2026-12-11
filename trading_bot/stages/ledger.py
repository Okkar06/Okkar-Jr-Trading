"""Deposit/withdrawal ledger and stage history (ROADMAP 16).

The human records deposits and withdrawals here so trading P&L is never
confused with external cash. The bot never moves money: this is a record.

Money is stored as exact decimal text (never REAL), drawdown as a fraction
(0..1), dates as ISO dates. Each call opens and closes its own connection, so
the file is never left locked. A database created by the old float schema is
refused rather than read with rounding.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import date
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any

_SCHEMA = """
CREATE TABLE IF NOT EXISTS transactions (
    id INTEGER PRIMARY KEY, kind TEXT NOT NULL, amount TEXT NOT NULL, created_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS stage_history (
    id INTEGER PRIMARY KEY, stage TEXT NOT NULL, start_date TEXT NOT NULL,
    end_date TEXT NOT NULL, trades INTEGER NOT NULL, net_pnl TEXT NOT NULL,
    fees TEXT NOT NULL, max_drawdown TEXT NOT NULL, strategies TEXT NOT NULL,
    result TEXT NOT NULL);
"""
# Fixed queries (no table names built from strings).
_TEXT_COLUMNS = {
    "PRAGMA table_info(transactions)": {"amount"},
    "PRAGMA table_info(stage_history)": {"net_pnl", "fees", "max_drawdown"},
}


def _amount(value: Decimal | float | str, name: str, *, positive: bool = False) -> Decimal:
    if isinstance(value, bool):
        raise TypeError(f"{name} must be an amount")
    try:
        amount = Decimal(str(value)) if isinstance(value, float) else Decimal(value)
    except (InvalidOperation, TypeError, ValueError) as error:
        raise ValueError(f"{name} is not a valid amount") from error
    if not amount.is_finite() or (positive and amount <= 0):
        raise ValueError(f"{name} must be {'positive and ' if positive else ''}finite")
    return amount


def _iso_date(value: str, name: str) -> str:
    try:
        return date.fromisoformat(value).isoformat()
    except (TypeError, ValueError) as error:
        raise ValueError(f"{name} must be an ISO date (YYYY-MM-DD)") from error


class StageLedger:
    def __init__(self, path: str | Path):
        self.path = Path(path)
        with self._connect() as db:
            db.executescript(_SCHEMA)
            for query, columns in _TEXT_COLUMNS.items():
                types = {row[1]: str(row[2]).upper() for row in db.execute(query)}
                if any(types.get(column) != "TEXT" for column in columns):
                    raise ValueError(
                        f"{self.path} uses the old float ledger schema; move it aside and "
                        "re-enter the records (amounts must be stored exactly)"
                    )

    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        db = sqlite3.connect(self.path)
        try:
            with db:
                yield db
        finally:
            db.close()

    def transaction(self, kind: str, amount: Decimal | float | str, created_at: str) -> None:
        if kind not in {"deposit", "withdrawal"}:
            raise ValueError("Transaction must be a positive deposit or withdrawal")
        value = _amount(amount, "amount", positive=True)
        day = _iso_date(created_at, "created_at")
        with self._connect() as db:
            db.execute(
                "INSERT INTO transactions(kind, amount, created_at) VALUES (?, ?, ?)",
                (kind, str(value), day),
            )

    def record_stage(
        self,
        stage: str,
        start_date: str,
        end_date: str,
        trades: int,
        net_pnl: Decimal | float | str,
        fees: Decimal | float | str,
        max_drawdown: Decimal | float | str,
        strategies: str,
        result: str,
    ) -> None:
        """Record a finished stage (a human action after reviewing the report)."""
        start, end = _iso_date(start_date, "start_date"), _iso_date(end_date, "end_date")
        if end < start:
            raise ValueError("end_date is before start_date")
        if not stage.strip():
            raise ValueError("stage name is required")
        if isinstance(trades, bool) or not isinstance(trades, int) or trades < 0:
            raise ValueError("trades must be a non-negative whole number")
        pnl, fee = _amount(net_pnl, "net_pnl"), _amount(fees, "fees")
        if fee < 0:
            raise ValueError("fees cannot be negative")
        drawdown = _amount(max_drawdown, "max_drawdown")
        if not Decimal(0) <= drawdown <= Decimal(1):
            raise ValueError("max_drawdown must be a fraction between 0 and 1 (0.15 = 15%)")
        if result not in {"PASS", "FAIL"}:
            raise ValueError("result must be PASS or FAIL")
        with self._connect() as db:
            db.execute(
                """INSERT INTO stage_history(stage, start_date, end_date, trades, net_pnl,
                   fees, max_drawdown, strategies, result) VALUES (?,?,?,?,?,?,?,?,?)""",
                (stage, start, end, trades, str(pnl), str(fee), str(drawdown), strategies, result),
            )

    def external_cash_flow(self) -> Decimal:
        """Deposits minus withdrawals, exactly."""
        with self._connect() as db:
            rows = db.execute("SELECT kind, amount FROM transactions").fetchall()
        total = Decimal(0)
        for kind, amount in rows:
            value = Decimal(amount)
            total += value if kind == "deposit" else -value
        return total

    def stage_history(self) -> list[dict[str, Any]]:
        with self._connect() as db:
            db.row_factory = sqlite3.Row
            rows = db.execute("SELECT * FROM stage_history ORDER BY id").fetchall()
        history = []
        for row in rows:
            item = dict(row)
            for key in ("net_pnl", "fees", "max_drawdown"):
                item[key] = Decimal(item[key])
            history.append(item)
        return history
