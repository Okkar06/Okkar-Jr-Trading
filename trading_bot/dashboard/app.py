"""Streamlit dashboard (ROADMAP 18). Run with `trading-bot dashboard`.

Read-only except one control: "Stop trading now" (the kill switch), behind a
confirmation. It can only turn the kill switch ON; turning it off stays a
human CLI action (`trading-bot reset-kill-switch --confirm`). The page binds
to 127.0.0.1 and sends no usage statistics (.streamlit/config.toml, and the
launcher passes the same flags). Untrusted text (decision reasons, symbols)
is shown in tables, never as markdown or HTML.
"""

from __future__ import annotations

import os
from pathlib import Path

import streamlit as st

from trading_bot.clock import SystemClock
from trading_bot.dashboard.view import DashboardView, build_view, signed_money
from trading_bot.risk.engine import RiskEngine
from trading_bot.risk.state import RiskStateStore

STATE_DIR_ENV = "OKJ_STATE_DIR"
MODE_ENV = "OKJ_MODE"
STAGE_ENV = "OKJ_STAGE"
KILL_REASON = "kill switch set from the dashboard"

# Static CSS only (no data in it): tabular numerals for every figure.
_CSS = "<style>html, body, [class*='css'] { font-variant-numeric: tabular-nums; }</style>"


def _header(view: DashboardView) -> None:
    mode = ":orange-background[**LIVE**]" if view.mode == "LIVE" else "**PAPER**"
    st.markdown(f"{mode} · {view.stage} · {view.now_et}")
    if view.kill_switch_reason is not None:
        st.error("Kill switch active: no new entries. Exits still run.", icon="⛔")
        st.text(f"Reason: {view.kill_switch_reason}")
    elif view.status == "Running":
        st.success("Running", icon="✅")
    else:
        st.info(view.status)
    if view.stale:
        st.warning(
            "Data is stale: no decision for over 5 minutes while the market is open. "
            "Check that the paper session is running."
        )
    st.caption(f"Last update: {view.last_update_et or 'none yet'}")


def _pnl(view: DashboardView) -> None:
    color = "green" if view.net_pnl_today > 0 else "red" if view.net_pnl_today < 0 else "gray"
    st.markdown("Today's net P&L after fees")
    st.markdown(f"## :{color}[{signed_money(view.net_pnl_today)}]")
    if view.daily_loss_limit is not None:
        used = view.loss_limit_used
        st.progress(
            used,
            text=f"Daily loss limit used: {used:.0%} of ${view.daily_loss_limit:,.2f}",
        )
    columns = st.columns(3)
    columns[0].metric("Fees today", f"${view.fees_today:,.2f}")
    columns[1].metric("Drawdown", f"{view.drawdown:.1%}", help=f"Maximum {view.max_drawdown:.0%}")
    columns[2].metric(
        "Equity (at cost)", f"${view.equity:,.2f}" if view.equity is not None else "–"
    )


def _tables(view: DashboardView) -> None:
    st.subheader("Open positions")
    if view.positions:
        st.dataframe(
            [{"Symbol": s, "Quantity": q} for s, q in view.positions.items()], hide_index=True
        )
    else:
        st.caption("None.")
    if view.equity_curve:
        st.subheader("Net P&L today (USD, after fees)")
        st.line_chart(
            {
                "Time (ET)": [t for t, _ in view.equity_curve],
                "USD": [float(v) for _, v in view.equity_curve],
            },
            x="Time (ET)",
            y="USD",
        )
    st.subheader("Recent decisions")
    if view.decisions:
        st.dataframe(view.decisions, hide_index=True)
    else:
        st.caption("No decisions yet today.")
    if view.alerts:
        st.subheader("Alerts")
        for alert in view.alerts:
            st.text(alert)


def _kill_switch(state_dir: Path, view: DashboardView) -> None:
    st.divider()
    st.subheader("Stop trading")
    if view.kill_switch_reason is not None:
        st.caption("The kill switch is already on. Only the CLI can turn it off.")
        return
    confirmed = st.checkbox("I want to stop all new trades now", key="confirm_kill")
    if st.button("Stop trading now", type="primary", disabled=not confirmed, key="kill"):
        RiskEngine(state_store=RiskStateStore(state_dir / "risk_state.json")).trip_kill_switch(
            KILL_REASON
        )
        st.error("Kill switch is ON. No new entries; exits still run.")


def main() -> None:
    st.set_page_config(page_title="Okkar Jr Trading", layout="centered")
    st.markdown(_CSS, unsafe_allow_html=True)
    state_dir = Path(os.environ.get(STATE_DIR_ENV, "data"))
    view = build_view(
        state_dir,
        SystemClock(),
        mode="LIVE" if os.environ.get(MODE_ENV) == "LIVE" else "PAPER",
        stage=os.environ.get(STAGE_ENV, "Stage 1"),
    )
    _header(view)
    for error in view.errors:
        st.warning(error)
    _pnl(view)
    _tables(view)
    _kill_switch(state_dir, view)


main()
