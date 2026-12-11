from __future__ import annotations

import argparse
import json
import sys

from trading_bot.backtest.engine import run_backtest
from trading_bot.config.loaders import load_universe
from trading_bot.config.settings import ROOT, Settings
from trading_bot.data.csv_source import CSVDataSource
from trading_bot.execution.tiger import TigerBroker
from trading_bot.fees import FeeSchedule, TigerFeeModel
from trading_bot.intake.pipeline import (
    REGISTRY,
    eligible_strategies,
    import_strategy,
    validate_strategy,
)
from trading_bot.intake.registry import RegistryError
from trading_bot.intake.registry import read as read_registry
from trading_bot.review.report import write_review
from trading_bot.risk.engine import RiskEngine
from trading_bot.risk.state import RiskStateStore
from trading_bot.stages.config import find_stage, load_stages
from trading_bot.stages.promotion import promotion_report
from trading_bot.strategies.spec_engine import load_spec

ZERO_FEES_MESSAGE = (
    "Refused: fees are not configured (every value in trading_bot/config/fees.yaml "
    "is zero), so results would ignore fees. Fill in the fee schedule first. "
    "For a quick look only, `backtest --allow-zero-fees` runs anyway and marks "
    "the output; validate-strategy has no override."
)
ZERO_FEES_WARNING = "Fees are zero placeholders: results ignore fees and are not realistic."


def _universe() -> set[str]:
    return set(load_universe().symbols)


def _fee_model() -> FeeSchedule:
    return TigerFeeModel.from_yaml(ROOT / "trading_bot/config/fees.yaml")


