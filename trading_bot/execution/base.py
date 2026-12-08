from typing import Any, Protocol


class BrokerInterface(Protocol):
    def equity(self) -> float: ...

    def positions(self) -> dict[str, float]: ...

    def submit_market_order(
        self, symbol: str, side: str, quantity: float, next_bar_open: float
    ) -> dict[str, Any]: ...
