# WealthPilot — Simplified AI Trading Terminal

**Status:** Target product scope for the refactor branch  
**Base:** `perf/full-universe-swing-scan-v1`  
**Product rule:** One lightweight application, one market-analysis pipeline, one risk engine, and one execution gateway.

## 1. Product definition

WealthPilot is an AI-powered market intelligence and trading terminal. Its only jobs are to:

1. Read reliable live and historical market data.
2. Analyze OHLCV candles and charts across relevant timeframes.
3. Apply a small, tested set of trading strategies.
4. Monitor company, sector, regulatory, macro and market-moving news.
5. Translate verified market evidence into actionable key levels and trade plans.
6. Size, approve, execute and monitor paper or live trades under deterministic risk controls.

It is not a general-purpose investment platform, analytics suite, strategy-research workbench, or collection of independent scanners.

## 2. Main user interface

Keep five primary sections only:

| Section | Responsibility |
|---|---|
| **Market** | Market status, symbol search, watchlist, live quotes, candles and charts |
| **AI Analyst** | Multi-timeframe technical analysis, strategy selection, key levels and trade plans |
| **News & Events** | Company/sector news, verification, impact mapping, alerts and event-driven reassessment |
| **Trading** | Paper/live account, proposals, approvals, orders, positions, stops, exits and P&L |
| **Settings** | Broker/data connection, market scope, AI provider, capital, risk limits, trading environment and operating mode |

Do not create separate navigation destinations for cash scanner, F&O scanner, F&O inbox, strategy lab, analytics, leaderboard, experiment manager, or risk dashboard. Those capabilities belong inside the five workflows where they are needed.

## 3. Three operating modes

The operating mode is independent of the execution environment.

### MANUAL
- AI reads and analyzes the market, news, candles and charts.
- AI produces key levels, setups, risk/reward and invalidation conditions.
- The user decides whether to create and execute an order.
- No autonomous entry or exit decision is allowed; deterministic protective exits remain active for open positions.

### SEMI_AUTOMATED
- AI and deterministic strategies find and rank opportunities.
- The system creates a risk-sized proposal.
- The user explicitly approves or rejects each new entry.
- Execution revalidates current data, price, exposure, available capital and risk limits.

### FULLY_AUTOMATED
- The system can select and execute eligible strategies without per-trade approval.
- It must operate only inside explicitly configured symbols/segments, capital allocation, per-trade risk, daily loss, open-position and order limits.
- Any stale data, unresolved news, broker-session failure, risk breach or uncertain order state blocks new entries.
- The global kill switch always overrides automation.

All three operating modes must be supported in PAPER. LIVE is a separate execution environment with separate credentials, account state, permissions and audit trail. LIVE starts disabled and requires a deliberate, separately confirmed activation. MANUAL, SEMI_AUTOMATED and FULLY_AUTOMATED live permissions must be separately gated; selecting an operating mode must never silently enable live orders.

## 4. Unified analysis pipeline

Use one pipeline:

`Market data + company news → data validation → candle/chart analysis → strategy evaluation → key levels → risk preview → selected operating mode → execution → monitoring`

### Market data
- Zerodha Kite is the primary broker/data adapter for supported Indian instruments.
- Use streaming quotes where appropriate and historical candles for analysis.
- Cache candles locally and update incrementally; avoid repeatedly downloading the same history.
- Display provider, exchange timestamp, freshness and coverage.
- Do not silently substitute a different provider or present incomplete data as a complete scan.
- Add US market support only through a separately configured and validated provider; Zerodha must not be treated as a US data source.

### Candle and chart intelligence
- Deterministic OHLCV analysis is the source of measurable facts.
- Chart generation and optional visual AI interpretation add a second view; neither may override validated OHLCV facts.
- Analyze relevant timeframes together (for example, daily/4-hour/1-hour for swing and 15-minute/5-minute for intraday).
- Detect confirmed swing highs/lows, trend structure, ranges, breakouts, failed breakouts, gaps, volume expansion and volatility.
- Clearly distinguish a closed candle from a still-forming candle.

### Strategy engine
Start with a small, maintainable set:
- Trend continuation / pullback.
- Breakout and retest.
- Momentum.
- Reversal only when confirmed by structure and risk/reward.

Strategies must have deterministic entry, invalidation, stop, target and no-trade rules. AI may select, compare and explain these strategies, but may not invent executable strategy code or bypass the strategy contract. Remove duplicate/experimental strategies from the active user workflow; retain research code only if it is used to validate the production strategies.

## 5. Key-level generation

Key levels must be calculated from validated market data first, then interpreted by AI.

Each analysis should provide:
- Nearest confirmed support and resistance.
- Higher-timeframe support/resistance zones.
- Previous day/week high and low where applicable.
- Opening range and VWAP where the data supports them.
- Breakout trigger and retest zone.
- Entry zone, stop/invalidation, targets and risk/reward.
- Level source, timeframe, timestamp and confidence/evidence.
- Conditions that invalidate the plan.

Do not create precise levels from a screenshot alone if price/time/scale cannot be verified. Do not fabricate missing levels. Return **NO TRADE / INSUFFICIENT DATA** when evidence is inadequate.

## 6. Proactive company-wide news intelligence

News monitoring is a core service, not a separate research product.

Monitor supported sources for:
- Exchange/company filings and official announcements.
- Earnings, guidance, management commentary and corporate actions.
- Orders, contracts, acquisitions, partnerships and litigation.
- Regulatory, legal and policy decisions.
- Sector peers, suppliers, customers and competitors.
- Relevant macroeconomic and geopolitical events.

