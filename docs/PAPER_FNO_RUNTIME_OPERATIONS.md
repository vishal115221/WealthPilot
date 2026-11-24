# Paper F&O Runtime Operations

## Safety model

- WealthPilot remains PAPER-only. Live broker order placement is disabled.
- The F&O scanner creates proposals in the approval inbox; it does not approve or execute them.
- Derivative position marks, stop-loss/target exits, daily P&L and daily-loss checks run inside the main Paper monitor when a derivative Paper sub-account exists.
- The opening-equity baseline is captured on the first monitor cycle between 09:15 and 09:30 IST. If the first cycle is missed, the worker fails closed and the F&O proposal pipeline will not receive a valid daily-risk snapshot.
- Do not run `paper_trading.derivative_risk_worker` separately while the main monitor is running. It shares the monitor process lock; the main monitor already invokes the risk cycle.

## One-time setup

1. Initialize the derivative Paper sub-account with an explicitly allocated amount using the project's existing derivative-ledger setup flow.
2. Confirm Zerodha authentication and the required Paper/NFO capabilities are available.
3. Confirm `config.settings.settings.max_daily_loss` is set to the intended fraction. The default central setting is 1% of derivative initial capital; change it deliberately if required.
4. Ensure the system clock is synchronized to IST and the local SQLite database is backed up.

## Daily startup (Windows PowerShell)

Start the main monitor in one terminal before 09:30 IST:

```powershell
python -m paper_trading.monitor_worker --enable --interval 15
```

This single process monitors cash positions and, when the derivative Paper sub-ledger exists, derivative marks, stop-loss/target exits and daily risk. It also handles intraday derivative square-off in the configured pre-close window.

Start the recurring F&O research scanner in a second terminal:

```powershell
python -m scanner.fno_worker --enable --interval 300
```

The scanner is gated by the persisted same-day daily-risk snapshot and the existing quote, capability, account, kill-switch and proposal-pipeline checks. New proposals remain PENDING for explicit approval.

## One-cycle diagnostics

Run a single monitor cycle (only during market hours if you need a fresh baseline/marks):

```powershell
python -m paper_trading.monitor_worker --enable --once
```

Run one F&O scan cycle:

```powershell
python -m scanner.fno_worker --enable --once
```

## Expected checks

- Main monitor output should show a completed monitoring cycle; inspect the returned derivative-risk status in the monitor cycle result/audit.
- The daily-risk record must have today's IST trading date, a fresh timestamp and `breached = false` before scanning can create proposals.
- F&O proposals should appear as `PENDING`; no unattended approval or execution is expected.
- A breached daily loss limit halts new derivative entries.
- Missing/stale quotes, missing opening baseline, missing capabilities or an unavailable account must fail closed.
- Stop-loss/target and square-off exits are simulated in the derivative Paper ledger. The worker must report zero broker orders placed.

## Important limitations

Automated market-data runtime validation requires an authenticated Zerodha session and an open NSE/NFO session. Unit tests cannot validate the quality/availability of the user's live quote feed, exchange holiday schedule or dashboard rendering. Verify these operational checks in Paper mode before relying on unattended monitoring. Never enable live trading for this workflow.
