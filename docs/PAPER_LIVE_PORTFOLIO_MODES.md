# Paper and Live Portfolio Separation

## Purpose

WealthPilot provides a mode selector for the portfolio and order-history
screens. The selector chooses which account data is displayed; it is not a
live-execution authorization switch.

## Paper mode

- Reads balances only from `data/paper_trading.db`.
- Reads positions, orders and trades only from the paper ledger.
- Shows lifetime realised P&L from the paper account.
- Shows daily P&L only when a valid paper daily baseline exists.
- Does not substitute Zerodha broker data if the paper account is missing.

## Live mode

- Reads account data only from the read-only Zerodha snapshot database.
- Shows broker available balance from the margins snapshot.
- Shows net positions and broker-reported realised/unrealised P&L.
- Shows holdings separately from net positions to avoid accidental P&L double
  counting.
- Shows broker order and trade snapshots.
- Displays snapshot status and last successful timestamp.
- If the latest sync failed, any last-good payload is visibly marked with
  ERROR status and must be treated as last-known/stale.
- Does not substitute paper balances, positions, orders or P&L when live data
  is missing.

## Execution safety

The mode selector is display-only. It does not change
`settings.trading_mode`, enable live trading, or call order-writing broker
endpoints. Live execution remains disabled. Existing broker snapshot sync is
read-only.

## Current limits

- Live P&L is only shown when Zerodha supplies the corresponding fields in its
  positions snapshot. Missing values are shown as unavailable, not estimated.
- Holdings P&L is separate from net-position P&L.
- Paper daily P&L depends on the existing daily baseline tracker. Lifetime
  realised paper P&L comes from the paper account ledger.
- This milestone changes Portfolio and Orders & Trades screens and provides
  a selected-mode summary on the dashboard. It does not yet implement a live
  order ledger or live execution workflow.
