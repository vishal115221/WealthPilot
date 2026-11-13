# WealthPilot Instrument Master Foundation

## Purpose

The Instrument Master is the provider-independent source of identity and
contract metadata for every instrument WealthPilot may analyse or simulate.

It separates WealthPilot's stable `instrument_id` from provider-specific
symbols and tokens. This is required because the same underlying asset can
have different identifiers across exchanges and data vendors.

## First implementation

The initial implementation provides:

- Common market, asset-class, and instrument-type classifications.
- Exchange and segment identity.
- Currency and exchange timezone metadata.
- Positive tick size, lot size, and contract multiplier validation.
- Expiry, strike, option-right, and underlying validation for derivatives.
- A registry with duplicate internal-ID and duplicate-contract protection.
- Filters by market, exchange, segment, asset class, and instrument type.

The registry is in-memory in this milestone. It does not download exchange
scrip masters, persist instruments, or imply that any exchange is ready for
paper trading.

## Planned extensions

1. Exchange-specific instrument-master importers and source timestamps.
2. Persistent storage, versioning, and stale-master detection.
3. Provider-symbol/token mappings without changing internal identity.
4. Exchange and product-specific session/calendar validation.
5. Contract-specification validation for futures, options, and commodities.
6. Capability checks before an instrument can be used for paper trading.

## Safety boundary

Registering an instrument means only that its metadata passed structural
validation. It does not enable scanning, paper trading, or live trading.
Paper-trading eligibility requires validated market data, sessions, fees,
contract rules, risk checks, and simulator tests. Live trading remains
disabled by the separate product policy.
