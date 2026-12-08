from typing import Any, Protocol


class BrokerInterface(Protocol):
    """Brokers execute only risk-approved orders (trading_bot.risk.approval)."""

    def equity(self) -> float: ...

    def positions(self) -> dict[str, float]: ...

    def execute(self, order: object, fill_price: float) -> dict[str, Any]: ...
