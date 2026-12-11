from __future__ import annotations

import argparse
import json
import os

# subprocess only launches the local dashboard, with a fixed argv and no shell.
import subprocess  # nosec B404
import sys
import time
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any, Literal, NoReturn

from trading_bot.backtest.engine import run_backtest
from trading_bot.clock import FakeClock, SystemClock
from trading_bot.config.loaders import load_universe
from trading_bot.config.settings import ROOT, Settings
from trading_bot.data.csv_source import CSVDataSource
from trading_bot.execution.flatten import send_alert
from trading_bot.execution.tiger import TigerAccountError, TigerBroker, TigerConfigError
from trading_bot.fees import FeeSchedule, TigerFeeModel
from trading_bot.intake.pipeline import (
    REGISTRY,
    SPECS_DIR,
    eligible_strategies,
    import_strategy,
    validate_strategy,
)
from trading_bot.intake.registry import RegistryError
from trading_bot.intake.registry import read as read_registry
from trading_bot.market import ET
from trading_bot.paper_loop import TIMEFRAMES, ReplayFeed, build_paper_loop, run_session
from trading_bot.review.report import build_review, write_review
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
            command.add_argument("--stage", default="Stage 3", help="live stage from stages.yaml")
            command.add_argument("--state-dir", default="data/live")
            command.add_argument("--no-news-check", action="store_true")
    paper = sub.choices["paper"]
    paper.add_argument(
        "--replay",
        metavar="CSV",
        help="run the paper loop on recorded bars (a fake feed on a simulated clock)",
    )
    paper.add_argument("--symbol", help="symbol to replay from the CSV")
    paper.add_argument(
        "--state-dir",
        default=None,
        help="folder for paper/risk state and the decision log "
        "(default: data for a live-feed session, data/replay for --replay)",
    )
    paper.add_argument(
        "--no-news-check",
        action="store_true",
        help="run without the premarket LLM news check (by default it runs, and a "
        "missing LLM key means SKIP for every symbol)",
    )
    paper.add_argument("--stage", default="Stage 1", help="stage from stages.yaml")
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
    dashboard = sub.add_parser("dashboard", help="local read-only dashboard (127.0.0.1)")
    dashboard.add_argument("--state-dir", default="data", help="the paper session's state folder")
    dashboard.add_argument("--stage", default="Stage 1", help="stage name to show")
    dashboard.add_argument("--port", type=int, default=8501)
    fetch = sub.add_parser("fetch-bars", help="download regular-session bars from Tiger to CSV")
    fetch.add_argument("--symbol", required=True)
    fetch.add_argument("--start", required=True, help="first New York date, YYYY-MM-DD")
    fetch.add_argument("--end", required=True, help="last New York date, YYYY-MM-DD")
    fetch.add_argument("--timeframe", default="1min", choices=["1min", "5min", "15min"])
    fetch.add_argument("--out", help="CSV path (default: data/bars/<SYMBOL>-<timeframe>.csv)")
    check = sub.add_parser(
        "check-account", help="read-only: check the Tiger account matches the mode"
    )
    check.add_argument("--mode", choices=["paper", "live"], default="paper")
    review = sub.add_parser("review", help="end-of-day review of a paper session")
    review.add_argument("--date", help="New York date YYYY-MM-DD (default: today)")
    review.add_argument("--state-dir", default="data", help="the paper session's state folder")
    review.add_argument("--output", help="markdown file (default: reports/end-of-day-<date>.md)")
    review.add_argument("--json", action="store_true", help="print the review as JSON")
    promotion = sub.add_parser("promotion_report")
    promotion.add_argument("--trading-days", type=int, default=0)
    promotion.add_argument("--trades", type=int, default=0)
    promotion.add_argument("--net-pnl", default="0", help="net P&L after fees, in USD")
    promotion.add_argument(
        "--max-drawdown",
        default="0",
        help="worst drawdown as a FRACTION of peak equity (0.15 = 15%%)",
    )
    promotion.add_argument("--risk-violations", type=int, default=0)
    promotion.add_argument("--recent-daily-pnl", nargs="*", default=[])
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
        try:
            result = promotion_report(
                trading_days=args.trading_days,
                trades=args.trades,
                net_pnl=args.net_pnl,
                max_drawdown=args.max_drawdown,
                risk_violations=args.risk_violations,
                recent_daily_pnl=args.recent_daily_pnl,
                in_drawdown=args.in_drawdown,
                current_stage_index=args.stage_index,
            )
        except ValueError as error:
            print(f"Refused: {error}", file=sys.stderr)
            return 2
        print(json.dumps(result, indent=2, default=str))
        return 0 if result["result"] == "PASS" else 1
    if args.command == "dashboard":
        return _dashboard(args)
    if args.command == "fetch-bars":
        return _fetch_bars(args)
    if args.command == "check-account":
        return _check_account(args.mode)
    if args.command == "review":
        try:
            day = (
                date.fromisoformat(args.date)
                if args.date
                else SystemClock().now().astimezone(ET).date()
            )
        except ValueError:
            print("Refused: --date must be YYYY-MM-DD", file=sys.stderr)
            return 2
        review = build_review(args.state_dir, day)
        if args.json:
            print(json.dumps(review.to_dict(), indent=2))
            return 0
        path = write_review(args.output or f"reports/end-of-day-{day.isoformat()}.md", review)
        print(path)
        return 0
    settings = Settings.from_env()
    if args.command == "live":
        if not settings.live_trading or not args.confirm_live:
            raise RuntimeError("Live mode requires LIVE_TRADING=true and --confirm-live")
        # A live Tiger account in an active state (ROADMAP 19), and every lock
        # for real orders open (ROADMAP 20: live_verification.yaml), before
        # anything else. Otherwise this raises and nothing starts.
        live_tiger = TigerBroker.connect(settings, "live", confirm_live=args.confirm_live)
        live_tiger.require_live_guards()
    active = eligible_strategies(args.command)
    if not active:
        raise RuntimeError(
            f"{args.command.title()} mode requires approved strategies; none are eligible"
        )
    if args.command == "paper" and args.replay:
        return _paper_replay(args, active, settings)
    if args.command == "paper":
        return _paper_live(args, active, settings)
    if args.command == "live":
        return _feed_session(args, active, settings, "live", live_tiger)
    raise RuntimeError(
        f"{args.command.title()} execution requires a configured real-time data feed and scheduler; "
        "no orders were submitted."
    )


