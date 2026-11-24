# WealthPilot Product Completion Plan

Baseline branch: `fix/paper-trading-reliability-v1`
Baseline commit at audit: `b558081deead4a989f764fecc66e0e8180dafcc8`
Last user-reported full test run: `1,004 passed in 32.85s` (2026-11-24).

This plan is the product acceptance checklist. A module is not complete merely
because a Python module or isolated unit tests exist. Completion requires
implementation, integration, failure handling, tests, and an end-to-end
verification path. Never claim a local test result unless the user reports it
or a CI run supplies it.

## Non-negotiable operating constraints

- Indian NSE market first; Zerodha Kite Connect is the preferred market-data
  and broker integration.
- Paper trading only during this project. Live order placement remains disabled.
- F&O proposals remain PENDING until explicit user approval.
- Cash equity and F&O use one shared Paper account and one common capital pool.
- One combined portfolio equity calculation, daily loss limit, and global entry
  kill switch govern both segments.
- Risk controls are deterministic and cannot be overridden by AI.
- AI/news/scanner outputs are research-only; they cannot approve or execute.
- Missing, stale, contradictory, or unverified data must fail closed for trade
  eligibility, while remaining visible for research diagnostics.
- Existing Paper account capital, positions, orders, and history must never be
  reset by feature work or migrations.

## Current verified baseline

- User-reported complete test suite: 1,004 passed in 32.85 seconds.
- Recent shared-capital and combined daily-loss changes passed the user's
  focused 26-test run and the full suite.
- The current dashboard is a Streamlit application with Dashboard, Markets &
  Opportunities, Stock Scanner, F&O Scanner, F&O Approval Inbox, Portfolio,
  Orders & Trades, Trade Approval Inbox, AI Assistant, AI Strategies, Risk
  Management, Backtesting & Analytics, and Settings pages.
- The repository contains an OHLCV Market Analyst and optional visual chart
  analysis service.
- The repository contains Zerodha historical market-data provider support and
  full-market scan job infrastructure.
- The AI gateway is research-only, budget-gated, and has Gemini-primary /
  Ollama-fallback provider adapters.
- The repository tree at the baseline contains no dedicated `news_intelligence`
  package and the dashboard navigation has no News Intelligence page.
- Existing strategy-to-proposal code explicitly documents that scanner
  candidates are not eligible for the approval inbox until central risk sizing
  is implemented. Do not describe the entire scanner-to-approval path as
  complete without auditing and verifying this gate.
- The dashboard operating-mode selector currently exposes MANUAL and
  SEMI_AUTOMATED; FULLY_AUTOMATED is locked. Live trading is disabled.

## Completion phases and acceptance criteria

### Phase 1 — Shared-account and portfolio safety audit

- [ ] Audit cash and derivative ledger accounting together.
- [ ] Prove cash buy/sell cash flows, fees, realized P&L, and marked equity.
- [ ] Prove long-option premium debit, market valuation, fees, and exit P&L.
- [ ] Prove futures margin reservation/release and variation P&L.
- [ ] Prove proposal reservations cannot be duplicated by retries or execution.
- [ ] Prove rejection, expiry, cancellation, and failed execution release
      reservations exactly once.
- [ ] Prove daily baseline and daily P&L include both cash and F&O.
- [ ] Prove global kill switch blocks all new entries in both segments.
- [ ] Prove risk-reducing exits remain possible while entries are halted.
- [ ] Prove stale/missing marks fail closed and cannot create an eligible proposal.
- [ ] Prove migrations preserve existing account state and are additive.
- [ ] Run targeted tests, then full suite; add regression tests for each defect.

Exit gate: one shared account, one capital pool, one portfolio risk state, no
double counting, and all risk-reducing exits remain available.

### Phase 2 — News Intelligence (currently absent as a dedicated product module)

- [ ] Define normalized article/event schema with publisher, source URL,
      published/updated timestamps, ingestion timestamp, language, entities,
      source type, and verification status.
- [ ] Add pluggable news-source adapters. Prefer primary sources for NSE/BSE
      corporate announcements, company investor relations, RBI/SEBI/government
      releases, and reputable licensed news feeds. Do not scrape restricted
      sources or invent source coverage.
- [ ] Add polling, retries, source health, rate limits, and stale-feed reporting.
- [ ] Deduplicate by canonical URL and content fingerprint; group follow-up
      coverage of the same event.
- [ ] Resolve company names, tickers, subsidiaries, sectors, and affected peers
      with auditable entity mappings.
- [ ] Classify event types: earnings, guidance, orders/contracts, M&A,
      management, regulation, litigation, fundraising, dividends, macro,
      monetary policy, commodities, geopolitics, and sector events.
- [ ] Distinguish primary/confirmed announcements from secondary reporting,
      rumours, opinions, and unverified claims.
- [ ] Add AI impact analysis with a strict structured schema: direction,
      magnitude, horizon/duration, confidence, affected entities, evidence,
      counter-evidence, uncertainty, and whether the move may already be priced in.
- [ ] Keep source facts separate from AI inference; cite article IDs/URLs for
      every material conclusion.
- [ ] Track predicted impact against actual post-event price/volume reaction
      over defined horizons; do not label sentiment as predictive accuracy.
- [ ] Add News Intelligence dashboard with feed, event detail, filters,
      affected stocks/sectors, source status, and impact history.
- [ ] Feed verified news context into Market Analyst and proposal research;
      news alone must never authorize a trade.
