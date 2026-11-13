# WealthPilot Market and Trading-Mode Policy

## Product rule

Every supported market, segment, asset class, and strategy must be designed so it can be researched, scanned, backtested, and paper traded without requiring live-trading permission.

Live trading is a separate capability and remains disabled by default until the user explicitly approves a controlled activation after validation.

A live-disabled setting must never disable:
- Market data ingestion where a suitable provider is configured.
- Watchlists, scanners, analysis, signals, and alerts.
- Historical backtesting and replay.
- Paper orders, fills, positions, P&L, and portfolio reporting.

## Independent capability controls

The architecture must keep these controls independent:

1. Market/segment support: whether the product understands the exchange, instruments, sessions, contract specifications, and data.
2. Analysis/scanning: whether data and research engines may evaluate that segment.
3. Paper trading: whether the simulator may create and manage simulated orders and positions.
4. Live trading: whether a broker adapter may submit real orders.
5. Operating mode: manual, AI-assisted with explicit approval, or autonomous within approved risk limits.

Disabling live trading must not implicitly disable paper trading or analysis.

## Intended coverage

Build and validate paper-trading capability incrementally for:
- Indian cash equities.
- US equities.
- Indian equity and index derivatives (options and futures).
- Commodities, including MCX contracts.
- Additional exchanges and asset classes through explicit adapters and validated contract/session rules.

Do not claim a segment is supported merely because its symbol can be displayed. A segment is paper-trading ready only after its instrument master, calendar/session rules, quote validation, contract/lot/tick specifications, order lifecycle, fees, margin/payoff model where relevant, risk checks, simulator behaviour, and tests are implemented.

## Risk and authorization

- One central portfolio and risk layer governs capital across all enabled paper segments.
- Paper and live ledgers/accounts must be isolated.
- Live trading is globally disabled by default and also requires per-broker/per-segment enablement.
- No live activation by environment variable alone; activation requires an explicit, auditable user authorization flow.
- Manual live orders are still subject to hard risk, sizing, instrument, session, and order validation.
- AI-assisted and autonomous live modes remain unavailable until separately validated and explicitly approved.
- No naked/unbounded-risk options selling; strategies require deterministic payoff, margin, max-loss, and order validation before paper or live submission.

## Calendar and market-data policy

- Trading calendars and session rules are exchange- and product-specific. NSE, BSE, US equities, and MCX must not be treated as one generic weekday calendar.
- Third-party calendar libraries are offline reference data, not a live official exchange feed. Version-pin them, test known holidays, and reconcile against official exchange notices.
- Keep approved holiday and special-session overrides auditable and dated.
- Unknown or unavailable calendar data must fail closed for order eligibility; it must not silently assume a market is open.
- Special sessions need their actual announced hours; a boolean "trading day" override is not sufficient to generate valid intraday candles or orders.

## Delivery approach

Implement shared foundations once (instrument identity, calendars, normalized market data, portfolio, risk, paper ledger, audit) and add market-specific adapters and engines incrementally. Every new market/strategy must gain paper-trading tests before any live capability is considered.
