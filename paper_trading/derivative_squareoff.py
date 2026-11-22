"""Session-cutoff square-off for explicitly tagged intraday derivatives.

The caller supplies the exchange-session close timestamp and current validated
bid/ask snapshots. Swing positions are never selected. No broker order APIs are
used; exits are simulated through the derivative paper execution ledger.
"""
from datetime import date, datetime
from decimal import Decimal

from paper_trading.derivative_execution import execute_derivative_paper_order
from paper_trading.derivative_ledger import get_derivative_positions
from paper_trading.instrument_models import PaperInstrument


def square_off_intraday_derivatives(
    *, now, session_close_at, quotes_by_contract,
    db_path, max_quote_age_seconds=10, max_spread_fraction=0.02,
):
    """Close all open INTRADAY derivative positions once the supplied session ends.

    quotes_by_contract maps each contract_key to a fresh bid/ask quote dict.
    Missing or invalid quotes are reported as failures and never fabricated.
    Swing positions are intentionally untouched.
    """
    if not isinstance(now, datetime) or now.tzinfo is None:
        raise ValueError("now must be a timezone-aware datetime.")
    if not isinstance(session_close_at, datetime) or session_close_at.tzinfo is None:
        raise ValueError("session_close_at must be a timezone-aware datetime.")
    if now < session_close_at:
        return {
            "status": "NOT_DUE",
            "closed": [],
            "failed": [],
            "swing_positions_untouched": True,
        }
    if not isinstance(quotes_by_contract, dict):
        raise ValueError("quotes_by_contract must be a contract-keyed dictionary.")

    positions = get_derivative_positions(db_path)
    intraday = [
        row for row in positions
        if row.get("holding_style", "SWING") == "INTRADAY"
    ]
    closed, failed = [], []
    for row in intraday:
        contract_key = row["contract_key"]
        quote = quotes_by_contract.get(contract_key)
        if quote is None:
            failed.append({
                "contract_key": contract_key,
                "reason": "No fresh exit quote supplied; position remains open.",
            })
            continue
        try:
            instrument = PaperInstrument(
                symbol=row["symbol"],
                exchange=row["exchange"],
                kind=row["instrument_kind"],
                strategy=row["strategy"],
                lot_size=int(row["lot_size"]),
                underlying=row["underlying"],
                expiry=date.fromisoformat(row["expiry"]),
                strike=Decimal(row["strike"]) if row["strike"] is not None else None,
                option_right=row["option_right"],
                holding_style="INTRADAY",
            )
            result = execute_derivative_paper_order(
                instrument,
                side="SELL",
                lots=int(row["lots"]),
                quote=quote,
                now=now,
                max_quote_age_seconds=max_quote_age_seconds,
                max_spread_fraction=max_spread_fraction,
                strategy_version=row["strategy_version"],
                db_path=db_path,
            )
            closed.append(result)
        except (ValueError, RuntimeError) as exc:
            failed.append({
                "contract_key": contract_key,
                "reason": str(exc),
            })

    return {
        "status": "COMPLETED" if not failed else "PARTIAL",
        "closed": closed,
        "failed": failed,
        "swing_positions_untouched": True,
    }
