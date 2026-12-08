from dataclasses import dataclass
from datetime import datetime

from trading_bot.market import entry_time_allowed, market_is_open


@dataclass(frozen=True)
class RiskLimits:
    risk_per_trade_pct: float = 0.01
    daily_loss_limit_pct: float = 0.03
    max_drawdown_pct: float = 0.15
    max_open_positions: int = 2
    max_stock_exposure_pct: float = 0.50


class RiskEngine:
    def __init__(self, limits: RiskLimits = RiskLimits(), allow_shorts: bool = False):
        self.limits = limits
        self.allow_shorts = allow_shorts
        self.kill_switch = False

    def assess_entry(
        self,
        *,
        symbol: str,
        side: str,
        quantity: float,
        price: float,
        equity: float,
        daily_pnl: float,
        open_positions: dict[str, float],
        when: datetime,
        data_age_seconds: float = 0.0,
        data_stale_seconds: float = 60.0,
        halted: bool = False,
        fees_ok: bool = True,
        shorts_ready: bool = False,
    ) -> tuple[bool, str]:
        if self.kill_switch:
            return False, "kill switch active"
        if data_age_seconds > data_stale_seconds:
            return False, "market data is stale"
        if halted:
            return False, "symbol is halted"
        if not market_is_open(when):
            return False, "market is closed"
        if not entry_time_allowed(when):
            return False, "entry blocked by intraday time window"
        if daily_pnl <= -equity * self.limits.daily_loss_limit_pct:
            return False, "daily loss limit reached"
        if quantity <= 0 or price <= 0 or equity <= 0:
            return False, "invalid order size or price"
        if symbol not in open_positions and len(open_positions) >= self.limits.max_open_positions:
            return False, "maximum open positions reached"
        exposure = open_positions.get(symbol, 0.0) + quantity * price
        if exposure > equity * self.limits.max_stock_exposure_pct:
            return False, "maximum stock exposure exceeded"
        if side.lower() == "short" and not (self.allow_shorts and shorts_ready):
            return False, "short selling is disabled or not approved"
        if side.lower() not in {"long", "short"}:
            return False, "unsupported order side"
        if not fees_ok:
            return False, "fees too high"
        return True, "approved"

    def update_drawdown(self, equity: float, peak_equity: float) -> bool:
        if peak_equity > 0 and equity <= peak_equity * (1 - self.limits.max_drawdown_pct):
            self.kill_switch = True
        return self.kill_switch

    def reset_kill_switch(self) -> None:
        self.kill_switch = False
