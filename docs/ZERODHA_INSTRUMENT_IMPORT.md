# Zerodha Instrument-Master Import

## Scope of this adapter

The first Zerodha importer supports only these instrument families:

| Exchange | Zerodha instrument type | WealthPilot segment |
|---|---|---|
| NSE | EQ | CASH |
| NFO | FUTIDX | INDEX_FUTURES |
| NFO | FUTSTK | STOCK_FUTURES |
| NFO | OPTIDX | INDEX_OPTIONS |
| NFO | OPTSTK | STOCK_OPTIONS |

Rows from unsupported exchanges or product types are counted and reported as
skipped. MCX, BSE/BFO, CDS and other product families are not silently treated
as supported by this initial adapter.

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
