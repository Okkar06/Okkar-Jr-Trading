"""Close every open position, trying each one even when others fail.

Red line (trading-safety): flatten all positions at the configured time;
retry and alert on failure. One symbol that cannot be closed must never stop
the others from being closed.
"""

from __future__ import annotations

import logging
from collections.abc import Callable, Mapping
from typing import Any

CLOSE_ATTEMPTS = 3

_log = logging.getLogger("trading_bot.execution")


class FlattenError(RuntimeError):
    """Some positions are still open after every close attempt."""

    def __init__(self, failures: Mapping[str, BaseException], attempts: int) -> None:
        self.failures: dict[str, BaseException] = dict(failures)
        names = ", ".join(sorted(self.failures))
        super().__init__(f"Failed to flatten {names} after {attempts} attempts")


def send_alert(alert: Callable[[str], None] | None, message: str) -> None:
    """Deliver an alert without ever letting a broken channel abort a close."""
    _log.error(message)
    if alert is None:
        return
    try:
        alert(message)
    # A failing notifier must not stop risk-reducing work; it is logged instead.
    except Exception as error:  # noqa: BLE001
        _log.error("Alert delivery failed (%s)", type(error).__name__)


def close_all(
    quantities: Mapping[str, float],
    close: Callable[[str, str, float], dict[str, Any]],
    *,
    alert: Callable[[str], None] | None = None,
    attempts: int = CLOSE_ATTEMPTS,
) -> list[dict[str, Any]]:
    """Close each signed position in `quantities` with `close(symbol, side, qty)`.

    Every symbol gets up to `attempts` tries. All failures are collected, one
    alert lists them, and `FlattenError` is raised only after every symbol has
    been tried. Fills for the symbols that closed are kept.
    """
    # With zero attempts the loop would never run and report success without
    # closing anything; refuse loudly instead (Copilot review of 005).
    if attempts < 1:
        raise ValueError("attempts must be at least 1")
    fills: list[dict[str, Any]] = []
    failures: dict[str, BaseException] = {}
    for symbol, quantity in list(quantities.items()):
        side = "sell" if quantity > 0 else "cover"
        last_error: BaseException | None = None
        for _ in range(attempts):
            try:
                fills.append(close(symbol, side, abs(quantity)))
            # Collect the error and keep flattening the remaining symbols.
            except Exception as error:  # noqa: BLE001
                last_error = error
            else:
                last_error = None
                break
        if last_error is not None:
            failures[symbol] = last_error
    if failures:
        details = "; ".join(
            f"Failed to flatten {symbol} after {attempts} attempts: {type(error).__name__}: {error}"
            for symbol, error in failures.items()
        )
        send_alert(alert, details)
        raise FlattenError(failures, attempts) from next(iter(failures.values()))
    return fills
