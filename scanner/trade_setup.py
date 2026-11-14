"""Deterministic, research-only ATR and structure-based intraday setup levels.

Long NSE cash-equity research only. No orders are placed.
"""
from __future__ import annotations


def build_intraday_trade_setup(
    scan_result: dict,
    *,
    round_trip_cost_bps: float = 20.0,
) -> dict:
    """Calculate trigger, structure-aware stop, resistance context and net R:R.

    The cost input is an illustrative round-trip cost assumption in basis
    points of entry notional, not a broker-specific fee/tax calculation.
    """
    close = _number(scan_result.get("last_intraday_close"))
    atr = _number(scan_result.get("atr14"))
    latest_high = _number(scan_result.get("latest_high"))
    latest_low = _number(scan_result.get("latest_low"))
    swing_low = _number(scan_result.get("prior_20_low"))
    resistance = _number(scan_result.get("prior_20_high"))
    cost_bps = _number(round_trip_cost_bps)

    if close is None or atr is None or close <= 0 or atr <= 0:
        return _unavailable("Missing or invalid latest close / ATR(14).")
    if cost_bps is None or cost_bps < 0 or cost_bps > 500:
        return _unavailable("Round-trip cost assumption must be between 0 and 500 bps.")

    # Breakout trigger: require price to clear the latest completed candle high.
    trigger = latest_high if latest_high is not None and latest_high > 0 else close
    entry_low = max(close, trigger)
    entry_high = entry_low + (0.10 * atr)
    entry_reference = (entry_low + entry_high) / 2

    # Compare ATR and 20-bar structure stops. Use the tighter valid stop,
    # but flag an unusually wide structural risk rather than hiding it.
    atr_stop = close - (1.50 * atr)
    structure_stop = (
        swing_low - (0.10 * atr)
        if swing_low is not None and swing_low > 0 else None
    )
    valid_stops = [atr_stop]
    if structure_stop is not None and structure_stop < entry_reference:
        valid_stops.append(structure_stop)
    stop = max(valid_stops)
    risk_per_share = entry_reference - stop
    structural_risk_atr = risk_per_share / atr
    structure_risk_atr = (
        (entry_reference - structure_stop) / atr
        if structure_stop is not None and structure_stop < entry_reference
        else None
    )
    stop_method = (
        "STRUCTURE" if structure_stop is not None and stop == structure_stop
        else "ATR"
    )

    target_1 = entry_reference + (1.50 * risk_per_share)
    target_2 = entry_reference + (2.50 * risk_per_share)
    cost_per_share = entry_reference * cost_bps / 10000.0
    net_risk = risk_per_share + cost_per_share
    net_reward_1 = (target_1 - entry_reference) - cost_per_share
    net_reward_2 = (target_2 - entry_reference) - cost_per_share
    net_rr_1 = net_reward_1 / net_risk if net_risk > 0 else None
    net_rr_2 = net_reward_2 / net_risk if net_risk > 0 else None

    bullish_alignment = (
        scan_result.get("daily_trend") == "BULLISH"
        and scan_result.get("15m_signal") == "BULLISH"
        and scan_result.get("5m_signal") == "BULLISH"
        and not scan_result.get("timeframe_conflict", False)
    )
    data_status = scan_result.get("data_status")
    if not bullish_alignment:
        status = "NOT_ELIGIBLE_ALIGNMENT"
        reason = "Daily, 15-minute and 5-minute signals are not all bullish."
    elif data_status != "RECENT_HISTORICAL_DATA":
        status = "NOT_ELIGIBLE_DATA_FRESHNESS"
        reason = (
            f"Data status is {data_status or 'UNKNOWN'}; recent market-hour "
            "data is required for a Paper risk preview."
        )
    elif structure_risk_atr is not None and structure_risk_atr > 2.0:
        status = "NOT_ELIGIBLE_STOP_TOO_WIDE"
        reason = "The 20-bar structural stop is more than 2 ATR from entry; skip rather than ignore the wider market structure."
    elif net_rr_1 is None or net_rr_1 < 1.0:
        status = "NOT_ELIGIBLE_AFTER_COSTS"
        reason = "Estimated transaction costs reduce Target 1 below 1:1 net reward/risk."
    else:
        status = "ELIGIBLE_FOR_PAPER_RISK_REVIEW"
        reason = "Breakout trigger, timeframe alignment and data checks passed; central risk review still required."

    resistance_distance = (
        resistance - entry_reference if resistance is not None else None
    )
    resistance_flag = (
        "RESISTANCE_BEFORE_TARGET_1"
        if resistance_distance is not None and 0 < resistance_distance < (target_1 - entry_reference)
        else "NO_NEARBY_RESISTANCE_FLAG"
    )
    if latest_high is not None and close <= latest_high:
        trigger_status = "WAIT_FOR_BREAK_ABOVE_LATEST_CANDLE_HIGH"
    else:
        trigger_status = "TRIGGER_CLEARED_IN_LAST_CANDLE"

    return {
        "setup_status": status,
        "setup_reason": reason,
        "entry_low": round(entry_low, 2),
        "entry_high": round(entry_high, 2),
        "entry_reference": round(entry_reference, 2),
        "entry_trigger": round(trigger, 2),
        "trigger_status": trigger_status,
        "stop_loss": round(stop, 2),
        "stop_method": stop_method,
        "atr_stop": round(atr_stop, 2),
        "structure_stop": round(structure_stop, 2) if structure_stop is not None else None,
        "structural_risk_atr": round(structure_risk_atr, 2) if structure_risk_atr is not None else round(structural_risk_atr, 2),
        "target_1": round(target_1, 2),
        "target_2": round(target_2, 2),
        "resistance_20bar": round(resistance, 2) if resistance is not None else None,
        "resistance_flag": resistance_flag,
        "risk_per_share": round(risk_per_share, 2),
        "risk_reward_1": 1.50,
        "risk_reward_2": 2.50,
        "gross_risk_reward_1": 1.50,
        "gross_risk_reward_2": 2.50,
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


def _unavailable(reason: str) -> dict:
    return {
        "setup_status": "UNAVAILABLE", "setup_reason": reason,
        "entry_low": None, "entry_high": None, "entry_reference": None,
        "entry_trigger": None, "trigger_status": "UNAVAILABLE",
        "stop_loss": None, "stop_method": None, "atr_stop": None,
        "structure_stop": None, "structural_risk_atr": None,
        "target_1": None, "target_2": None, "resistance_20bar": None,
        "resistance_flag": None, "risk_per_share": None,
        "risk_reward_1": None,
        "risk_reward_2": None,
        "gross_risk_reward_1": None, "gross_risk_reward_2": None,
        "estimated_round_trip_cost_bps": None, "estimated_cost_per_share": None,
        "net_risk_reward_1": None, "net_risk_reward_2": None,
        "quantity": None, "estimated_max_loss": None,
        "quantity_status": "NOT_CALCULATED", "research_only": True,
    }
