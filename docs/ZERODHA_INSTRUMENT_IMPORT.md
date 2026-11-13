# Zerodha Instrument-Master Import

## Scope of this adapter

The importer follows the Kite instrument dump's separate `exchange`,
`segment` and `instrument_type` fields. It currently supports:

| Exchange | Kite segment | Kite instrument_type | WealthPilot segment |
|---|---|---|---|
| NSE | NSE | EQ | CASH |
| NFO | NFO-FUT | FUT | INDEX_FUTURES or STOCK_FUTURES |
| NFO | NFO-OPT | CE | INDEX_OPTIONS or STOCK_OPTIONS |
| NFO | NFO-OPT | PE | INDEX_OPTIONS or STOCK_OPTIONS |

Index-vs-stock derivative classification uses the underlying `name` when
available, with a trading-symbol fallback. The initial index-underlying allow
list is explicit in the importer and must be reviewed when new index contracts
are introduced.

Rows from unsupported exchanges, segments or product types are counted and
reported as skipped. MCX, BSE/BFO, CDS and other product families are not
silently treated as supported by this initial adapter.

## Import safety

- Uses the authenticated KiteConnect client's `instruments()` endpoint.
- Keeps the Zerodha instrument token and trading symbol as provider mappings.
- Creates a WealthPilot internal instrument identity.
- Validates tick size, lot size, expiry, strike and option right.
- Validates all supported rows before writing any of them.
- Persists the supported batch atomically through `InstrumentStore`.
- Rejects duplicate contracts instead of silently overwriting existing rows.

A repeated full import into a populated store is not an update operation. A
versioned refresh/upsert workflow must be designed separately so that removed,
expired, changed or renamed contracts can be reconciled safely.

## Usage

After a valid Zerodha login session exists, application code can call:

```python
from brokers.zerodha.client import get_authenticated_client
from instruments import InstrumentStore
from instruments.importers import ZerodhaInstrumentImporter

kite = get_authenticated_client()
store = InstrumentStore()
report = ZerodhaInstrumentImporter.fetch_and_import(kite, store)
print(report)
```

This is a one-time catalogue import example, not an automated background job.
The exchange dump is broker-supplied reference data and should be timestamped,
validated and refreshed under a separate controlled workflow.

## Safety boundary

Importing instrument metadata does not enable scanning, paper orders or live
orders. A contract is paper-trading ready only after market data, calendar,
contract specifications, fees, margin/payoff, risk controls and simulator
behaviour are separately validated. Live trading remains disabled.