For each event:
1. Store the original source, publication time, collection time and verification state.
2. Resolve affected companies and instruments using auditable issuer/symbol mapping.
3. Identify direct, competitor, supplier, customer and sector relationships only when supported by evidence.
4. Classify likely direction (positive, negative, mixed, uncertain), time horizon and materiality.
5. Check current price/volume and recent market reaction; mark priced-in status UNKNOWN when it cannot be measured.
6. Re-run technical analysis and key-level checks for affected symbols.
7. Send an alert and, only if all gates pass, create a trade proposal.
8. Reassess existing positions for adverse events and protective action.

Unverified headlines are leads, not facts. News sentiment alone cannot trigger an order. Event impact and confidence must be explainable and traceable to sources.

## 7. Unified trading and safety

Use one order lifecycle and one risk engine for supported instruments.

- Keep PAPER and LIVE accounts, orders, fills, positions, cash and audit trails isolated.
- Keep cash and enabled derivative exposure in one portfolio risk view per environment.
- Enforce position sizing, per-trade risk, daily loss, concentration, liquidity, spread, slippage, exposure and session checks.
- Validate fresh executable quotes immediately before order submission.
- Use idempotent order submission and explicit handling for timeout/unknown broker order state; reconcile before retrying.
- Maintain independent PAPER and LIVE kill switches, plus a global new-entry halt.
- Continue risk-reducing exits and position monitoring when new entries are halted.
- AI never receives authority to change risk limits, fabricate fills, approve a semi-automated trade, or bypass execution controls.
- Live trading is not considered ready until broker-specific order lifecycle, failure recovery, static-IP/API prerequisites where applicable, and paper-to-live authorization tests pass.

The existing long-option-only NFO paper capability may be retained behind its own readiness gate. Futures, short options and any other instrument type remain disabled until their margin, payoff, liquidity, expiry and order lifecycle are validated.

## 8. What to simplify or retire

### Remove from the primary product
- Separate scanner pages and duplicate scan controls.
- Separate strategy lab and experiment-management workflows.
- Market leaderboard as a standalone feature.
- Duplicate analytics/backtesting dashboards.
- Separate F&O scanner and approval navigation; integrate supported contracts into Market/AI Analyst/Trading.
- Standalone portfolio strategy comparison and capital-allocation planning screens.
- Telegram-specific workflow as a required execution dependency.
- Multiple overlapping workers that independently fetch or analyze the same data.
- Unused provider adapters, redundant settings, unused dependencies and stale documentation.

### Keep as internal foundations, not user-facing features
- Instrument master and exchange calendar.
- Market-data quality, timestamp and freshness validation.
- Candle cache and provider adapter.
- Strategy validation and backtesting needed to prove active strategies.
- News source provenance and issuer mapping.
- Shared risk engine, order state machine, paper ledger, live ledger isolation, kill switches and audit logs.
- Position monitoring, square-off and reservation/order reconciliation.
- Tests for all retained behavior.

Do not delete a module just because it has a separate package. First prove it has no active imports, database responsibilities, migration obligations or tests protecting retained behavior. Preserve existing user data and SQLite databases; use explicit migrations.

## 9. Lightweight implementation principles

- Keep the existing Python + Streamlit application initially; do not introduce microservices or a new frontend framework.
- Use a small number of long-lived workers: market data, news, and trade/position monitoring. Reuse the same services from the dashboard and workers.
- Keep SQLite for local state with explicit schema migrations and backups.
- Cache historical candles and reuse quote snapshots with strict freshness limits.
- Use bounded concurrency, batched provider calls, incremental updates and backpressure.
- Make AI calls only after deterministic filtering; batch candidates and cap chart/image context.
- Keep one primary AI provider configuration (Gemini as preferred provider); local Ollama can remain an optional fallback, not a mandatory second orchestration layer.
- Trim dependencies only after import and test analysis. Keep separate development/test dependencies out of the runtime install where practical.

## 10. Delivery plan and acceptance gates

### Phase 1 — Simplify the interface and runtime
- Create the five-section terminal.
- Consolidate mode/environment controls.
- Remove duplicate navigation and redundant dashboard workflows.
- Establish the minimal worker set and one shared service layer.
- Inventory and remove only proven-unused modules/dependencies.

### Phase 2 — Make analysis reliable
- Fix Zerodha quote and historical candle reliability.
- Add persistent candle caching and incremental updates.
- Consolidate candle, chart and multi-timeframe analysis.
- Consolidate strategy selection and deterministic key-level generation.
- Show data quality and NO TRADE states clearly.

### Phase 3 — Make news proactive
- Prioritize official company/exchange/regulatory feeds.
- Improve issuer, peer, supplier and sector mapping.
- Add verification, materiality, market reaction and priced-in assessment.
- Re-evaluate affected watchlist/open-position symbols on relevant events.

### Phase 4 — Unified paper trading
- Validate manual, semi-automated and fully automated PAPER modes.
- Validate cash and explicitly supported derivatives through one risk/execution pipeline.
- Test entries, exits, fees, slippage, partial fills, rejected orders, duplicate requests, restarts and reconciliation.
- Run supervised forward paper testing before unattended use.

### Phase 5 — Controlled live trading
- Implement and validate the LIVE broker adapter and separate ledger.
- Add explicit live authorization, per-mode permissions and broker/order safeguards.
- Start with MANUAL live execution; expand to SEMI_AUTOMATED and FULLY_AUTOMATED only after separate evidence and approval.
- Never activate live trading merely because the UI mode changes.

### Definition of done
WealthPilot is simplified only when the five-section UI is the normal workflow, duplicate paths are retired, runtime dependencies and workers are reduced, all retained tests pass, existing data is preserved, and the end-to-end paper lifecycle works. Live readiness is a separate release gate.
