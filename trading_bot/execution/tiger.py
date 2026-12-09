from typing import NoReturn

from trading_bot.risk.approval import verify


class TigerBroker:
    """Fail-closed Tiger adapter placeholder; SDK calls must be verified before use."""

    def __init__(self, live_enabled: bool = False, confirm_live: bool = False) -> None:
        self.live_enabled = live_enabled
        self.confirm_live = confirm_live

    def account(self) -> NoReturn:
        raise NotImplementedError("# TODO(verify tigeropen): verify read-only account API")

    def positions(self) -> NoReturn:
        raise NotImplementedError("# TODO(verify tigeropen): verify read-only positions API")

    def quotes(self, symbols: list[str]) -> NoReturn:
        raise NotImplementedError("# TODO(verify tigeropen): verify quote API")

    def execute(self, order: object, fill_price: float) -> NoReturn:
        verify(order)  # only risk-approved orders, even before placement exists
        raise RuntimeError("Tiger order placement is untested and disabled")

    # TODO(verify tigeropen): validate fractional order support, order types, and precision.
    # TODO(verify tigeropen): check shortability and earnings restrictions through supported APIs.
    # TODO(verify tigeropen): verify same-day sale-proceeds reuse, settlement, and account day-trading limits.

    def require_live_guards(self) -> NoReturn:
        if not self.live_enabled or not self.confirm_live:
            raise RuntimeError("Live mode requires LIVE_TRADING=true and --confirm-live")
        raise RuntimeError("Live order placement remains disabled pending Tiger SDK verification")
