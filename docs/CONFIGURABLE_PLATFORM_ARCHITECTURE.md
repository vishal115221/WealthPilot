# WealthPilot Configurable Platform Architecture

## Product objective

Build the platform around shared, reusable foundations so that adding an exchange, asset class, strategy, data provider, or execution mode is an adapter/configuration task rather than a rewrite of the dashboard, risk engine, or portfolio ledger.

The platform must expose independent enable/disable controls for supported capabilities. A capability being present in the codebase does not mean it is active, data-ready, paper-ready, or approved for live execution.

## 1. Capability registry and configuration

Use one central, versioned capability registry as the source of truth. Do not scatter market and strategy enablement checks across Streamlit pages or environment variables.

Each capability records:
- Stable capability ID and display name.
- Parent market, exchange, segment, asset class, and strategy identifiers where applicable.
- Implementation status: PLANNED, ADAPTER_READY, DATA_READY, RESEARCH_READY, PAPER_READY, or LIVE_READY.
- User enabled/disabled preference.
- Required provider and broker adapters.
- Required calendar/session and instrument-master support.
- Required risk model and simulator support.
- Reason and timestamp when unavailable or disabled.

Persist user preferences in the application database with schema versioning and an audit record. Defaults must be safe on a fresh install. A user toggle must never promote a capability to a higher implementation status; it only activates a capability that has already passed its readiness gates.

## 2. Independent control dimensions

Keep these controls independent:

1. Market and exchange availability.
2. Segment and instrument-universe availability.
3. Data ingestion and provider selection.
4. Scanner and strategy research.
5. Backtesting and historical replay.
6. Paper-trading eligibility.
7. Live-trading eligibility.
8. Operating mode: MANUAL, AI_ASSISTED, or AUTONOMOUS.
9. AI provider and AI feature availability.

Disabling one strategy must not disable its market data or other strategies. Disabling live trading must not disable research, backtesting, alerts, or paper trading. A portfolio-view selector is not an execution-mode selector.

## 3. Intended coverage matrix

The registry must be able to represent, independently, at least:

| Market | Exchange / segment | Strategies and products |
|---|---|---|
| India | NSE cash equities | Intraday, swing, positional |
| India | NSE index derivatives | Index futures, index options |
| India | NSE stock derivatives | Stock futures, stock options |
| India | BSE cash and derivatives | Exchange-specific supported products |
| India | MCX | Commodity futures and supported options |
| United States | NASDAQ / NYSE equities | Intraday, swing, positional |
| United States | US listed options | Options research and defined-risk strategies |

The table is the target architecture, not a claim that every row is currently implemented. Each row must remain visibly unavailable until its provider, instrument master, sessions, market data, research, simulator, risk, and tests are ready. Do not use Zerodha as a source for US market data.

## 4. Provider and instrument architecture

- Define a normalized market-data provider interface for instrument masters, historical candles, quotes, streaming ticks, timestamps, market depth, and source health.
- Keep provider adapters exchange-aware. Zerodha Kite remains the primary provider for supported Indian instruments in the current phase.
- Do not silently switch providers when a request fails. Return an explicit unavailable/error state with source and timestamp.
- Add other providers only through explicit configuration, credential validation, data-quality checks, and tests.
- Maintain a canonical instrument identity independent of broker symbols. Store exchange, segment, underlying, expiry, strike, option type, lot size, tick size, currency, timezone, and provider-specific identifiers.
- Refresh and version instrument masters. Expired contracts must not remain eligible for new trades.
- Use rate-aware batching, caching, subscription limits, reconnect handling, stale-data detection, and backpressure. Never claim a full-universe scan when some batches failed.

## 5. Strategy architecture

Each strategy is a plug-in with a common contract:
- Supported markets, segments, instruments, and timeframes.
- Required market-data fields and freshness thresholds.
- Entry, exit, invalidation, and no-trade rules.
- Signal explanation and evidence fields.
- Backtest and walk-forward implementation.
- Paper execution compatibility.
- Deterministic risk model and supported order types.
- Tests and readiness status.

Swing, intraday, futures, and options must not be implemented as one generic signal. Futures need expiry, rollover, basis, lot/tick, margin, and contract-risk handling. Options need chain/contract data, expiry, strike selection, Greeks/IV where available, liquidity checks, payoff diagrams, margin, max-loss calculation, and expiry/assignment handling. Options selling must be limited to defined-risk strategies unless a separately validated bounded-risk model explicitly supports otherwise.

## 5A. Implemented normalized strategy dispatch

The current NSE cash research strategies now have a shared, capability-governed dispatch entry point in `scanner.signal_adapters`:

