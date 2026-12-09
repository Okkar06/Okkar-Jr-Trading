from datetime import date

from trading_bot.clock import Clock, SystemClock
from trading_bot.market import ET


def check_watchlist(
    symbols: list[str],
    headline_provider,
    llm_client,
    cache: dict[tuple[date, str], object] | None = None,
    clock: Clock | None = None,
) -> dict[str, object]:
    """Run one advisory news check per symbol per New York trading date."""
    cache = cache if cache is not None else {}
    today = (clock or SystemClock()).now().astimezone(ET).date()
    decisions = {}
    for symbol in symbols:
        key = (today, symbol)
        if key not in cache:
            try:
                cache[key] = llm_client.news_check(symbol, headline_provider(symbol))
            # Fail closed: any headline or LLM error means an advisory SKIP.
            except Exception:  # noqa: BLE001
                from trading_bot.ai.client import NewsDecision

                cache[key] = NewsDecision(decision="SKIP", reason="News check failed", confidence=0)
        decisions[symbol] = cache[key]
    return decisions
