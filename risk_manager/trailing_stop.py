"""Deterministic trailing-stop calculations for long cash-equity positions.

This module only calculates a proposed stop. It does not submit orders or
modify the ledger; callers must validate fresh market data and persist only
tightening changes through the paper risk workflow.
"""
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP


def _positive_decimal(value, field):
    try:
        result = Decimal(str(value))
    except (InvalidOperation, TypeError, ValueError):
        raise ValueError(f"{field} must be a valid number.")
    if not result.is_finite() or result <= 0:
        raise ValueError(f"{field} must be finite and positive.")
    return result


def calculate_trailing_stop(
    entry_price,
    current_price,
    current_stop,
    atr,
    atr_multiple=2.0,
    profit_lock_trigger_atr=1.5,
    profit_lock_fraction=0.5,
):
    """Calculate a long-position stop using ATR trailing and profit locking.

    ATR trail: current price minus (ATR * atr_multiple).
    Profit lock: after unrealized gain reaches trigger ATRs, protect the
    configured fraction of the gain measured from entry.
    The returned stop is rounded down to paise and can never be below the
    existing stop. It is never allowed to reach or exceed current price.
    """
    entry = _positive_decimal(entry_price, "entry_price")
    current = _positive_decimal(current_price, "current_price")
    stop = _positive_decimal(current_stop, "current_stop")
    volatility = _positive_decimal(atr, "atr")
    multiple = _positive_decimal(atr_multiple, "atr_multiple")
    trigger = _positive_decimal(profit_lock_trigger_atr, "profit_lock_trigger_atr")

    try:
        lock_fraction = Decimal(str(profit_lock_fraction))
    except (InvalidOperation, TypeError, ValueError):
        raise ValueError("profit_lock_fraction must be between 0 and 1.")
    if not lock_fraction.is_finite() or not Decimal("0") <= lock_fraction <= Decimal("1"):
        raise ValueError("profit_lock_fraction must be between 0 and 1.")

    if stop >= entry:
        raise ValueError("current_stop must be below entry_price for this long-only policy.")
    if current <= stop:
        return {
            "stop_price": float(stop),
            "changed": False,
            "reason": "STOP_ALREADY_TOUCHED_OR_BREACHED",
            "triggered": True,
        }

    atr_candidate = current - (volatility * multiple)
    candidates = [stop, atr_candidate]
    profit_gain = current - entry
    if profit_gain >= volatility * trigger:
        locked_stop = entry + (profit_gain * lock_fraction)
        candidates.append(locked_stop)

    proposed = max(candidates)
    # A stop at/above market is not a valid resting stop; retain the old stop.
    if proposed >= current:
        proposed = stop
    proposed = proposed.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)

    if proposed < stop:
        proposed = stop

    changed = proposed > stop
    reasons = []
    if atr_candidate > stop and proposed == atr_candidate.quantize(
        Decimal("0.01"), rounding=ROUND_HALF_UP
    ):
        reasons.append("ATR_TRAIL")
    if profit_gain >= volatility * trigger and proposed >= entry:
        reasons.append("PROFIT_LOCK")
    if not reasons and changed:
        reasons.append("TRAIL_TIGHTENED")

    return {
        "stop_price": float(proposed),
        "changed": changed,
        "reason": "+".join(reasons) if reasons else "NO_TIGHTENING",
        "triggered": False,
        "unrealized_gain_per_share": float(profit_gain),
        "atr": float(volatility),
    }
