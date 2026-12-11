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

Startup check (fail closed): the configured account for the mode must be the
right kind (paper rule for paper, the opposite for live), be one of the
managed accounts, and be in an active status. Otherwise TigerAccountError and
the bot refuses to start. Orders are not placed here (item 20).
"""

from __future__ import annotations

from dataclasses import dataclass
from math import isfinite
from pathlib import Path
from typing import Any, Literal, NoReturn

from trading_bot.config.settings import ROOT, Settings
from trading_bot.risk.approval import verify

Mode = Literal["paper", "live"]
REQUEST_TIMEOUT_SECONDS = 15
# TODO(verify tigeropen): which statuses a working PAPER account reports. The
# docstring lists New, Funded, Open, Pending, Abandoned, Rejected, Closed,
# Unknown; only these two are accepted until the read-only paper test shows it.
ACTIVE_STATUSES = frozenset({"Funded", "Open"})
# TODO(verify tigeropen): AccountProfile.account_type values (parsed by the SDK
# but undocumented). Not used; the paper/live rule is AccountUtil's.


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
