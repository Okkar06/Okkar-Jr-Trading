# Porting a researched strategy

1. Use Vibe-Trading only for research or read-only/paper work. Never enable live trading there on the Tiger account used by this bot.
2. Treat its trades and reported performance as untrusted. Its commissions, daily bars, fill assumptions, and survivorship/look-ahead handling may differ.
3. Translate a simple rule into `strategies/specs/<name>.yaml`. The `name` must be lowercase letters, digits and hyphens (for example `vwap-cross`), up to 64 characters. To change an approved strategy's rules, bump its `version`; changing them under the same version removes the approval. Choose an existing indicator type, give it a unique `id`, and refer to that id in `entry` conditions. Use `universe: default` or symbols already in `config/universe.yaml`.
4. Include source metadata, timeframe, allowed regimes, explicit stop-loss and take-profit rules, and `side: long`. Do not put external results into executable conditions.
5. Example translation: “enter when the close crosses above a 5-minute VWAP, stop at 1 ATR and target 2R” becomes:

   ```yaml
   name: vwap-cross
   version: "1.0.0"
   description: "Illustrative only; independently validate."
   source:
     tool: vibe-trading
     reference: "Research note or run identifier"
     external_results: "UNTRUSTED: not used by this bot."
   timeframe: 5min
   universe: default
   allowed_regimes: [CALM_TREND]
   indicators:
     - {id: vwap, type: VWAP, params: {}}
     - {id: atr, type: ATR, params: {period: 14}}
   entry:
     - {left: close, operator: crosses_above, right: vwap}
   exit:
     stop_loss: {type: atr, value: 1}
     take_profit: {type: r_multiple, value: 2}
   side: long
   ```

6. Import with `trading-bot import-strategy path/to/vwap-cross.yaml`. Unknown schema keys, unsupported indicators, out-of-universe symbols, and disabled shorts are rejected. The status is `CANDIDATE`.
7. Provide a timestamped intraday CSV and run `trading-bot validate-strategy vwap-cross --csv bars.csv --symbol AAPL`. Review net P&L after the configured fee model, trade count, skipped-for-fees fraction, drawdown, and the complete report. Daily-bar research must be re-tested from scratch on intraday bars.
8. The baseline validator is not yet a full walk-forward/robustness/locked-holdout implementation. Do not promote based on it alone. Manual registry edits are required for `PAPER_APPROVED` and later `LIVE_APPROVED`; every spec version change resets to `CANDIDATE`.

For complex logic, implement the `Strategy` interface in `strategies/custom/`. Signals must use only the supplied history through the decision bar. Test that property explicitly before validation.