- `INTRADAY` maps automated intraday scan output plus deterministic setup review into the common `StrategySignal` contract.
- `SWING` maps daily scanner output plus deterministic swing setup review into the same contract.
- `adapt_scan_result` is the common dispatcher. It checks the strategy capability and all transitive market, exchange, and segment dependencies before adapting a result.
- `list_strategy_adapters` exposes registered strategies, supported timeframe/universe, readiness, enabled state, and effective block reason for UI/API use.
- The dispatch table is explicitly registered. Unknown strategies are rejected. AI-generated proposal metadata is never executable code and cannot register itself as an adapter.

This normalizes existing scanner outputs; it does not yet replace the individual scanner implementations with one generic scanner. Signals remain research-only. Risk sizing, preview, explicit user approval, paper ledger submission, and kill-switch checks remain separate downstream gates. Only NSE cash intraday and swing are registered today.

## 6. Shared portfolio, risk, and execution services

- Use a central portfolio allocator and risk engine across enabled strategies and asset classes.
- Risk calculations must understand instrument currency, lot size, tick size, contract multiplier, fees, margin, gap risk, and maximum loss.
- Keep paper and live accounts, orders, fills, positions, balances, and audit trails isolated.
- Route all orders through a single execution gateway with broker adapters behind it.
- AI may rank and explain evidence. It may not override deterministic risk, invent missing data, change risk limits, approve orders, or bypass execution gates.
- Add an emergency kill switch at portfolio and strategy level. A live kill switch must be independent of the paper kill switch.

## 7. Live trading activation

Live trading is implemented as a separately gated capability, not a change to the global application mode or a simple environment-variable switch.

It remains OFF by default. Activation must require:
- Explicit user action in Settings and a separate confirmation step.
- Broker connection and valid session.
- Required static-IP and broker/API prerequisites.
- Instrument/segment-specific LIVE_READY status.
- Strategy-specific validation and paper-trading evidence.
- Configured capital, risk limits, order limits, and loss limits.
- Live account and paper account isolation checks.
- A visible summary of the exact broker, market, segments, strategies, and operating mode being enabled.
- An append-only audit event and an immediate way to disable live execution.

Enabling live for one segment or strategy must not enable it for every other segment. AI-assisted or autonomous live execution requires separate explicit authorization and must remain unavailable until its own safety validation is complete. No live order may be submitted merely because a user changes a display preference.

## 8. Dashboard controls

Settings must eventually provide separate controls for:
- Markets and exchanges.
- Segments and asset classes.
- Individual strategies and scanners.
- Backtesting and historical research.
- Data providers.
- Paper trading.
- Live trading and its per-market/per-strategy permissions.
- AI assistant and individual AI features.
- Operating mode and risk limits.

Every control must show current state, readiness, dependencies, and why it is unavailable. Unsupported controls must be disabled with an explanation rather than appearing active. The dashboard must display data source, last update time, freshness, and coverage gaps for market-derived results.

## 9. Delivery gates

Implement in dependency order, without turning on unfinished features:

1. Central capability registry, persistent settings, migrations, and audit events.
2. Canonical instruments, provider contracts, data-quality/freshness and exchange calendars.
3. Shared scanner orchestration and ranking with coverage/error reporting.
4. Swing and intraday research, backtesting, walk-forward validation, and paper support.
5. Futures instrument/data/risk/simulation support.
6. Options chain, payoff, Greeks/IV, defined-risk strategies, risk and simulation support.
7. Additional exchanges and US market provider adapters, each independently validated.
8. Unified portfolio allocation, notifications, AI explanations, and strategy controls.
9. Live execution gateway and staged authorization only after all relevant paper/live readiness gates pass.

Every delivery gate requires unit, integration, failure-mode, and regression tests. Existing working functionality must remain operational while new capabilities are added.

## 10. Current implementation truth

At the current baseline, WealthPilot has Zerodha-first Indian market-data paths, NSE cash-equity research, an NSE/NFO instrument catalogue, intraday and swing research/backtesting components, and a paper-trading foundation. The existing risk engine explicitly documents a narrower long-only NSE cash-equity scope. The current settings hard-code PAPER mode and reject live enablement. The dashboard's LIVE portfolio selector is read-only.

Therefore, futures/options execution, US/BSE/MCX coverage, and live order execution must not be described as ready merely because the target architecture includes them. Their readiness must be earned through the delivery gates above.


### Paper trading disable semantics

Disabling the Paper trading capability blocks new simulated BUY exposure at both the safe execution wrapper and the internal ledger execution boundary. It does not block risk-reducing SELL actions that reduce or close an existing position; this prevents a settings change from trapping open paper positions.


### Runtime market-data enforcement

The India market and NSE exchange preferences are enforced at the historical market-data facade, validated market-data service, and direct Zerodha intraday-candle service. A disabled market or exchange therefore blocks new historical/intraday fetches before a provider request is made. Risk-management and position-exit paths are deliberately not globally blocked by this data switch: disabling new market research must not trap an existing paper position or prevent a risk-reducing exit that still needs a validated quote.


