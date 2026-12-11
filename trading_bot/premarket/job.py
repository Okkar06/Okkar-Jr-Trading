"""Premarket news check (ROADMAP 15).

Before the session, ask the advisory LLM once per symbol per New York date
whether to SKIP the symbol today. The result goes to the paper loop as
`news`, which can only block a signal (advisory SKIP), never create one.

Fail closed: a headline source or LLM error, or a malformed answer, gives
SKIP for that symbol. The clock is injected (no wall-clock reads here).
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, MutableMapping
from datetime import date
from typing import Any, Protocol

from trading_bot.ai.client import NewsDecision, skip
from trading_bot.clock import Clock
from trading_bot.market import ET


class NewsChecker(Protocol):
    def news_check(self, symbol: str, headlines: Iterable[Any]) -> NewsDecision: ...


HeadlineProvider = Callable[[str], Iterable[Any]]


def check_watchlist(
    symbols: Iterable[str],
    headline_provider: HeadlineProvider,
    llm_client: NewsChecker,
    cache: MutableMapping[tuple[date, str], NewsDecision] | None = None,
    *,
    clock: Clock,
) -> dict[str, NewsDecision]:
    """One advisory decision per symbol for today's New York date. A cached
    answer for the same date and symbol is reused, so the LLM is asked once
    per symbol per day even if the job runs again."""
    cache = cache if cache is not None else {}
    today = clock.now().astimezone(ET).date()
    decisions: dict[str, NewsDecision] = {}
    for symbol in symbols:
        key = (today, symbol)
        if key not in cache:
            cache[key] = _check(symbol, headline_provider, llm_client)
        decisions[symbol] = cache[key]
    return decisions


def _check(
    symbol: str, headline_provider: HeadlineProvider, llm_client: NewsChecker
) -> NewsDecision:
    try:
        decision = llm_client.news_check(symbol, headline_provider(symbol))
    # Fail closed: any headline or LLM error means an advisory SKIP.
    except Exception:  # noqa: BLE001
        return skip("News check failed")
    if not isinstance(decision, NewsDecision):
        return skip("News check returned an invalid answer")
    return decision
