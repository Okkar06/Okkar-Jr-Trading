"""Optional READ-ONLY checks against the human's real Tiger PAPER account
(ROADMAP 19). Skipped unless TIGER_PAPER_TESTS=1. Never places an order.

Run on your own machine, with TIGER_ID, TIGER_PAPER_ACCOUNT and
TIGER_PRIVATE_KEY_PATH in .env (the key file outside the repo):

    TIGER_PAPER_TESTS=1 pytest -q -m tiger_paper -s

The bar-time test prints one recent 1-minute AAPL bar so you can compare it
with a chart and decide whether Tiger stamps bars at their open or close
(the TODO(verify tigeropen) in trading_bot/data/tiger_source.py).
"""

from __future__ import annotations

import os
from datetime import UTC, datetime, timedelta

import pytest

from trading_bot.config.settings import Settings
from trading_bot.data.tiger_source import TigerDataSource
from trading_bot.execution.tiger import TigerBroker, client_config

pytestmark = [
    pytest.mark.tiger_paper,
    pytest.mark.skipif(
        os.environ.get("TIGER_PAPER_TESTS") != "1",
        reason="read-only Tiger paper checks run only with TIGER_PAPER_TESTS=1",
    ),
]


@pytest.fixture(scope="module")
def settings() -> Settings:
    return Settings.from_env()


def test_paper_account_passes_the_account_check(settings: Settings) -> None:
    broker = TigerBroker.connect(settings, "paper")  # raises on any mismatch
    summary = broker.account_summary()
    assert summary.net_liquidation >= 0 and summary.cash >= 0
    assert isinstance(broker.positions(), dict)


def test_print_a_recent_bar_to_verify_the_bar_time(settings: Settings) -> None:
    raw = TigerDataSource.connect(client_config(settings, "paper"))
    end = datetime.now(UTC)
    frame = raw._client.get_bars(  # direct SDK call: we are checking its convention
        ["AAPL"], period="1min", begin_time=int((end - timedelta(hours=1)).timestamp() * 1000)
    )
    print("\nLatest AAPL 1-min rows from Tiger (time is ms since epoch, UTC):")
    print(frame.tail(3).to_string())
    assert not frame.empty


def test_halt_status_reads(settings: Settings) -> None:
    source = TigerDataSource.connect(client_config(settings, "paper"))
    assert source.halted("AAPL") in (True, False, None)
