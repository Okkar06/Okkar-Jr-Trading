"""Which symbols may be traded in fractional shares.

Tiger only supports fractional trading for selected US stocks and ETFs (check
the "Fractional" tag per symbol in the Tiger app). Human decision 2026-12-08:
paper trading and backtests treat every watchlist symbol as eligible; live
trading uses only symbols the human has confirmed in universe.yaml
(`fractional_live_symbols`), which starts empty, so live is whole shares only.
"""

from __future__ import annotations

from collections.abc import Collection
from pathlib import Path

from trading_bot.config.settings import ROOT, load_yaml

UNIVERSE_FILE = ROOT / "trading_bot/config/universe.yaml"


def load_fractional_live_symbols(path: str | Path = UNIVERSE_FILE) -> frozenset[str]:
    values = load_yaml(path).get("fractional_live_symbols") or []
    if not isinstance(values, list) or not all(isinstance(item, str) for item in values):
        raise ValueError("fractional_live_symbols must be a list of symbols")
    return frozenset(item.upper() for item in values)


def fractional_allowed(
    symbol: str,
    *,
    live_mode: bool,
    enabled: bool,
    live_symbols: Collection[str] | None = None,
) -> bool:
    """Fail closed for live: a symbol is fractional-eligible live only if the
    human confirmed it. Paper and backtests use the global setting."""
    if not enabled:
        return False
    if not live_mode:
        return True
    confirmed = load_fractional_live_symbols() if live_symbols is None else live_symbols
    return symbol.upper() in {item.upper() for item in confirmed}
