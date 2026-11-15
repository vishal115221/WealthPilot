"""Deterministic, research-only daily swing setup levels.

This module consumes the existing daily scanner output. It does not change
scanner scores, size positions, approve trades, or interact with a broker.
"""
from __future__ import annotations


def build_swing_trade_setup(
    scan_result: dict,
    *,
    round_trip_cost_bps: float = 20.0,
) -> dict:
    """Build a daily swing entry reference, ATR/structure stop and targets.

    The entry is the latest completed daily close, not a live quote. The stop
    uses the tighter valid level of a 2 ATR stop and a 20-day structural stop.
    """
    if not isinstance(scan_result, dict):
        raise TypeError("scan_result must be a dictionary.")

    close = _number(scan_result.get("close"))
    atr = _number(scan_result.get("atr14"))
    sma20 = _number(scan_result.get("sma20"))
    sma50 = _number(scan_result.get("sma50"))
    rsi = _number(scan_result.get("rsi14"))
    macd_hist = _number(scan_result.get("macd_hist"))
    prior_low = _number(scan_result.get("prior_20_low"))
    cost_bps = _number(round_trip_cost_bps)

    if close is None or atr is None or close <= 0 or atr <= 0:
        return _unavailable("Missing or invalid daily close / ATR(14).")
    if cost_bps is None or cost_bps < 0 or cost_bps > 500:
        return _unavailable("Round-trip cost assumption must be between 0 and 500 bps.")
    if any(value is None for value in (sma20, sma50, rsi, macd_hist)):
        return _unavailable("Daily trend and momentum indicators are incomplete.")

    # Use the completed daily close as a reference; no intraday trigger is implied.
    entry = close
    atr_stop = entry - (2.0 * atr)
    structure_stop = prior_low - (0.25 * atr) if prior_low is not None and prior_low > 0 else None
    valid_stops = [atr_stop]
    if structure_stop is not None and 0 < structure_stop < entry:
        valid_stops.append(structure_stop)
    stop = max(valid_stops)
    risk_per_share = entry - stop
    structure_risk_atr = (
        (entry - structure_stop) / atr
        if structure_stop is not None and 0 < structure_stop < entry else None
    )
    stop_method = "STRUCTURE" if structure_stop is not None and stop == structure_stop else "ATR"

    target_1 = entry + (1.5 * risk_per_share)
    target_2 = entry + (2.5 * risk_per_share)
    cost_per_share = entry * cost_bps / 10000.0
    net_risk = risk_per_share + cost_per_share
    net_reward_1 = (target_1 - entry) - cost_per_share
    net_reward_2 = (target_2 - entry) - cost_per_share
    net_rr_1 = net_reward_1 / net_risk if net_risk > 0 else None
    net_rr_2 = net_reward_2 / net_risk if net_risk > 0 else None

    trend_ok = entry > sma20 > sma50
    momentum_ok = 50 <= rsi <= 70 and macd_hist > 0
    scanner_ok = (
        scan_result.get("signal") == "BULLISH_SETUP"
        and _percentage(scan_result.get("score_coverage")) >= 80
    )

    if not trend_ok:
        status = "NOT_ELIGIBLE_TREND"
        reason = "Daily close must be above SMA20, with SMA20 above SMA50."
    elif not momentum_ok:
        status = "NOT_ELIGIBLE_MOMENTUM"
        reason = "Swing momentum requires RSI(14) from 50 to 70 and positive MACD histogram."
    elif not scanner_ok:
        status = "NOT_ELIGIBLE_SCANNER_SCORE"
        reason = "The existing daily scanner must classify BULLISH_SETUP with at least 80% score coverage."
    elif stop_method == "STRUCTURE" and structure_risk_atr is not None and structure_risk_atr > 3.0:
        status = "NOT_ELIGIBLE_STOP_TOO_WIDE"
        reason = "The selected 20-day structural stop is more than 3 ATR from entry."
    elif net_rr_1 is None or net_rr_1 < 1.0:
        status = "NOT_ELIGIBLE_AFTER_COSTS"
        reason = "Estimated transaction costs reduce Target 1 below 1:1 net reward/risk."
    else:
        status = "ELIGIBLE_FOR_PAPER_RISK_REVIEW"
        reason = "Daily trend, momentum, scanner score and setup risk checks passed; central risk review is still required."

    return {
        "setup_status": status,
        "setup_reason": reason,
        "entry_reference": round(entry, 2),
        "entry_type": "LATEST_COMPLETED_DAILY_CLOSE_REFERENCE",
        "stop_loss": round(stop, 2),
        "stop_method": stop_method,
        "atr_stop": round(atr_stop, 2),
        "structure_stop": round(structure_stop, 2) if structure_stop is not None else None,
        "structural_risk_atr": round(structure_risk_atr, 2) if structure_risk_atr is not None else None,
        "target_1": round(target_1, 2),
        "target_2": round(target_2, 2),
        "risk_per_share": round(risk_per_share, 2),
        "gross_risk_reward_1": 1.5,
        "gross_risk_reward_2": 2.5,
        "estimated_round_trip_cost_bps": round(cost_bps, 2),
        "estimated_cost_per_share": round(cost_per_share, 2),
        "net_risk_reward_1": round(net_rr_1, 2) if net_rr_1 is not None else None,
        "net_risk_reward_2": round(net_rr_2, 2) if net_rr_2 is not None else None,
        "quantity": None,
        "estimated_max_loss": None,
        "quantity_status": "PENDING_CENTRAL_RISK_CHECK",
        "research_only": True,
    }


def _number(value):
    try:
        result = float(value)
    except (TypeError, ValueError):
        return None
    return result if result == result and abs(result) != float("inf") else None


def _percentage(value):
    if not isinstance(value, str) or not value.endswith("%"):
        return 0
    try:
        result = int(value[:-1])
    except ValueError:
        return 0
    return result if 0 <= result <= 100 else 0


def _unavailable(reason: str) -> dict:
    return {
        "setup_status": "UNAVAILABLE",
        "setup_reason": reason,
        "entry_reference": None,
        "entry_type": None,
        "stop_loss": None,
        "stop_method": None,
        "atr_stop": None,
        "structure_stop": None,
        "structural_risk_atr": None,
        "target_1": None,
        "target_2": None,
        "risk_per_share": None,
        "gross_risk_reward_1": None,
        "gross_risk_reward_2": None,
        "estimated_round_trip_cost_bps": None,
        "estimated_cost_per_share": None,
        "net_risk_reward_1": None,
        "net_risk_reward_2": None,
        "quantity": None,
        "estimated_max_loss": None,
        "quantity_status": "NOT_CALCULATED",
        "research_only": True,
    }