def _fetch_bars(args: argparse.Namespace) -> int:
    """Read-only: Tiger bars to CSV, for validate-strategy and backtest."""
    from trading_bot.data.fetch import fetch_to_csv
    from trading_bot.data.tiger_source import TigerDataError, TigerDataSource
    from trading_bot.execution.tiger import client_config

    settings = Settings.from_env()
    if settings.tiger_bar_time is None:
        print("Refused: set TIGER_BAR_TIME first (docs/DEPLOYMENT.md, step 4)", file=sys.stderr)
        return 2
    try:
        first, last = date.fromisoformat(args.start), date.fromisoformat(args.end)
        source = TigerDataSource.connect(
            client_config(settings, "paper"), bar_time=settings.tiger_bar_time
        )
        out = Path(args.out or f"data/bars/{args.symbol.upper()}-{args.timeframe}.csv")
        count, empty = fetch_to_csv(source, args.symbol, args.timeframe, first, last, out)
    except (ValueError, TigerConfigError, TigerDataError) as error:
        print(f"Refused: {error}", file=sys.stderr)
        return 2
    print(f"Wrote {count} bars to {out}.")
    if empty:
        print(f"No bars for {len(empty)} trading day(s): {', '.join(map(str, empty[:10]))}")
    return 0


def _check_account(mode: str) -> int:
    """Read-only: connect, check the account type and status, show a summary.
    Live is checked read-only too; it never needs LIVE_TRADING for this."""
    settings = Settings.from_env()
    try:
        broker = TigerBroker.connect(
            settings, "live" if mode == "live" else "paper", read_only=True
        )
        summary = broker.account_summary()
        positions = broker.positions()
    except (TigerAccountError, TigerConfigError, NotImplementedError) as error:
        print(f"Refused: {error}", file=sys.stderr)
        return 2
    print(
        json.dumps(
            {
                "mode": mode,
                "account": "****" + summary.account[-4:],
                "status": "ok",
                "net_liquidation": summary.net_liquidation,
                "cash": summary.cash,
                "buying_power": summary.buying_power,
                "currency": summary.currency,
                "positions": positions,
            },
            indent=2,
        )
    )
    return 0


DASHBOARD_APP = Path(__file__).parent / "dashboard" / "app.py"


def dashboard_command(port: int) -> list[str]:
    """The Streamlit command line: local address and no telemetry are always
    passed as flags, so they hold whatever the working folder is."""
    if not 1024 <= port <= 65535:
        raise ValueError("port must be between 1024 and 65535")
    return [
        sys.executable,
        "-m",
        "streamlit",
        "run",
        str(DASHBOARD_APP),
        "--server.address",
        "127.0.0.1",
        "--server.port",
        str(port),
        "--server.headless",
        "true",
        "--browser.gatherUsageStats",
        "false",
    ]


