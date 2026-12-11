"""Tiger headlines for the premarket news check (ROADMAP 15/19).

Checked against the installed tigeropen 3.9.5 source:
  - news.news_client.NewsClient(client_config)
  - NewsClient.get_stock_news(symbol, lang=, page_count=, page_size=)
    -> NewsPage with .items: [NewsItem]; NewsItem.title, .summary,
    .pub_timestamp (seconds since the epoch), .url; page_size 1..50

Headlines are untrusted text: only titles of recent items are returned, and
the LLM client cleans and caps them again. Any error raises, which the
premarket job turns into an advisory SKIP.
"""

from __future__ import annotations

from datetime import timedelta
from typing import Any

from trading_bot.clock import Clock

PAGE_SIZE = 20


class TigerHeadlines:
    """A `headline_provider(symbol)` for premarket.job.check_watchlist."""

    def __init__(self, news_client: Any, clock: Clock, max_age: timedelta = timedelta(hours=24)):
        self._client = news_client
        self.clock = clock
        self.max_age = max_age

    @classmethod
    def connect(cls, client_config: Any, clock: Clock) -> TigerHeadlines:
        from tigeropen.news.news_client import NewsClient

        return cls(NewsClient(client_config), clock)

    def __call__(self, symbol: str) -> list[str]:
        page = self._client.get_stock_news(symbol, lang="en_US", page_count=1, page_size=PAGE_SIZE)
        oldest = self.clock.now().timestamp() - self.max_age.total_seconds()
        titles = []
        for item in getattr(page, "items", None) or []:
            title, stamp = getattr(item, "title", None), getattr(item, "pub_timestamp", None)
            if not isinstance(title, str) or isinstance(stamp, bool):
                continue
            if not isinstance(stamp, (int, float)) or stamp < oldest:
                continue
            titles.append(title)
        return titles
