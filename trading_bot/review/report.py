from pathlib import Path


def write_review(
    path: str | Path,
    *,
    trades: list[dict],
    net_pnl: float,
    fees: float,
    strategy_results: dict[str, float],
    issues: list[str],
) -> Path:
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    lines = [
        "# End-of-day review",
        "",
        f"- Trades: {len(trades)}",
        f"- Net P&L after fees: ${net_pnl:.2f}",
        f"- Fees: ${fees:.2f}",
        "",
        "## Strategy results",
    ]
    lines.extend(f"- {name}: ${pnl:.2f} net" for name, pnl in strategy_results.items())
    lines.extend(["", "## What went wrong"])
    lines.extend(f"- {issue}" for issue in issues or ["None recorded."])
    target.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return target