def _dashboard(args: argparse.Namespace) -> int:
    try:
        command = dashboard_command(args.port)
    except ValueError as error:
        print(f"Refused: {error}", file=sys.stderr)
        return 2
    settings = Settings.from_env()
    env = {
        **os.environ,
        "OKJ_STATE_DIR": str(Path(args.state_dir)),
        "OKJ_STAGE": args.stage,
        "OKJ_MODE": "LIVE" if settings.live_trading else "PAPER",
    }
    print(f"Dashboard on http://127.0.0.1:{args.port} (local only). Ctrl+C to stop.")
    return subprocess.run(command, env=env, check=False).returncode


def _paper_live(args: argparse.Namespace, active: list[str], settings: Settings) -> int:
    return _feed_session(args, active, settings, "paper")


def _feed_session(
    args: argparse.Namespace,
    active: list[str],
    settings: Settings,
    mode: Literal["paper", "live"],
    live_tiger: TigerBroker | None = None,
) -> int:
    """Today's session on live Tiger bars (ROADMAP 19/20).

    paper: orders are simulated by the PaperBroker; Tiger is read only.
    live:  `live_tiger` (connected, account-checked, every lock open) places
           real orders through TigerLiveBroker. The bot trades at most the live
           stage's starting equity, and the saved live positions must match
           Tiger's at start, or the kill switch goes on.
    Anything missing or mismatched refuses to start with RuntimeError
    ("... no orders were submitted"), as `paper` always has."""
    from functools import partial

    from trading_bot.ai.client import LLMClient
    from trading_bot.alerts.telegram import status_text, telegram_from_settings
    from trading_bot.data.tiger_feed import TigerBarFeed
    from trading_bot.data.tiger_news import TigerHeadlines
    from trading_bot.data.tiger_source import TigerDataSource
    from trading_bot.execution.paper import PaperBroker
    from trading_bot.execution.tiger import client_config
    from trading_bot.execution.tiger_live import TigerLiveBroker, position_mismatches
    from trading_bot.market import is_trading_day, session_close, session_open
    from trading_bot.premarket.job import check_watchlist

    def refuse(reason: str) -> NoReturn:
        raise RuntimeError(f"Refused: {reason}; no orders were submitted.")

    live = mode == "live"
    if live and live_tiger is None:
        refuse("live mode needs a connected, checked Tiger live account")
    fees = _fee_model()
    if fees.is_unconfigured:
        refuse(ZERO_FEES_MESSAGE)
    stage = find_stage(load_stages(), args.stage or ("Stage 3" if live else "Stage 1"))
    if stage.mode != mode:
        refuse(f"{stage.name} is not a {mode} stage")
    if settings.tiger_bar_time is None:
        refuse(
            "set TIGER_BAR_TIME=open or close after checking Tiger's bar time "
            "(docs/handoff/032-tiger-readonly.md, TODO 1)"
        )
    clock = SystemClock()
    today = clock.now().astimezone(ET).date()
    if not is_trading_day(today):
        print(f"{today} is not a trading day; nothing to do.")
        return 0
    opens = datetime.combine(today, session_open(today), ET)
    until = datetime.combine(today, session_close(today), ET) + timedelta(minutes=10)
    if clock.now() >= until:
        print("Today's session is over; nothing to do.")
        return 0
    try:
        if not live:
            TigerBroker.connect(settings, "paper")  # account check (read only)
        config = client_config(settings, mode)
        source = TigerDataSource.connect(config, bar_time=settings.tiger_bar_time)
        headlines = TigerHeadlines.connect(config, clock)
        starting_cash = float(stage.starting_equity)
        if live_tiger is not None:
            # Never trade more than the stage's amount, nor more than Tiger holds.
            starting_cash = min(starting_cash, live_tiger.account_summary().cash)
            tiger_positions = live_tiger.positions()
    except (TigerAccountError, TigerConfigError) as error:
        refuse(str(error))
    fees = fees.with_profit_multiple(stage.profit_to_fee_multiple)
    specs = [load_spec(SPECS_DIR / f"{name}.yaml", _universe()) for name in active]
    symbols = sorted(_universe())
    news = None
    if not args.no_news_check:
        key = settings.xai_api_key if settings.llm_provider == "xai" else settings.openai_api_key
        news = check_watchlist(
            symbols, headlines, LLMClient(settings.llm_provider, api_key=key), clock=clock
        )
    holder: dict[str, Any] = {}
    telegram = telegram_from_settings(
        settings.telegram_bot_token,
        settings.telegram_chat_id,
        mode,
        RiskEngine(),  # replaced below by the session's own risk engine
        lambda: holder["status"](),
    )
    alert = telegram[0].send if telegram else None
    feed = TigerBarFeed(source, symbols, specs[0].timeframe)
    state_dir = Path(args.state_dir or ("data/live" if live else "data"))
    factory: Any = (
        partial(TigerLiveBroker, tiger=live_tiger) if live_tiger is not None else PaperBroker
    )
    loop = build_paper_loop(
        specs=specs,
        symbols=symbols,
        feed=feed,
        clock=clock,
        fees=fees,
        state_dir=state_dir,
        starting_cash=starting_cash,
        settings=settings,
        news=news,
        alert=alert,
        broker_factory=factory,
        live_mode=live,
    )
    holder["status"] = lambda: status_text(
        mode, loop.risk, loop.broker.equity(), loop.broker.positions()
    )
    if telegram:
        telegram[1].risk = loop.risk  # /kill acts on this session's persisted state
    if isinstance(loop.broker, TigerLiveBroker):

        def uncertain(message: str) -> None:
            loop.risk.trip_kill_switch(f"live order outcome unclear: {message}")
            send_alert(alert, f"Kill switch on: {message}")

        loop.broker.on_uncertain = uncertain
        problems = position_mismatches(loop.broker.positions(), tiger_positions)
        if problems:
            uncertain("positions differ from Tiger: " + "; ".join(problems))
    for symbol in symbols:
        loop.warm_up(symbol, feed.history(symbol, opens, clock.now()))
    print(f"{mode.title()} session on Tiger bars until {until:%H:%M} ET. Ctrl+C to stop.")
    run_session(
        loop,
        clock,
        time.sleep,
        until=until,
        on_poll=telegram[1].poll if telegram else None,
    )
    review = build_review(state_dir, today)
    prefix = "end-of-day-live-" if live else "end-of-day-"
    path = write_review(f"reports/{prefix}{today.isoformat()}.md", review)
    if telegram:
        telegram[0].send(f"Session done: net P&L after fees ${review.net_pnl:.2f}, review {path}")
    print(path)
    return 0


