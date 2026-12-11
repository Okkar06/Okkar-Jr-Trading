"""Tiger Brokers adapter: read-only account access (ROADMAP 19).

Every tigeropen call here was checked against the installed tigeropen 3.9.5
source (site-packages/tigeropen):
  - tiger_open_config.get_client_config(private_key_path=, tiger_id=,
    account=, timeout=)                           builds the client config
  - trade.trade_client.TradeClient(client_config)
  - TradeClient.get_managed_accounts(account=None) -> [AccountProfile]
        AccountProfile.account / .capability / .status (docstring statuses:
        New, Funded, Open, Pending, Abandoned, Rejected, Closed, Unknown)
  - TradeClient.get_assets(account=None) -> [PortfolioAccount]
        PortfolioAccount.account, .summary (an Account whose net_liquidation,
        cash, buying_power default to float('inf') when not sent)
  - TradeClient.get_positions(account=, sec_type=SecurityType.STK,
    market=Market.US) -> [Position]; Position.contract.symbol, .quantity
  - common.util.account_util.AccountUtil.is_paper_account(account): the SDK's
    own rule (all digits and at least PAPER_ACCOUNT_DIGIT_LEN = 17 long); the
    config uses it to pick the paper (sandbox) server.

Orders (ROADMAP 20), also checked against the source:
  - common.util.contract_utils.stock_contract(symbol, currency)
  - common.util.order_utils.market_order(account, contract, action, quantity)
    -> Order (order_type 'MKT', time_in_force 'DAY'); Order.user_mark is sent
  - TradeClient.place_order(order) -> global order id
  - TradeClient.get_order(account=, id=) -> Order with .status (OrderStatus:
    Filled, Cancelled, Inactive, Invalid, ...; .active), .filled,
    .avg_fill_price
  - TradeClient.cancel_order(account=, id=)

Startup check (fail closed): the configured account for the mode must be the
right kind (paper rule for paper, the opposite for live), be one of the
managed accounts, and be in an active status. Otherwise TigerAccountError and
the bot refuses to start.

A real order is placed only when ALL hold: a signed ApprovedOrder from the
risk engine; live mode with LIVE_TRADING=true and --confirm-live; a passed
account check; the human's live_verification.yaml fully verified; a long-only
side (buy/sell); a whole-share quantity. Anything else raises before Tiger is
called. An unclear outcome (an error after the order may have reached Tiger)
raises TigerOrderUncertain so the caller turns the kill switch on.
"""

from __future__ import annotations

import time
from collections.abc import Callable
from dataclasses import dataclass
from math import isfinite
from pathlib import Path
from typing import Any, Literal, NoReturn

import yaml
from pydantic import BaseModel, ConfigDict, ValidationError

from trading_bot.config.settings import ROOT, Settings
from trading_bot.execution.paper import client_order_id
from trading_bot.risk.approval import ApprovedOrder, verify

Mode = Literal["paper", "live"]
REQUEST_TIMEOUT_SECONDS = 15
# TODO(verify tigeropen): which statuses a working PAPER account reports. The
# docstring lists New, Funded, Open, Pending, Abandoned, Rejected, Closed,
# Unknown; only these two are accepted until the read-only paper test shows it.
ACTIVE_STATUSES = frozenset({"Funded", "Open"})
# TODO(verify tigeropen): AccountProfile.account_type values (parsed by the SDK
# but undocumented). Not used; the paper/live rule is AccountUtil's.


LIVE_VERIFICATION_FILE = ROOT / "trading_bot/config/live_verification.yaml"
FILL_TIMEOUT_SECONDS = 30.0
POLL_SECONDS = 0.5
# Long only (ALLOW_SHORTS=false): short and cover never reach Tiger.
_ACTIONS = {"buy": "BUY", "sell": "SELL"}


class TigerOrderError(RuntimeError):
    """The order was refused or did not fill. No position changed at Tiger."""


class TigerOrderUncertain(RuntimeError):
    """The order may or may not have reached Tiger. Stop and check by hand."""


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, frozen=True)


class VerificationItems(_Strict):
    bar_time: bool
    account_status: bool
    whole_share_market_orders: bool
    order_status_fields: bool
    user_mark_accepted: bool
    fees_match: bool
    settlement_and_day_trading: bool


