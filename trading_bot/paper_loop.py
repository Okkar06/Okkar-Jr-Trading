"""Intraday paper-trading loop (ROADMAP 13).

The loop polls a bar feed on an injected clock and, for every completed bar
of every symbol, in time order, does what the backtester does
(trading_bot/backtest/engine.py), through the same TradeExecutor:

  1. A new New York date: the premarket check (trading day, overnight
     positions, the day's counters).
  2. A signal on the previous bar enters at this bar's open through
     TradeExecutor.enter (risk engine, signed ApprovedOrder, paper fill), with
     the levels from trading_bot/strategies/levels.py, the session regime and
     the spec's allowed_regimes. Data age and halt status come from the feed.
  3. An open position is managed with this bar (stop, target, gaps, trailing
     stop), then the flatten time closes it.
  4. Each strategy's SignalEvaluator takes the bar; the first strategy that
     signals (registry order) is queued for the next bar. The premarket news
     check can only block a signal (advisory SKIP), never create one.

Every decision goes to the decision log (JSON lines, with a decision_id).

Fail closed:
  - positions found at the start of a new date (held overnight) turn the kill
    switch on; exits still run;
  - a malformed bar, an unknown halt status, stale data or a gap before the
    entry bar means no entry; a bar that cannot be managed raises an alert
    and keeps the position (the stop is still checked on the next bar);
  - a spec whose timeframe differs from the feed's is refused at start.
"""

from __future__ import annotations

import json
import logging
import os
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from pathlib import Path
from typing import Any, Protocol

from trading_bot.clock import Clock
from trading_bot.config.loaders import load_risk_limits
from trading_bot.config.settings import Settings
from trading_bot.execution.engine import TradeExecutor
from trading_bot.execution.flatten import send_alert
from trading_bot.execution.paper import PaperBroker
from trading_bot.execution.paper_state import PaperStateStore, open_paper_broker
from trading_bot.fees import FeeSchedule
from trading_bot.logging_setup import DecisionLogger, JsonlDecisionLog
from trading_bot.market import ET, flatten_due, is_trading_day
from trading_bot.risk.approval import new_decision_id
from trading_bot.risk.engine import RiskEngine
from trading_bot.risk.state import RiskStateStore
from trading_bot.strategies.levels import plan_entry
from trading_bot.strategies.spec_engine import SignalEvaluator, StrategySpec

_SETTINGS = Settings()
_log = logging.getLogger("trading_bot.paper_loop")
_LIMITS = load_risk_limits()

TIMEFRAMES = {
    "1min": timedelta(minutes=1),
    "5min": timedelta(minutes=5),
    "15min": timedelta(minutes=15),
}


class BarFeed(Protocol):
    """A source of completed bars. A bar is stamped with its open time and is
    complete once `timestamp + bar length` has passed."""

    timeframe: str

    def new_bars(self, now: datetime) -> list[tuple[str, dict[str, Any]]]:
        """Bars completed by `now` and not returned before, in time order."""
        ...

    def halted(self, symbol: str) -> bool | None:
        """True if trading in the symbol is halted; None if unknown."""
        ...


class ReplayFeed:
    """A fake feed that replays recorded bars as they complete on the clock."""

    def __init__(
        self,
        bars: Mapping[str, Sequence[Mapping[str, Any]]],
        timeframe: str = "1min",
        halted: Mapping[str, bool | None] | None = None,
    ) -> None:
        if timeframe not in TIMEFRAMES:
            raise ValueError(f"unsupported timeframe {timeframe!r}")
        self.timeframe = timeframe
        self._length = TIMEFRAMES[timeframe]
        queue = [
            (bar["timestamp"], symbol, dict(bar)) for symbol, rows in bars.items() for bar in rows
        ]
        queue.sort(key=lambda item: (item[0], item[1]))
        self._queue = queue
        self._next = 0
        self._halted = dict(halted or {})

    def new_bars(self, now: datetime) -> list[tuple[str, dict[str, Any]]]:
        ready = []
        while self._next < len(self._queue):
            stamp, symbol, bar = self._queue[self._next]
            if stamp + self._length > now:
                break
            ready.append((symbol, bar))
            self._next += 1
        return ready

    def halted(self, symbol: str) -> bool | None:
        return self._halted.get(symbol, False)

    @property
    def finished(self) -> bool:
        return self._next >= len(self._queue)


@dataclass
class _Pending:
    spec: StrategySpec
    signal_index: int
    values: dict[str, float | None]
    data_age_seconds: float
    decision_id: str


