# WealthPilot

**AI-powered market intelligence and trading terminal**

WealthPilot reads market data, analyzes candles and charts, evaluates trading strategies, monitors company-wide news, generates evidence-based key levels, and manages paper/live trading through one risk-controlled execution workflow.

## Product workflow

`Market data + company news → validation → candle/chart analysis → strategy → key levels → risk → approval/mode → execution → monitoring`

## Main sections

1. **Market** — market status, symbol search, watchlist, quotes, candles and charts.
2. **AI Analyst** — multi-timeframe analysis, strategy evaluation, key levels and trade plans.
3. **News & Events** — verified company/sector events, impact mapping, alerts and position reassessment.
4. **Trading** — paper/live accounts, proposals, approvals, orders, positions, exits and P&L.
5. **Settings** — Zerodha connection, market scope, AI provider, capital, risk limits, execution environment and operating mode.

## Operating modes

- **MANUAL:** AI analyzes and recommends; the user decides and executes.
- **SEMI_AUTOMATED:** AI prepares risk-sized proposals; the user approves each new entry.
- **FULLY_AUTOMATED:** eligible trades are executed within explicit risk, exposure and symbol limits.

Operating mode is separate from execution environment. PAPER is the default. LIVE remains disabled until separately authorized and validated. Live permissions are independent for each operating mode.

## Current implementation baseline

The active refactor is based on `perf/full-universe-swing-scan-v1`. The existing application has Zerodha-first Indian market-data paths, NSE cash research, candle/chart analysis, AI providers, news ingestion, a paper-trading ledger, risk controls and a Streamlit dashboard.

**Do not assume all advertised capabilities are ready.** The current baseline has known gaps in historical candle reliability, end-to-end paper validation, news verification/impact mapping, and live broker execution. NFO futures and US market trading are not currently approved as executable capabilities. Live trading must remain disabled until its dedicated safety and broker validation gates pass.

## Simplification plan

The product boundary, feature-retirement list, architecture, operating modes, safety requirements and phased acceptance criteria are defined in:

[`docs/SIMPLIFIED_AI_TRADING_TERMINAL.md`](docs/SIMPLIFIED_AI_TRADING_TERMINAL.md)

The refactor prioritizes a five-section terminal, one shared market-analysis pipeline, one news-impact workflow, one risk engine and one execution gateway. Existing SQLite data and safety controls must be preserved during cleanup.

## Run locally

Install the pinned dependencies in `requirements.txt`, configure the local environment using `.env.example`, complete the required Zerodha authentication, and launch the existing Streamlit dashboard:

```powershell
streamlit run app/dashboard.py
```

The simplified terminal refactor is in progress; the legacy dashboard remains the current entry point until the replacement passes regression and workflow tests.

## Safety

- AI cannot override deterministic risk checks or submit unapproved semi-automated trades.
- Stale/invalid data, uncertain broker order state, or breached risk limits block new entries.
- Risk-reducing exits and position monitoring remain available when new entries are halted.
- Paper and live account state must remain isolated.
- Never commit broker credentials, access tokens, API secrets or local database files.