class LiveVerification(_Strict):
    verified_by: str
    verified_on: str
    items: VerificationItems

    def missing(self) -> list[str]:
        """What still blocks live orders (empty means unlocked)."""
        gaps = [name for name, done in self.items.model_dump().items() if not done]
        if not self.verified_by.strip():
            gaps.append("verified_by")
        if not self.verified_on.strip():
            gaps.append("verified_on")
        return gaps


def load_live_verification(path: Path = LIVE_VERIFICATION_FILE) -> LiveVerification:
    """The human's live-order checklist. An unreadable or invalid file counts
    as nothing verified (fail closed)."""
    try:
        return LiveVerification.model_validate(yaml.safe_load(path.read_text(encoding="utf-8")))
    except (OSError, ValueError, ValidationError, yaml.YAMLError):
        return LiveVerification(
            verified_by="",
            verified_on="",
            items=VerificationItems(
                bar_time=False,
                account_status=False,
                whole_share_market_orders=False,
                order_status_fields=False,
                user_mark_accepted=False,
                fees_match=False,
                settlement_and_day_trading=False,
            ),
        )


@dataclass(frozen=True)
class OrderFill:
    order_id: int
    quantity: float
    average_price: float


class TigerAccountError(RuntimeError):
    """The Tiger account does not match the requested mode or isn't usable."""


class TigerConfigError(RuntimeError):
    """Tiger credentials are missing or unsafe. Never contains secret values."""


@dataclass(frozen=True)
class AccountSummary:
    account: str
    net_liquidation: float
    cash: float
    buying_power: float
    currency: str | None


def account_is_paper(account: str) -> bool:
    """The SDK's own paper-account rule (AccountUtil.is_paper_account)."""
    from tigeropen.common.util.account_util import AccountUtil

    return bool(AccountUtil.is_paper_account(account))


def _account_for(settings: Settings, mode: Mode) -> str:
    secret = settings.tiger_paper_account if mode == "paper" else settings.tiger_live_account
    if secret is None or not secret.get_secret_value().strip():
        raise TigerConfigError(f"TIGER_{mode.upper()}_ACCOUNT is not set")
    return secret.get_secret_value().strip()


def client_config(settings: Settings, mode: Mode) -> Any:
    """The tigeropen client config for `mode`. The private key stays where it
    is (outside the repo); this code never reads it, the SDK does."""
    if settings.tiger_id is None or not settings.tiger_id.get_secret_value().strip():
        raise TigerConfigError("TIGER_ID is not set")
    if not settings.tiger_private_key_path:
        raise TigerConfigError("TIGER_PRIVATE_KEY_PATH is not set")
    key_path = Path(settings.tiger_private_key_path).expanduser().resolve()
    if key_path.is_relative_to(ROOT.resolve()):
        raise TigerConfigError("The Tiger private key must be stored outside the repository")
    from tigeropen.tiger_open_config import get_client_config

    return get_client_config(
        private_key_path=str(key_path),
        tiger_id=settings.tiger_id.get_secret_value().strip(),
        account=_account_for(settings, mode),
        timeout=REQUEST_TIMEOUT_SECONDS,
    )


