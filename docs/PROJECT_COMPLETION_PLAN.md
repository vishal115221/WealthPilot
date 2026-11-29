# WealthPilot Product Completion Plan

Baseline branch: `fix/paper-trading-reliability-v1`
Baseline commit at audit: `b558081deead4a989f764fecc66e0e8180dafcc8`
Last user-reported full test run before the current integrated batch: `1,108 passed in 50.48s` (2026-11-29). GitHub Actions then passed `1,115 passed in 41.72s` on commit `a2bf32d`; three further regression tests (fraud-prevention false positives, fraud allegations and HTML feed-summary cleanup) were added afterward and are awaiting a fresh full-suite run.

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

- User-reported complete test suite before the latest integrated changes: 1,108 passed in 50.48 seconds.
- GitHub Actions complete regression suite on the integrated news/issuer-mapping batch: 1,115 passed in 41.72 seconds; the latest two-test classifier refinement is pending a new CI run.
- Recent shared-capital and combined daily-loss changes passed the user's
  focused 26-test run and the full suite.
- The current feature branch dashboard is a Streamlit application with Dashboard, Markets &
  Opportunities, Stock Scanner, F&O Scanner, F&O Approval Inbox, Portfolio,
  Orders & Trades, Trade Approval Inbox, Manual Paper Trade, News Intelligence,
  AI Assistant, AI Strategies, Risk Management, Backtesting & Analytics, and Settings pages.
- The repository contains an OHLCV Market Analyst and optional visual chart
  analysis service.
- The repository contains Zerodha historical market-data provider support and
  full-market scan job infrastructure.
- The AI gateway is research-only, budget-gated, and has Gemini-primary /
  Ollama-fallback provider adapters.
- The current feature branch now contains a dedicated `news_intelligence`
  package, an additive event-category schema, exact issuer mapping from the
  Zerodha NSE cash instrument master, a News Intelligence dashboard page, and
  news context in AI Assistant research. This is a functional foundation, not
  the full event-impact/outcome system described in Phase 2.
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

### Phase 2 — News Intelligence

- [x] Add a normalized RSS/Atom event schema with publisher, URL, published
      timestamp, collection timestamp, matched symbols, sentiment, impact and
      verification status. Language, updated timestamps and source-type
      metadata remain outstanding.
- [x] Add configurable RSS/Atom adapters for the explicitly configured SEBI
      and RBI primary feeds. NSE/BSE corporate announcements, company IR and
      licensed secondary feeds are not yet connected.
- [~] Add opt-in polling and worker supervision. Per-feed health history,
      in-cycle retries, rate-limit policy and stale-feed reporting remain.
- [~] Deduplicate by canonical URL and refresh duplicate records. Content
      fingerprints and follow-up event grouping remain.
- [x] Resolve exact NSE ticker/company-name matches from the active Zerodha
      NSE cash instrument master, with explicit aliases and no fuzzy inference.
      Subsidiaries, sectors and affected peers remain.
- [~] Add deterministic event categories for financial distress, legal/
      litigation, market operations, macro policy, sector development,
      regulation, corporate actions, earnings, contracts/orders and management.
      Commodities, geopolitics and broader multi-source event classification
      remain.
- [ ] Distinguish independently confirmed primary announcements from
      secondary reporting, rumours, opinions and unverified claims. Current
      feed records remain UNVERIFIED_FEED.
- [ ] Add structured AI impact analysis for direction, magnitude, duration,
      confidence, affected entities, evidence, counter-evidence and priced-in
      uncertainty.
- [x] Keep feed facts and deterministic labels separate from AI inference;
      preserve source URL, publisher, timestamp and verification status.
- [ ] Track predicted impact against actual post-event price/volume reaction.
- [~] Add News Intelligence dashboard with one-shot collection, publisher/
      category filters, mapped/unmapped visibility and verification status.
      Event detail, sector views and impact history remain.
- [~] Feed exact-symbol news context and category labels into AI Assistant
      research. Direct Market Analyst and proposal-level integration remains.
- [x] Add fixture-based tests with injectable network fetchers; live feeds are
      used only in explicit one-shot operational checks.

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
- [x] Add budget-gated AI review of every deterministic cash candidate in
      batches of 25, with explicit full/partial coverage and a global shortlist
      synthesis from the strongest deterministic leaders. AI does not alter
      deterministic scores or grant approval authority.
- [ ] Add repeatable scheduled scans, job recovery, and worker health.
- [ ] Add benchmark/sector context and market breadth/regime reporting.

Exit gate: scan coverage is measurable, reproducible, and never hides missing
or stale market data.

### Phase 4 — Unified AI Market Analyst

- [ ] Validate deterministic OHLCV analysis on historical and live-session data.
- [ ] Validate chart generation and visual analysis against the same candle
      snapshot and timestamp.
- [~] Combine news, OHLCV, visual chart, sector, and market-regime context.
      News categories and exact-symbol events are available in AI Assistant
      context; direct unified Market Analyst/proposal integration remains.
- [x] Add batch AI review of all deterministic cash candidates and all
      qualified F&O option contracts, with budget-aware partial coverage and
      explicit non-execution semantics.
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

- [x] Add budget-gated AI review of every qualified option contract in batches
      of 25, with a global shortlist and explicit partial-coverage status.
      Underlying-only directional setups are not treated as qualified option
      contracts; futures remain research-only and non-executable.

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

- [~] Integrate the News Intelligence dashboard and AI Assistant context.
      Unified Market Analyst integration remains.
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

1. Batch related work into integrated deliverables with reviewable commits;
   validate at subsystem and end-to-end boundaries rather than stopping after
   every isolated change.
2. Inspect the actual current code before changing it; never infer implementation
   from a module name or old handover.
3. Add regression tests with each behavioral change.
4. Never claim local tests were run unless their output is available.
5. Do not mutate the user's local database or ask them to reset it.
6. Do not activate F&O entries or live execution as part of development.
7. Update this plan as phases are verified; distinguish implemented, tested,
   integrated, and operational states.
