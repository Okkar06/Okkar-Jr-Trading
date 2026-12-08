---
name: ui
description: Use when building or changing anything a person reads or interacts with - the Streamlit dashboard, CLI output, Telegram messages, end-of-day reports, promotion reports. Covers content, behavior, states and accessibility.
---

# UI rules

## What the user must see at a glance
- Mode (PAPER or LIVE) and current stage, always visible. LIVE has an
  unmistakable treatment that is never used for anything else.
- Bot status (running / stopped / kill switch active) and data freshness
  (last update in ET). Stale data is shown explicitly, not hidden.
- Today's net P&L after fees, fees paid today, daily loss limit usage,
  drawdown vs max drawdown, open positions, recent decisions with reasons
  (including trades skipped for fees and LLM SKIPs), active alerts.

## Behavior
- Read-only by default. The ONLY action control is the kill switch
  ("Stop trading now"), with a confirmation step built into the page.
- No controls that place orders, change risk limits, enable live trading,
  enable shorts, change stages or promote strategies.

## States and copy
- Design empty, loading, error and stale states. Errors say what happened
  and what to do next, in plain words.
- Sentence case, plain verbs, actions named by outcome. Every number shows
  units and whether it is net of fees. Times shown in ET.

## Accessibility and devices
- Never rely on color alone: pair gain/loss color with +/- signs.
- Sufficient contrast, visible keyboard focus. Works well on a phone,
  since the user checks it during market hours.

## CLI and messages
- CLI: readable tables, meaningful exit codes, a --json option for scripts.
- Telegram: short structured messages prefixed [PAPER] or [LIVE].