def _finite(value: Any, name: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not isfinite(value):
        raise TigerAccountError(f"Tiger returned no usable {name}")
    return float(value)


class TigerBroker:
    """Read-only Tiger account access plus the account-type check. Orders stay
    disabled until ROADMAP 20 (the human verifies every TODO first)."""

    def __init__(
        self,
        live_enabled: bool = False,
        confirm_live: bool = False,
        *,
        trade_client: Any = None,
        account: str | None = None,
        mode: Mode = "paper",
    ) -> None:
        self.live_enabled = live_enabled
        self.confirm_live = confirm_live
        self._client = trade_client
        self.account_id = account
        self.mode = mode
        self.account_checked = False
        self.verification_path = LIVE_VERIFICATION_FILE
        self.sleep: Callable[[float], object] = time.sleep
        self.monotonic: Callable[[], float] = time.monotonic

    @classmethod
    def connect(
        cls,
        settings: Settings,
        mode: Mode,
        *,
        confirm_live: bool = False,
        trade_client: Any = None,
        read_only: bool = False,
    ) -> TigerBroker:
        """Connect and run the account check. Raises (so the bot refuses to
        start) on any mismatch or error. Live needs both live guards unless
        `read_only` (account checks only: the broker is built with live
        trading off, so it can never place an order)."""
        if mode == "live" and not read_only and not (settings.live_trading and confirm_live):
            raise RuntimeError("Live mode requires LIVE_TRADING=true and --confirm-live")
        account = _account_for(settings, mode)
        if trade_client is None:
            from tigeropen.trade.trade_client import TradeClient

            trade_client = TradeClient(client_config(settings, mode))
        broker = cls(
            settings.live_trading and not read_only,
            confirm_live and not read_only,
            trade_client=trade_client,
            account=account,
            mode=mode,
        )
        broker.check_account()
        return broker

    def _connected(self) -> tuple[Any, str]:
        if self._client is None or not self.account_id:
            raise NotImplementedError(
                "Tiger is not connected: use TigerBroker.connect(settings, mode)"
            )
        return self._client, self.account_id

    def check_account(self) -> None:
        """The configured account must be the right kind for the mode, be
        managed by these credentials, and be active."""
        client, account = self._connected()
        paper = account_is_paper(account)
        if self.mode == "paper" and not paper:
            raise TigerAccountError("Paper mode needs a Tiger paper account; this one is live")
        if self.mode == "live" and paper:
            raise TigerAccountError("Live mode needs a Tiger live account; this one is paper")
        try:
            profiles = client.get_managed_accounts(account=account)
        except Exception as error:  # noqa: BLE001 - any SDK/network error fails closed
            raise TigerAccountError(
                f"Could not read the Tiger account list ({type(error).__name__})"
            ) from None
        matches = [p for p in profiles or [] if str(getattr(p, "account", "")) == account]
        if not matches:
            raise TigerAccountError("The configured account is not managed by these credentials")
        status = getattr(matches[0], "status", None)
        if status not in ACTIVE_STATUSES:
            raise TigerAccountError(f"The Tiger account is not active (status {status!r})")
        self.account_checked = True

    def account_summary(self) -> AccountSummary:
        client, account = self._connected()
        try:
            portfolios = client.get_assets(account=account)
        except Exception as error:  # noqa: BLE001
            raise TigerAccountError(
                f"Could not read Tiger assets ({type(error).__name__})"
            ) from None
        match = [p for p in portfolios or [] if str(getattr(p, "account", "")) == account]
        if not match:
            raise TigerAccountError("Tiger returned no assets for the configured account")
        summary = match[0].summary
        return AccountSummary(
            account=account,
            net_liquidation=_finite(getattr(summary, "net_liquidation", None), "net liquidation"),
            cash=_finite(getattr(summary, "cash", None), "cash"),
            buying_power=_finite(getattr(summary, "buying_power", None), "buying power"),
            currency=getattr(summary, "currency", None),
        )

    def account(self) -> AccountSummary:
        return self.account_summary()

    def positions(self) -> dict[str, float]:
        """US stock positions: symbol -> signed quantity."""
        client, account = self._connected()
        from tigeropen.common.consts import Market, SecurityType

        try:
            rows = client.get_positions(
                account=account, sec_type=SecurityType.STK, market=Market.US
            )
        except Exception as error:  # noqa: BLE001
            raise TigerAccountError(
                f"Could not read Tiger positions ({type(error).__name__})"
            ) from None
        held: dict[str, float] = {}
        for row in rows or []:
            symbol = getattr(getattr(row, "contract", None), "symbol", None)
            if not isinstance(symbol, str) or not symbol:
                raise TigerAccountError("Tiger returned a position without a symbol")
            quantity = _finite(getattr(row, "quantity", None), f"{symbol} quantity")
            if quantity:
                held[symbol] = held.get(symbol, 0.0) + quantity
        return held

    def quotes(self, symbols: list[str]) -> NoReturn:
        raise NotImplementedError(
            "Quotes come from TigerDataSource (trading_bot/data/tiger_source.py)"
        )

    def live_order_blockers(self) -> list[str]:
        """Every reason a real order would be refused right now."""
        blockers = []
        if self.mode != "live":
            blockers.append("not in live mode")
        if not (self.live_enabled and self.confirm_live):
            blockers.append("LIVE_TRADING=true and --confirm-live are both required")
        if self._client is None or not self.account_id or not self.account_checked:
            blockers.append("the live account check has not passed")
        blockers += [
            f"live_verification.yaml: {item} not verified"
            for item in load_live_verification(self.verification_path).missing()
        ]
        return blockers

    def execute(self, order: object, fill_price: float) -> OrderFill:
        """Place a real market order for a risk-approved order and wait for
        the fill. `fill_price` is ignored: Tiger decides the price."""
        approved: ApprovedOrder = verify(order)  # only risk-approved orders
        blockers = self.live_order_blockers()
        if blockers:
            raise RuntimeError("Tiger order placement is disabled: " + "; ".join(blockers))
        action = _ACTIONS.get(approved.side)
        if action is None:
            raise TigerOrderError(f"{approved.side} orders are not allowed (long only)")
        quantity = approved.quantity
        if quantity < 1 or quantity != int(quantity):
            # TODO(verify tigeropen): fractional orders (quantity_scale). Whole shares only.
            raise TigerOrderError("Live orders must be whole shares")
        client, account = self._connected()
        from tigeropen.common.util.contract_utils import stock_contract
        from tigeropen.common.util.order_utils import market_order

        tiger_order = market_order(
            account, stock_contract(approved.symbol, "USD"), action, int(quantity)
        )
        tiger_order.user_mark = client_order_id(approved.decision_id)
        try:
            order_id = client.place_order(tiger_order)
        except Exception as error:  # noqa: BLE001 - the order may have reached Tiger
            raise TigerOrderUncertain(
                f"place_order failed ({type(error).__name__}); check Tiger for "
                f"{client_order_id(approved.decision_id)} before trading again"
            ) from None
        if isinstance(order_id, bool) or not isinstance(order_id, int):
            raise TigerOrderUncertain("Tiger returned no order id; check the account by hand")
        return self._await_fill(client, account, order_id)

    def _await_fill(self, client: Any, account: str, order_id: int) -> OrderFill:
        deadline = self.monotonic() + FILL_TIMEOUT_SECONDS
        state = self._order_state(client, account, order_id)
        while state is None or getattr(state, "active", True):
            if self.monotonic() >= deadline:
                try:
                    client.cancel_order(account=account, id=order_id)
                except Exception as error:  # noqa: BLE001
                    raise TigerOrderUncertain(
                        f"order {order_id} did not fill and could not be cancelled "
                        f"({type(error).__name__}); check Tiger by hand"
                    ) from None
                self.sleep(POLL_SECONDS * 4)
                state = self._order_state(client, account, order_id)
                if state is None or getattr(state, "active", True):
                    raise TigerOrderUncertain(
                        f"order {order_id} is still open after cancelling; check Tiger by hand"
                    )
                break
            self.sleep(POLL_SECONDS)
            state = self._order_state(client, account, order_id)
        filled = getattr(state, "filled", None)
        price = getattr(state, "avg_fill_price", None)
        if isinstance(filled, bool) or not isinstance(filled, (int, float)) or not isfinite(filled):
            raise TigerOrderUncertain(
                f"order {order_id} has an unreadable filled quantity; check Tiger by hand"
            )
        if filled <= 0:
            raise TigerOrderError(
                f"order {order_id} ended without a fill ({getattr(state, 'status', None)})"
            )
        if (
            isinstance(price, bool)
            or not isinstance(price, (int, float))
            or not isfinite(price)
            or price <= 0
        ):
            raise TigerOrderUncertain(
                f"order {order_id} filled without a valid price; check Tiger by hand"
            )
        return OrderFill(order_id, float(filled), float(price))

    def _order_state(self, client: Any, account: str, order_id: int) -> Any:
        try:
            return client.get_order(account=account, id=order_id)
        except Exception:  # noqa: BLE001 - keep polling until the deadline
            return None

    # TODO(verify tigeropen): validate fractional order support, order types, and precision.
    # TODO(verify tigeropen): check shortability and earnings restrictions through supported APIs.
    # TODO(verify tigeropen): verify same-day sale-proceeds reuse, settlement, and account day-trading limits.

    def require_live_guards(self) -> None:
        """Raise unless real orders are allowed right now (see live_order_blockers)."""
        if not self.live_enabled or not self.confirm_live:
            raise RuntimeError("Live mode requires LIVE_TRADING=true and --confirm-live")
        blockers = self.live_order_blockers()
        if blockers:
            raise RuntimeError("Live order placement remains disabled: " + "; ".join(blockers))
