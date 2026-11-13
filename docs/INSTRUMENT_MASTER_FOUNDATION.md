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
- An in-memory registry with duplicate-identity protection.
- Filters by market, exchange, segment, asset class, and instrument type.

## Persistent storage

The SQLite `InstrumentStore` provides durable storage in
`data/instruments.db` by default. It supports:

- Insert one instrument or an atomic batch.
- Look up by internal ID or canonical contract key.
- Filter by market, exchange, segment, asset class, and instrument type.
- Explicitly update an existing instrument's metadata/provider mapping.
- Keep instrument definitions separate from paper-trading and broker-account
  databases.

Duplicate identities are rejected rather than silently overwritten. A batch
insert is atomic: if one item conflicts, the whole batch is rolled back.

## Planned extensions

1. Exchange-specific instrument-master importers and source timestamps.
2. Persistent master versions, source provenance, and stale-master detection.
3. Provider-symbol/token mappings without changing internal identity.
4. Exchange and product-specific session/calendar validation.
5. Contract-specification validation for futures, options, and commodities.
6. Capability checks before an instrument can be used for paper trading.

## Safety boundary

Registering or storing an instrument means only that its metadata passed
structural validation. It does not enable scanning, paper trading, or live
trading. Paper-trading eligibility requires validated market data, sessions,
fees, contract rules, risk checks, and simulator tests. Live trading remains
disabled by the separate product policy.
