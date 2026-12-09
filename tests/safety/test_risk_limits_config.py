"""Red line: never change risk limits without an explicit human instruction.

ROADMAP 2 made risk_limits.yaml the single source of the default limits. This
test pins the human-approved values, so an accidental edit to the YAML (or to
the loader) fails CI. Change these numbers only together with a human
decision recorded in a handoff.
"""

from trading_bot.config.loaders import load_risk_limits
from trading_bot.risk.engine import RiskLimits

APPROVED = {
    "risk_per_trade_pct": 0.01,
    "daily_loss_limit_pct": 0.03,
    "max_drawdown_pct": 0.15,
    "max_open_positions": 2,
    "max_stock_exposure_pct": 0.50,
    "max_total_exposure_pct": 1.00,  # human decision 2026-12-08
    "short_margin_minimum": 2000,
    "data_stale_seconds": 60,
    "jumpy_size_factor": 0.5,
}


def test_risk_limits_yaml_holds_the_approved_values() -> None:
    assert load_risk_limits().model_dump() == APPROVED


def test_risk_engine_defaults_match_the_approved_values() -> None:
    limits = RiskLimits()
    for field in RiskLimits.__dataclass_fields__:
        assert getattr(limits, field) == APPROVED[field]
