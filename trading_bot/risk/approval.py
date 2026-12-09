"""ApprovedOrder: the only thing a broker will execute.

Red line: the risk engine has the final say on every order. An ApprovedOrder is
signed with HMAC-SHA256 over all of its fields, using a random key that exists
only in this process's memory. Only the risk engine (trading_bot/risk/engine.py)
may call `_sign`; a source-scan test enforces that. Brokers call `verify`,
which rejects anything that is not a correctly signed ApprovedOrder, including
an approved order whose fields were changed afterwards (e.g. a bigger quantity).

See docs/handoff/013-approved-orders.md (ROADMAP 7a).
"""

from __future__ import annotations

import hashlib
import hmac
import json
import secrets
import uuid
from dataclasses import asdict, dataclass, replace
from math import isfinite
from typing import Literal

# Per-process signing key: random, never persisted, never logged.
_SECRET = secrets.token_bytes(32)

# Quantities closer than this are equal (float rounding dust; the broker's
# quantity step is 0.00001, far larger).
QUANTITY_EPSILON = 1e-9

ENTRY_SIDES = frozenset({"buy", "short"})
EXIT_SIDES = frozenset({"sell", "cover"})

Side = Literal["buy", "sell", "short", "cover"]
Kind = Literal["entry", "exit"]


@dataclass(frozen=True)
class ApprovedOrder:
    symbol: str
    side: Side
    quantity: float
    kind: Kind
    decision_id: str
    reason: str
    stop_loss: float | None = None
    take_profit: float | None = None
    # Distance of an auto-ratcheting trailing stop (ROADMAP 8); signed with the
    # rest, so it cannot be changed after approval.
    trailing_distance: float | None = None
    signature: str = ""

    def __repr__(self) -> str:  # never print the signature
        return (
            f"ApprovedOrder({self.kind} {self.side} {self.quantity} {self.symbol}, "
            f"decision_id={self.decision_id})"
        )


def new_decision_id() -> str:
    return uuid.uuid4().hex


def _payload(order: ApprovedOrder) -> bytes:
    fields = asdict(order)
    fields.pop("signature")
    return json.dumps(fields, sort_keys=True, separators=(",", ":")).encode("utf-8")


def _signature(order: ApprovedOrder) -> str:
    return hmac.new(_SECRET, _payload(order), hashlib.sha256).hexdigest()


def _check_shape(order: ApprovedOrder) -> None:
    if order.kind == "entry" and order.side not in ENTRY_SIDES:
        raise PermissionError(f"Entry orders must buy or short, got {order.side!r}")
    if order.kind == "exit" and order.side not in EXIT_SIDES:
        raise PermissionError(f"Exit orders must sell or cover, got {order.side!r}")
    if order.kind not in ("entry", "exit"):
        raise PermissionError(f"Unknown order kind {order.kind!r}")
    if not isfinite(order.quantity) or order.quantity <= 0:
        raise PermissionError("Approved quantity must be finite and positive")
    if not order.decision_id:
        raise PermissionError("Approved order needs a decision id")
    if order.trailing_distance is not None and (
        order.kind != "entry"
        or not isfinite(order.trailing_distance)
        or order.trailing_distance <= 0
    ):
        raise PermissionError("A trailing distance must be finite, positive and on an entry")


def _sign(
    *,
    symbol: str,
    side: Side,
    quantity: float,
    kind: Kind,
    decision_id: str,
    reason: str,
    stop_loss: float | None = None,
    take_profit: float | None = None,
    trailing_distance: float | None = None,
) -> ApprovedOrder:
    """Issue a signed order. ONLY the risk engine may call this."""
    order = ApprovedOrder(
        symbol=symbol,
        side=side,
        quantity=float(quantity),
        kind=kind,
        decision_id=decision_id,
        reason=reason,
        stop_loss=stop_loss,
        take_profit=take_profit,
        trailing_distance=None if trailing_distance is None else float(trailing_distance),
    )
    _check_shape(order)
    return replace(order, signature=_signature(order))


def verify(order: object) -> ApprovedOrder:
    """Return the order if it is a genuine, unaltered ApprovedOrder; otherwise
    raise PermissionError. Brokers call this before executing anything."""
    if type(order) is not ApprovedOrder:
        raise PermissionError("Brokers accept only an ApprovedOrder issued by the risk engine")
    if not order.signature or not hmac.compare_digest(order.signature, _signature(order)):
        raise PermissionError("ApprovedOrder signature is invalid (forged or altered)")
    _check_shape(order)
    return order
