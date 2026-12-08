# Graph Report - Okkar-Jr-Trading  (2026-12-08)

## Corpus Check
- Corpus is ~9,988 words - fits in a single context window. You may not need a graph.

## Summary
- 378 nodes · 717 edges · 23 communities (9 shown, 14 thin omitted)
- Extraction: 91% EXTRACTED · 9% INFERRED · 0% AMBIGUOUS · INFERRED: 65 edges (avg confidence: 0.87)
- Token cost: 67,138 input · 0 output

## Community Hubs (Navigation)
- Backtest & Execution Tests
- CLI & Strategy Intake
- Architecture & Safety Docs
- Strategy Specs & AI Client
- Market Calendar & Core Risk
- Opening Range Breakout Spec
- Data & Broker Interfaces
- VWAP Pullback Spec
- Stage Promotion Config
- Tiger Broker Adapter
- SQLite Bar Storage
- Regime Classifier
- Telegram Notifier
- Tiger Data Source
- Dashboard & EOD Review Docs
- Universe Config
- Strategy Registry
- Project Package

## God Nodes (most connected - your core abstractions)
1. `FeeModel` - 25 edges
2. `run_backtest()` - 22 edges
3. `PaperBroker` - 22 edges
4. `TradeExecutor` - 19 edges
5. `main()` - 18 edges
6. `RiskEngine` - 17 edges
7. `load_yaml()` - 14 edges
8. `StrategySpec` - 14 edges
9. `flatten_due()` - 12 edges
10. `load_spec()` - 12 edges

## Surprising Connections (you probably didn't know these)
- `Backtests Never Auto-Promote` --semantically_similar_to--> `Manual Stage/Strategy Promotion and Funds Movement`  [INFERRED] [semantically similar]
  docs/PLAN.md → ARCHITECTURE.md
- `News Check LLM Prompt` --semantically_similar_to--> `Untrusted External Results`  [INFERRED] [semantically similar]
  trading_bot/ai/prompts/news_check.txt → docs/PORTING_GUIDE.md
- `test_spec_rejects_unknown_key_indicator_universe_and_disabled_short()` --uses--> `StrategySpec`  [INFERRED]
  tests/test_strategies_stages.py → trading_bot/strategies/spec_engine.py
- `test_yaml_and_python_signals_only_use_provided_history()` --uses--> `StrategySpec`  [INFERRED]
  tests/test_strategies_stages.py → trading_bot/strategies/spec_engine.py
- `test_promotion_fails_missing_criteria_and_blocks_funds_in_drawdown()` --calls--> `promotion_report()`  [EXTRACTED]
  tests/test_strategies_stages.py → trading_bot/stages/promotion.py

## Import Cycles
- None detected.

## Hyperedges (group relationships)
- **Fail-Closed Order Safety Gates** — architecture_premarket_news_check, architecture_risk_engine, readme_short_selling_guard, architecture_live_mode_double_confirmation, docs_plan_fail_safe_principle [INFERRED 0.85]
- **Strategy Import-Validate-Promote Pipeline** — docs_porting_guide_strategy_spec_schema, readme_trading_bot_cli, readme_baseline_validator, readme_strategy_lifecycle, readme_strategy_registry [INFERRED 0.85]
- **Fee-Net Simulation Shared by Paper and Backtest** — readme_feemodel, readme_paperbroker, readme_baseline_validator, architecture_paper_fill_simulation [EXTRACTED 1.00]

## Communities (23 total, 14 thin omitted)

### Community 0 - "Backtest & Execution Tests"
Cohesion: 0.07
Nodes (21): bar(), spec(), test_backtest_blocks_last_entry_window_and_flattens_intraday(), test_executor_flattens_and_alerts_after_failed_close(), test_executor_never_submits_when_risk_or_regime_blocks_order(), test_trailing_stop_only_moves_in_profitable_direction_and_partial_close_is_safe(), test_paper_broker_long_round_trip_is_net_of_fees(), test_whole_share_broker_rejects_fractional_and_short() (+13 more)

### Community 1 - "CLI & Strategy Intake"
Cohesion: 0.09
Nodes (19): test_live_requires_both_guards(), test_locked_holdout_cannot_be_used_twice(), test_paper_and_live_strategy_approval_threshold(), test_strategy_version_change_resets_status(), load_yaml(), Settings, CSVDataSource, eligible_strategies() (+11 more)

