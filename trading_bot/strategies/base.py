"""The interface every strategy implements, YAML spec or Python (ROADMAP 10).

A strategy only says whether to enter at the last bar of `history`. It never
sizes, places or manages orders: plain code and the risk engine do that.
`history` is the symbol's bars in time order, up to and including the decision
bar, with timezone-aware timestamps. A strategy must use nothing else: no
later bars, no clock, no network. tests/unit/test_strategy_lookahead.py checks
this for every example strategy.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any, Protocol, runtime_checkable


@runtime_checkable
class Strategy(Protocol):
    name: str

    def signal(self, symbol: str, history: Sequence[Mapping[str, Any]]) -> bool: ...