class PaperLoop:
    def __init__(
        self,
        *,
        specs: Sequence[StrategySpec],
        symbols: Iterable[str],
        feed: BarFeed,
        clock: Clock,
        executor: TradeExecutor,
        decision_log: DecisionLogger,
        news: Mapping[str, Any] | None = None,
        alert: Callable[[str], None] | None = None,
        data_stale_seconds: float = _LIMITS.data_stale_seconds,
        flatten_at: time = _SETTINGS.flatten_time,
        heartbeat_path: Path | None = None,
        live_mode: bool = False,
    ) -> None:
        if not specs:
            raise ValueError("the paper loop needs at least one approved strategy")
        for spec in specs:
            if spec.timeframe != feed.timeframe:
                raise ValueError(
                    f"strategy {spec.name} uses {spec.timeframe} bars but the feed is "
                    f"{feed.timeframe}"
                )
            if spec.side != "long":
                raise ValueError(f"strategy {spec.name} is not long-only (ALLOW_SHORTS=false)")
        self.specs = list(specs)
        self.symbols = sorted(set(symbols))
        self.feed = feed
        self.clock = clock
        self.executor = executor
        self.broker = executor.broker
        self.risk = executor.risk
        self.log = decision_log
        self.news = news
        self.alert = alert
        self.data_stale_seconds = data_stale_seconds
        self.flatten_at = flatten_at
        self.bar_length = TIMEFRAMES[feed.timeframe]
        self.history: dict[str, list[dict[str, Any]]] = {symbol: [] for symbol in self.symbols}
        self.evaluators = {
            (spec.name, symbol): SignalEvaluator(spec)
            for spec in self.specs
            for symbol in self.symbols
        }
        self.pending: dict[str, _Pending] = {}
        self.day: date | None = None
        self.trading_today = False
        self.heartbeat_path = heartbeat_path
        self.live_mode = live_mode
        self.last_bar: datetime | None = None

    # --- Session -------------------------------------------------------------------------

    def start_day(self, today: date) -> bool:
        """The premarket check for `today`. Returns True if it is a trading day.
        Runs once per New York date, before that date's first bar."""
        self.day = today
        self.pending.clear()
        self.trading_today = is_trading_day(today)
        if not self.trading_today:
            self._log("*", "PREMARKET", f"{today} is not a trading day", {}, "no trading")
            return False
        last_day = self.risk.state.trading_date
        if last_day and last_day != today.isoformat():
            held = sorted(self.broker.positions_by_symbol)
            if held:
                reason = f"positions {held} were held overnight from {last_day}"
                self.risk.trip_kill_switch(reason)
                send_alert(self.alert, f"Kill switch on: {reason}")
            # A new day: today's trade count and P&L start from zero.
            self.executor.reset_day()
        self.risk.start_trading_day(today.isoformat())
        status = "kill switch ON: exits only" if self.risk.kill_switch else "ready"
        self._log("*", "PREMARKET", status, {"date": today.isoformat()}, status)
        return True

    def warm_up(self, symbol: str, bars: Iterable[dict[str, Any]]) -> int:
        """Feed today's earlier bars to the indicators without trading on
        them (a session started or restarted mid-day). Returns the count.
        Runs the premarket check for the date first, as on_bar would."""
        if symbol not in self.history:
            return 0
        count = 0
        for bar in bars:
            day = bar["timestamp"].astimezone(ET).date()
            if day != self.day:
                self.start_day(day)
            if not self.trading_today:
                continue
            self.history[symbol].append(bar)
            for spec in self.specs:
                try:
                    self.evaluators[(spec.name, symbol)].update(bar)
                except (ValueError, TypeError, KeyError):
                    continue
            count += 1
        if count:
            self._log(symbol, "WARMUP", f"{count} earlier bars loaded", {}, "no trading on them")
        return count

    def step(self) -> int:
        """Process every bar the feed has completed by now. Returns the count."""
        now = self.clock.now()
        bars = self.feed.new_bars(now)
        for symbol, bar in bars:
            self.on_bar(symbol, bar, now)
            self.last_bar = bar["timestamp"]
        if bars:
            self._heartbeat(now)
        return len(bars)

    def _heartbeat(self, now: datetime) -> None:
        """Record the last bar the loop handled (written when bars arrive), so
        the dashboard can show data freshness. A failed write is only logged:
        it must never stop the session."""
        if self.heartbeat_path is None:
            return
        payload = {
            "checked_at": now.isoformat(),
            "last_bar": self.last_bar.isoformat() if self.last_bar else None,
        }
        # A freshness hint, not trusted state: replace in one step, no fsync.
        temp = self.heartbeat_path.with_suffix(".tmp")
        try:
            temp.write_text(json.dumps(payload), encoding="utf-8")
            os.replace(temp, self.heartbeat_path)
        except OSError as error:
            _log.warning("Heartbeat not written (%s)", type(error).__name__)

    # --- One bar ---------------------------------------------------------------------------

    def on_bar(self, symbol: str, bar: dict[str, Any], now: datetime) -> None:
        if symbol not in self.history:
            return  # not in the universe for this session
        local = bar["timestamp"].astimezone(ET)
        if local.date() != self.day:
            self.start_day(local.date())
        if not self.trading_today:
            return
        history = self.history[symbol]
        history.append(bar)
        index = len(history) - 1
        self._enter_if_pending(symbol, history, index)
        if symbol in self.broker.positions_by_symbol:
            self._manage(symbol, bar)
        if symbol in self.broker.positions_by_symbol and flatten_due(local, self.flatten_at):
            fills = self.executor.flatten(
                bar["timestamp"], {symbol: float(bar["close"])}, self.flatten_at
            )
            for fill in fills:
                self._log(symbol, "EXIT", "flatten", _fill_fields(fill, bar["timestamp"]), "closed")
        self._evaluate(symbol, bar, index, now)

    def _enter_if_pending(self, symbol: str, history: list[dict[str, Any]], index: int) -> None:
        pending = self.pending.pop(symbol, None)
        if pending is None or symbol in self.broker.positions_by_symbol:
            return
        bar = history[index]
        signal_bar = history[pending.signal_index]
        if bar["timestamp"] - signal_bar["timestamp"] != self.bar_length:
            self._log(
                symbol,
                "SKIP",
                "missing bar before the entry",
                {"decision_id": pending.decision_id},
                "no order",
            )
            return
        if bar["timestamp"].astimezone(ET).date() != signal_bar["timestamp"].astimezone(ET).date():
            return
        plan = plan_entry(
            pending.spec,
            history,
            pending.signal_index,
            pending.values,
            float(bar["open"]),
            self.broker.slippage_bps,
        )
        result = self.executor.enter(
            symbol,
            entry_price=float(bar["open"]),
            stop_price=plan.stop,
            take_profit=plan.target,
            trailing_distance=plan.trailing_distance,
            when=bar["timestamp"],
            data_age_seconds=pending.data_age_seconds,
            halted=self.feed.halted(symbol),
            regime=None if plan.regime is None else plan.regime.value,
            allowed_regimes=pending.spec.allowed_regimes,
            live_mode=self.live_mode,
        )
        if result is not None:
            self._log(
                symbol,
                "FILL",
                f"entry for {pending.spec.name}",
                {
                    **_fill_fields(result, bar["timestamp"]),
                    "signal_id": pending.decision_id,
                    "strategy": pending.spec.name,
                },
                "opened",
            )

    def _manage(self, symbol: str, bar: dict[str, Any]) -> None:
        try:
            result = self.executor.manage_bar(symbol, bar)
        except ValueError as error:
            message = f"could not manage {symbol} on a bad bar ({error}); position kept"
            send_alert(self.alert, message)
            self._log(symbol, "ALERT", message, {}, "position kept")
            return
        if result is not None:
            self._log(
                symbol,
                "EXIT",
                str(result.get("exit_reason")),
                _fill_fields(result, bar["timestamp"]),
                "closed",
            )

    def _evaluate(self, symbol: str, bar: dict[str, Any], index: int, now: datetime) -> None:
        signalled: tuple[StrategySpec, dict[str, float | None]] | None = None
        for spec in self.specs:
            try:
                evaluation = self.evaluators[(spec.name, symbol)].update(bar)
            except (ValueError, TypeError, KeyError) as error:
                self._log(
                    symbol,
                    "SKIP",
                    f"bad bar for {spec.name} ({type(error).__name__})",
                    {},
                    "no signal",
                )
                continue
            if evaluation.signal and signalled is None:
                signalled = (spec, evaluation.values)
        if signalled is None or symbol in self.broker.positions_by_symbol:
            return
        spec, values = signalled
        decision_id = new_decision_id()
        inputs = {
            "decision_id": decision_id,
            "strategy": spec.name,
            "bar": bar["timestamp"].isoformat(),
        }
        blocked = self._news_block(symbol)
        if blocked is not None:
            self._log(symbol, "SKIP", blocked, inputs, "no order")
            return
        age = (now - (bar["timestamp"] + self.bar_length)).total_seconds()
        self.pending[symbol] = _Pending(spec, index, dict(values), max(age, 0.0), decision_id)
        self._log(
            symbol, "SIGNAL", f"{spec.name} signalled", inputs, "entry queued for the next bar"
        )

    def _news_block(self, symbol: str) -> str | None:
        """The premarket news check can only block (advisory SKIP)."""
        if self.news is None:
            return None
        decision = self.news.get(symbol)
        if decision is None:
            return "no premarket news check for this symbol"
        if getattr(decision, "decision", None) != "OK":
            return f"premarket news check: SKIP ({getattr(decision, 'reason', '')})"
        return None

    def _log(
        self, symbol: str, decision: str, reason: str, inputs: dict[str, Any], outcome: str
    ) -> None:
        self.log.log(
            symbol=symbol, decision=decision, reason=reason, inputs=inputs, outcome=outcome
        )