def _reset_kill_switch(confirmed: bool) -> int:
    """The only place the kill switch is turned off: an explicit human command."""
    store = RiskStateStore(Settings.from_env().risk_state_path)
    risk = RiskEngine(state_store=store)
    if not risk.kill_switch:
        print("Kill switch is already off; nothing changed.")
        return 0
    print(f"Kill switch is ON: {risk.state.kill_switch_reason}")
    if not confirmed:
        print("Refused: re-run with --confirm to turn it off.", file=sys.stderr)
        return 2
    risk.reset_kill_switch()
    print("Kill switch turned OFF by human command.")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="trading-bot")
    sub = parser.add_subparsers(dest="command", required=True)
    for name in ("paper", "live"):
        command = sub.add_parser(name)
        if name == "live":
            command.add_argument("--confirm-live", action="store_true")
    backtest = sub.add_parser("backtest")
    backtest.add_argument("--spec", required=True)
    backtest.add_argument("--csv", required=True)
    backtest.add_argument("--symbol")
    backtest.add_argument(
        "--starting-equity",
        type=float,
        default=None,
        help="override the stage's starting equity (the stage's fee rule still applies)",
    )
    backtest.add_argument("--stage", default="Stage 1", help="stage from stages.yaml")
    backtest.add_argument(
        "--allow-zero-fees",
        action="store_true",
        help="run even though fees.yaml is all zeros (output is marked unrealistic)",
    )
    importer = sub.add_parser("import-strategy")
    importer.add_argument("spec")
    validator = sub.add_parser("validate-strategy")
    validator.add_argument("name")
    validator.add_argument("--csv", required=True)
    validator.add_argument("--symbol")
    validator.add_argument("--stage", default="Stage 1", help="stage from stages.yaml")
    sub.add_parser("list-strategies")
    reset = sub.add_parser(
        "reset-kill-switch",
        help="HUMAN ACTION: turn the persisted kill switch off (requires --confirm)",
    )
    reset.add_argument("--confirm", action="store_true")
    review = sub.add_parser("review")
    review.add_argument("--output", default="reports/end-of-day.md")
    promotion = sub.add_parser("promotion_report")
    promotion.add_argument("--trading-days", type=int, default=0)
    promotion.add_argument("--trades", type=int, default=0)
    promotion.add_argument("--net-pnl", type=float, default=0)
    promotion.add_argument("--max-drawdown-pct", type=float, default=0)
    promotion.add_argument("--risk-violations", type=int, default=0)
    promotion.add_argument("--recent-daily-pnl", type=float, nargs="*", default=[])
    promotion.add_argument("--in-drawdown", action="store_true")
    promotion.add_argument("--stage-index", type=int, default=0)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if args.command == "import-strategy":
        print(json.dumps(import_strategy(args.spec, Settings.from_env().allow_shorts), indent=2))
        return 0
    if args.command == "reset-kill-switch":
        return _reset_kill_switch(args.confirm)
    if args.command == "list-strategies":
        try:
            registry = read_registry(REGISTRY)
        except RegistryError as error:
            print(f"Refused: {error}", file=sys.stderr)
            return 2
        for name, item in registry["strategies"].items():
            print(f"{name}: {item['version']} {item['status']}")
        return 0
    if args.command in {"backtest", "validate-strategy"}:
        fees = _fee_model()
        allow_zero = args.command == "backtest" and args.allow_zero_fees
        if fees.is_unconfigured and not allow_zero:
            print(ZERO_FEES_MESSAGE, file=sys.stderr)
            return 2
        try:
            stage = find_stage(load_stages(), args.stage)
        except ValueError as error:
            print(f"Refused: {error}", file=sys.stderr)
            return 2
        # The stage decides the fee rule (paper 1x, live 2x) and starting equity.
        fees = fees.with_profit_multiple(stage.profit_to_fee_multiple)
        stage_info = {
            "stage": stage.name,
            "stage_mode": stage.mode,
            "profit_to_fee_multiple": stage.profit_to_fee_multiple,
        }
        bars = CSVDataSource(args.csv).bars(getattr(args, "symbol", None))
        if not bars:
            raise ValueError("CSV contains no matching bars")
        if args.command == "validate-strategy":
            result = validate_strategy(
                args.name, bars, fees=fees, starting_equity=stage.starting_equity
            )
            print(json.dumps({**stage_info, **result}, indent=2, allow_nan=False))
            return 0 if result["status"] == "BACKTEST_PASS" else 1
        settings = Settings.from_env()
        spec = load_spec(args.spec, _universe(), settings.allow_shorts)
        equity = args.starting_equity if args.starting_equity is not None else stage.starting_equity
        report = run_backtest(
            spec,
            bars,
            starting_equity=equity,
            fees=fees,
            fractional=settings.fractional_shares,
            fractional_precision=settings.fractional_precision,
            min_order_value=settings.fractional_min_order_value,
        )
        output = {
            **stage_info,
            "fees_configured": not fees.is_unconfigured,
            "fees_verified": fees.verified,
            **report.to_dict(),
        }
        if fees.is_unconfigured:
            output = {"warning": ZERO_FEES_WARNING, **output}
        print(json.dumps(output, indent=2, allow_nan=False))
        return 0
    if args.command == "promotion_report":
        result = promotion_report(
            trading_days=args.trading_days,
            trades=args.trades,
            net_pnl=args.net_pnl,
            max_drawdown_pct=args.max_drawdown_pct,
            risk_violations=args.risk_violations,
            recent_daily_pnl=args.recent_daily_pnl,
            in_drawdown=args.in_drawdown,
            current_stage_index=args.stage_index,
        )
        print(json.dumps(result, indent=2))
        return 0 if result["result"] == "PASS" else 1
    if args.command == "review":
        path = write_review(
            args.output,
            trades=[],
            net_pnl=0,
            fees=0,
            strategy_results={},
            issues=["No trade data source configured."],
        )
        print(path)
        return 0
    settings = Settings.from_env()
    if args.command == "live":
        if not settings.live_trading or not args.confirm_live:
            raise RuntimeError("Live mode requires LIVE_TRADING=true and --confirm-live")
        TigerBroker(settings.live_trading, args.confirm_live).require_live_guards()
    active = eligible_strategies(args.command)
    if not active:
        raise RuntimeError(
            f"{args.command.title()} mode requires approved strategies; none are eligible"
        )
    raise RuntimeError(
        f"{args.command.title()} execution requires a configured real-time data feed and scheduler; "
        "no orders were submitted."
    )


if __name__ == "__main__":
    sys.exit(main())