### Community 2 - "Architecture & Safety Docs"
Cohesion: 0.06
Nodes (33): Data Source Interface (CSV / Tiger), Exits: Stops, Targets, Trailing Stops, EOD Flatten, First-Draft Gaps (scheduler, walk-forward, Tiger SDK), Market Regimes (CRASH / JUMPY / CALM_TREND), Next-Bar-Open Paper Fill Simulation, Risk Engine, Signal-to-Order Flow, SQLite Bar Storage (+25 more)

### Community 3 - "Strategy Specs & AI Client"
Cohesion: 0.08
Nodes (11): base_spec(), test_deposits_are_separate_from_trading_pnl(), test_invalid_llm_response_fails_safe_to_skip(), test_promotion_fails_missing_criteria_and_blocks_funds_in_drawdown(), test_spec_rejects_unknown_key_indicator_universe_and_disabled_short(), test_yaml_and_python_signals_only_use_provided_history(), LLMClient, NewsDecision (+3 more)

### Community 4 - "Market Calendar & Core Risk"
Cohesion: 0.16
Nodes (20): assess(), test_daily_loss_and_kill_switch_halt_new_trades(), test_entry_windows_and_session_calendar(), test_fractional_sizing_and_whole_share_zero_fallback(), test_oversized_order_and_fee_hurdle_are_rejected(), test_short_orders_are_disabled_and_live_gates_are_independent(), trading_time(), _easter() (+12 more)

### Community 5 - "Opening Range Breakout Spec"
Cohesion: 0.06
Nodes (30): allowed_regimes, description, entry, left, operator, right, exit, stop_loss (+22 more)

### Community 6 - "Data & Broker Interfaces"
Cohesion: 0.09
Nodes (10): DataSource, BrokerInterface, Strategy, Condition, Exit, ExitRule, Indicator, _operand() (+2 more)

### Community 7 - "VWAP Pullback Spec"
Cohesion: 0.07
Nodes (26): allowed_regimes, description, entry, left, operator, right, exit, stop_loss (+18 more)

### Community 8 - "Stage Promotion Config"
Cohesion: 0.14
Nodes (13): later_live_steps, promotion, live_paper_tolerance_pct, max_drawdown_pct, min_trades, min_trading_days, recent_loss_days, shorts_paper_stage_passed (+5 more)

## Knowledge Gaps
- **13 isolated node(s):** `okkar-jr-trading`, `SQLite Bar Storage`, `Exits: Stops, Targets, Trailing Stops, EOD Flatten`, `.env Secrets and Safety Defaults`, `Universe Config (universe.yaml)` (+8 more)
  These have ≤1 connection - possible missing edges or undocumented components. (Counts symbols only; 139 node(s) total have ≤1 connection when file, concept and rationale nodes are included.)
- **14 thin communities (<3 nodes) omitted from report** — run `graphify query` to explore isolated nodes.

## Suggested Questions
_Questions this graph is uniquely positioned to answer:_

- **Why does `FeeModel` connect `Backtest & Execution Tests` to `CLI & Strategy Intake`, `Market Calendar & Core Risk`?**
  _High betweenness centrality (0.048) - this node is a cross-community bridge._
- **Are the 4 inferred relationships involving `FeeModel` (e.g. with `run_backtest()` and `TradeExecutor`) actually correct?**
  _`FeeModel` has 4 INFERRED edges - model-reasoned connections that need verification._
- **What connects `okkar-jr-trading`, `SQLite Bar Storage`, `Exits: Stops, Targets, Trailing Stops, EOD Flatten` to the rest of the system?**
  _13 weakly-connected nodes found - possible documentation gaps or missing edges._
- **Should `Backtest & Execution Tests` be split into smaller, more focused modules?**
  _Cohesion score 0.07236544549977386 - nodes in this community are weakly interconnected._
- **Why does `run_backtest()` connect `Backtest & Execution Tests` to `CLI & Strategy Intake`, `Market Calendar & Core Risk`?**
  _High betweenness centrality (0.031) - this node is a cross-community bridge._
- **Are the 4 inferred relationships involving `run_backtest()` (e.g. with `FeeModel` and `.order_fee()`) actually correct?**
  _`run_backtest()` has 4 INFERRED edges - model-reasoned connections that need verification._
- **Should `CLI & Strategy Intake` be split into smaller, more focused modules?**
  _Cohesion score 0.09438775510204081 - nodes in this community are weakly interconnected._