def _fill_fields(fill: Mapping[str, Any], bar_time: datetime) -> dict[str, Any]:
    """The structured part of a broker fill for the decision log (the
    end-of-day review reads these fields). `bar_time` is the bar it filled on."""
    return {
        "bar_time": bar_time.isoformat(),
        "decision_id": fill.get("decision_id"),
        "client_order_id": fill.get("client_order_id"),
        "side": fill.get("side"),
        "quantity": fill.get("quantity"),
        "fill_price": fill.get("fill_price"),
        "fee": fill.get("fee"),
    }


def run_session(
    loop: PaperLoop,
    clock: Clock,
    sleep: Callable[[float], object],
    *,
    until: datetime,
    poll_seconds: float = 5.0,
    on_poll: Callable[[], object] | None = None,
) -> None:
    """The scheduler: poll the feed every `poll_seconds` until `until`. With a
    FakeClock, `sleep` advances the clock, so a whole session replays at once.
    `on_poll` runs before each step (e.g. Telegram /status and /kill), so a
    /kill takes effect before the next bar is handled."""
    if poll_seconds <= 0:
        raise ValueError("poll_seconds must be positive")
    while clock.now() < until:
        if on_poll is not None:
            on_poll()
        loop.step()
        sleep(poll_seconds)
    if on_poll is not None:
        on_poll()
    loop.step()