def _paper_replay(args: argparse.Namespace, active: list[str], settings: Settings) -> int:
    """Paper mode on recorded bars: the real paper loop, a ReplayFeed and a
    FakeClock that jumps through the session. State stays in --state-dir."""
    fees = _fee_model()
    if fees.is_unconfigured:
        print(ZERO_FEES_MESSAGE, file=sys.stderr)
        return 2
    stage = find_stage(load_stages(), args.stage)
    if stage.mode != "paper":
        print(f"Refused: {stage.name} is not a paper stage", file=sys.stderr)
        return 2
    fees = fees.with_profit_multiple(stage.profit_to_fee_multiple)
    specs = [load_spec(SPECS_DIR / f"{name}.yaml", _universe()) for name in active]
    bars = CSVDataSource(args.replay).bars(args.symbol)
    if not bars:
        raise ValueError("CSV contains no matching bars")
    symbol = args.symbol or bars[0]["symbol"]
    feed = ReplayFeed({symbol: bars}, timeframe=specs[0].timeframe)
    clock = FakeClock(bars[0]["timestamp"])
    loop = build_paper_loop(
        specs=specs,
        symbols=[symbol],
        feed=feed,
        clock=clock,
        fees=fees,
        state_dir=Path(args.state_dir or "data/replay"),
        starting_cash=stage.starting_equity,
        settings=settings,
    )
    end = bars[-1]["timestamp"] + TIMEFRAMES[feed.timeframe]
    run_session(loop, clock, lambda seconds: clock.advance(seconds=seconds), until=end)
    broker = loop.broker
    print(
        json.dumps(
            {
                "mode": "paper replay",
                "stage": stage.name,
                "strategies": active,
                "symbol": symbol,
                "equity": broker.equity(),
                "realized_pnl": broker.realized_pnl,
                "total_fees": broker.total_fees,
                "closed_trades": broker.closed_trades,
                "kill_switch": loop.risk.kill_switch,
                "decision_log": str(Path(args.state_dir or "data/replay") / "decisions.jsonl"),
            },
            indent=2,
        )
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