- [ ] Add fixture-based tests; network access must be injectable and tests must
      not depend on live RSS/API availability.

Exit gate: reproducible ingestion, source provenance, deduplication, auditable
impact analysis, dashboard visibility, and measurable post-event evaluation.

### Phase 3 — Market data and market-wide discovery

- [ ] Audit Zerodha instruments, quotes, historical candles, streaming, pacing,
      retries, freshness, and session boundaries.
- [ ] Confirm no silent Yahoo Finance fallback in the NSE production path.
- [ ] Verify complete eligible-universe coverage and report skipped symbols,
      failed fetches, and coverage percentage.
- [ ] Verify Intraday and Swing scans are separate and session-aware.
- [ ] Verify candidate grouping, ranking, strategy attribution, and stale-data
      exclusion.
- [ ] Add repeatable scheduled scans, job recovery, and worker health.
- [ ] Add benchmark/sector context and market breadth/regime reporting.

Exit gate: scan coverage is measurable, reproducible, and never hides missing
or stale market data.

### Phase 4 — Unified AI Market Analyst

- [ ] Validate deterministic OHLCV analysis on historical and live-session data.
- [ ] Validate chart generation and visual analysis against the same candle
      snapshot and timestamp.
- [ ] Combine news, OHLCV, visual chart, sector, and market-regime context.
- [ ] Detect conflicting evidence and return NO_TRADE / INSUFFICIENT_DATA when
      evidence is weak or contradictory.
- [ ] Keep source evidence, deterministic findings, and AI interpretation
      distinguishable.
- [ ] Track analysis outcomes and calibration; confidence must not be treated
      as a probability unless empirically calibrated.

Exit gate: one explainable research result with evidence, uncertainty, and no
execution authority.

### Phase 5 — F&O research and approval workflow

- [ ] Audit universe/contract selection, expiry, strike, lot size, liquidity,
      quote freshness, and option/futures risk calculations.
- [ ] Verify complete F&O scan coverage and explain excluded contracts.
- [ ] Verify proposal sizing against the shared Paper account and combined risk.
- [ ] Verify PENDING -> explicit approve/reject state transitions.
- [ ] Verify approval cannot bypass kill switch, stale data, limits, or
      reservations.
- [ ] Verify approved paper execution and reconciliation exactly once.
- [ ] Verify exits, square-off, and failure recovery.

Exit gate: research -> PENDING -> explicit approval -> Paper execution ->
monitoring -> risk-reducing exit, with no live broker order path.

### Phase 6 — Reliable orchestration and operating modes

- [ ] Connect scheduled market-data refresh, cash/F&O scans, news ingestion,
      analysis, proposal generation, and notifications.
- [ ] Add process locks, idempotency, restart recovery, backoff, and health
      reporting for every worker.
- [ ] Verify MANUAL and SEMI_AUTOMATED behavior end-to-end.
- [ ] Keep FULLY_AUTOMATED locked until separately approved after extensive
      paper validation; never enable it implicitly.
- [ ] Keep live execution disabled.

Exit gate: unattended research and paper monitoring can run safely, while
execution authorization remains explicit and constrained.

### Phase 7 — Portfolio, strategy research, and performance

- [ ] Unified cash/F&O portfolio and daily P&L.
- [ ] Fees, realized/unrealized P&L, margin, exposure, and audit trail.
- [ ] Strategy-level win rate, profit factor, drawdown, expectancy, and
      sample-size context.
- [ ] Backtesting with realistic costs, slippage, liquidity, survivorship and
      look-ahead controls.
- [ ] Paper forward-testing and prediction/outcome reporting.
- [ ] News impact outcome evaluation.

Exit gate: performance reports are reproducible and disclose assumptions and
limitations.

### Phase 8 — Dashboard and product integration

- [ ] Integrate News Intelligence and unified Market Analyst.
- [ ] Show scan coverage, data freshness, source health, and worker health.
- [ ] Complete proposal/approval/portfolio/risk workflows in the dashboard.
- [ ] Ensure every displayed action is wired to a real backend operation.
- [ ] Add empty, loading, partial-data, and error states.
- [ ] Verify settings and operating modes cannot imply live execution is enabled.

Exit gate: user can operate and audit the complete supported workflow from the
dashboard without running ad hoc scripts for normal operation.

### Phase 9 — End-to-end paper validation and release

- [ ] Run historical replay and simulated market-session tests.
- [ ] Run multi-session paper forward tests across cash and derivatives.
- [ ] Exercise provider outages, stale quotes, missing candles, worker crashes,
      restarts, duplicate jobs, and database contention.
- [ ] Reconcile every proposal, reservation, order, trade, position, fee, and
      portfolio balance.
- [ ] Run full regression suite and record exact result.
- [ ] Document setup, configuration, operational runbook, known limitations,
      rollback, and emergency stop.
- [ ] Keep live trading disabled; any future live-trading project requires a
      separate risk, security, and operational approval.

## Working rules

1. Work in small, reviewable commits on the current feature branch.
2. Inspect the actual current code before changing it; never infer implementation
   from a module name or old handover.
3. Add regression tests with each behavioral change.
4. Never claim local tests were run unless their output is available.
5. Do not mutate the user's local database or ask them to reset it.
6. Do not activate F&O entries or live execution as part of development.
7. Update this plan as phases are verified; distinguish implemented, tested,
   integrated, and operational states.