def build_paper_loop(
    *,
    specs: Sequence[StrategySpec],
    symbols: Iterable[str],
    feed: BarFeed,
    clock: Clock,
    fees: FeeSchedule,
    state_dir: Path,
    starting_cash: float,
    settings: Settings = _SETTINGS,
    slippage_bps: float = 5.0,
    news: Mapping[str, Any] | None = None,
    alert: Callable[[str], None] | None = None,
    broker_factory: Callable[..., PaperBroker] = PaperBroker,
    live_mode: bool = False,
) -> PaperLoop:
    """Wire a session: persisted risk state and account in `state_dir`
    (reconciled at start; any mismatch turns the kill switch on), the
    JSON-lines decision log, the executor and the loop. A live session
    (ROADMAP 20) passes a broker_factory that sends orders to Tiger."""
    risk = RiskEngine(state_store=RiskStateStore(state_dir / "risk_state.json"))
    broker = open_paper_broker(
        PaperStateStore(state_dir / "paper_state.json"),
        risk,
        starting_cash=starting_cash,
        fee_model=fees,
        slippage_bps=slippage_bps,
        allow_shorts=False,
        fractional_shares=settings.fractional_shares and not live_mode,
        broker_factory=broker_factory,
    )
    log = JsonlDecisionLog(state_dir / "decisions.jsonl", clock)
    executor = TradeExecutor(
        broker,
        risk,
        fees,
        max_trades_per_day=settings.max_trades_per_day,
        fractional=settings.fractional_shares,
        precision=settings.fractional_precision,
        fractional_min_order_value=settings.fractional_min_order_value,
        alert=alert,
        decision_logger=log,
    )
    if risk.kill_switch:
        send_alert(
            alert, f"Paper session starts with the kill switch on: {risk.state.kill_switch_reason}"
        )
    return PaperLoop(
        specs=specs,
        symbols=symbols,
        feed=feed,
        clock=clock,
        executor=executor,
        decision_log=log,
        news=news,
        alert=alert,
        flatten_at=settings.flatten_time,
        heartbeat_path=state_dir / "heartbeat.json",
        live_mode=live_mode,
    )