### AI scanner-context enforcement

The AI service checks the AI Assistant capability before provider calls and budget reservations. Market-wide opportunity-report tasks additionally require the Opportunity Reports and Intraday capabilities; the dependency is also visible in Settings. When scanner context is requested, its context builders independently require the corresponding Swing or Intraday strategy capability, so previously stored scan results cannot bypass a disabled strategy setting.


### Capability registry schema safety

The persistent capability registry now records an explicit schema version. Existing databases are initialized without overwriting user preferences. A database marked with a newer schema is rejected rather than silently interpreted by an older application build; schema changes that require structural migration must be introduced as explicit migrations.


### Paper preview enforcement

A Paper risk preview requires Paper trading, NSE cash, and the capability for the strategy that produced the setup. A disabled capability returns a blocked preview with the reason rather than showing a misleading approval-ready state. This is separate from position monitoring and risk-reducing exits, which must remain available for existing positions.


### Transitive dependency and provider-boundary enforcement

Capability readiness is resolved recursively through every parent dependency, with cycle detection and fail-closed behaviour. The Settings view reports the effective state and blocking reason across the full dependency chain. Zerodha historical candles, quotes, LTP and instrument-token resolution enforce market, exchange and segment capability checks even when the provider is called directly with exchange-qualified symbols. NSE cash historical and intraday research facades also require the NSE cash segment explicitly.

The paper-position quote service and trailing-stop monitor intentionally remain separate from new-research capability gates. They are required to value, monitor and risk-reduce existing Paper positions, including automatic simulated stop exits.


### Strategy-aware Paper preview enforcement

Paper risk previews must identify the strategy that produced the setup. The preview service checks the corresponding strategy capability (Intraday or Swing), along with Paper trading and NSE cash-segment readiness. It does not require Swing to be enabled for an Intraday candidate, or Intraday to be enabled for a Swing candidate. The dashboard passes the actual strategy identity to the preview; the execution boundary independently checks the same strategy before recording a simulated BUY.


### Dashboard capability controls

Dashboard scan and backtest actions are disabled when their required capabilities are unavailable, while service-layer guards remain authoritative if a function is called outside the dashboard. AI chat input is disabled when the AI Assistant capability is inactive. Scanner-context checkboxes are independently disabled and ignored when their corresponding strategy capability is inactive. Read-only monitoring and risk-reducing Paper position management remain available so disabling new research or entries does not strand existing positions.


## 5B. Experiment evidence and paper-review eligibility

The Strategy Research Engine derives eligibility from structured evidence, not a caller-supplied status label. A report must identify an untouched out-of-sample holdout, provide SHA-256 fingerprints for the dataset and strategy code, specify valid holdout dates, and attest to data quality, no-lookahead review, net-of-cost evaluation, benchmark comparison, deterministic risk review, and paper-simulation compatibility.

Default conservative gates require at least 30 completed out-of-sample trades, positive net expectancy, profit factor of at least 1.2, and maximum drawdown no worse than -10%. Missing, malformed, non-finite, or failing evidence leaves the proposal in BACKTESTED and records the failed checks. Thresholds are policy defaults for review eligibility, not a prediction or guarantee of future performance.

Passing these checks changes the lifecycle only to PAPER_REVIEW_REQUIRED. A human decision is still required before SHADOW_PAPER. That label is an approval record only; it does not start a paper worker, create orders, or enable live trading. Historical retrospective splits are not an untouched holdout and cannot satisfy this gate. Evidence flags and fingerprints are attestations supplied by the research workflow; they must be backed by reproducible artifacts and independent review before any real paper rollout.


### Reproducible walk-forward evidence adapter

`scanner.experiment_evidence` now provides:
- A SHA-256 fingerprint over the supplied historical DataFrame's ordered values, index, columns and dtypes.
- A strategy fingerprint bound to the immutable proposal version and the inspected Python callable source.
- A standardized evidence record populated from actual rolling walk-forward fold output and its out-of-sample summary.
- A report wrapper that keeps research-only, execution-not-performed and live-disabled fields explicit.

The adapter deliberately labels this output `WALK_FORWARD_OUT_OF_SAMPLE`, not `UNTOUCHED_OUT_OF_SAMPLE`. It therefore cannot pass the current promotion gate, even if its metrics are attractive. Human review attestations default to false and must not be inferred from profitability. The fingerprints identify the supplied DataFrame and callable source; they do not by themselves prove provider provenance, freeze timing, full transitive dependency identity, or independent audit completion. A prospective holdout workflow and reproducible artifact storage remain required before paper-review eligibility can be granted.
