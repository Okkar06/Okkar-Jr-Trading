import sqlite3
from pathlib import Path


class StageLedger:
    def __init__(self, path: str | Path):
        self.db = sqlite3.connect(path)
        self.db.executescript(
            """CREATE TABLE IF NOT EXISTS transactions (
                   id INTEGER PRIMARY KEY, kind TEXT, amount REAL, created_at TEXT);
               CREATE TABLE IF NOT EXISTS stage_history (
                   id INTEGER PRIMARY KEY, stage TEXT, start_date TEXT, end_date TEXT,
                   trades INTEGER, net_pnl REAL, fees REAL, max_drawdown_pct REAL,
                   strategies TEXT, result TEXT);"""
        )

    def transaction(self, kind: str, amount: float, created_at: str) -> None:
        if kind not in {"deposit", "withdrawal"} or amount <= 0:
            raise ValueError("Transaction must be a positive deposit or withdrawal")
        with self.db:
            self.db.execute(
                "INSERT INTO transactions(kind, amount, created_at) VALUES (?, ?, ?)",
                (kind, amount, created_at),
            )

    def record_stage(
        self,
        stage: str,
        start_date: str,
        end_date: str,
        trades: int,
        net_pnl: float,
        fees: float,
        max_drawdown_pct: float,
        strategies: str,
        result: str,
    ) -> None:
        with self.db:
            self.db.execute(
                """INSERT INTO stage_history(stage,start_date,end_date,trades,net_pnl,fees,
                   max_drawdown_pct,strategies,result) VALUES(?,?,?,?,?,?,?,?,?)""",
                (
                    stage,
                    start_date,
                    end_date,
                    trades,
                    net_pnl,
                    fees,
                    max_drawdown_pct,
                    strategies,
                    result,
                ),
            )

    def external_cash_flow(self) -> float:
        total: float = self.db.execute(
            "SELECT COALESCE(SUM(CASE WHEN kind='deposit' THEN amount ELSE -amount END),0) FROM transactions"
        ).fetchone()[0]
        return total
