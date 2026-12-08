from typing import Protocol


class Strategy(Protocol):
    name: str

    def signal(self, symbol: str, history: list[dict]) -> bool: ...
