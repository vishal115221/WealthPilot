"""Deterministic, research-only ATR trade setup calculations.

This module creates long NSE cash-equity price levels only. It never places
orders or decides that a setup is suitable for live execution.
"""
from __future__ import annotations


def build_intraday_trade_setup(scan_result: dict) -> dict:
    """Build a long-only entry zone, stop and R-multiple targets.

    A setup is marked eligible for a Paper risk preview only when daily,
    15-minute and 5-minute signals all align bullishly, there is no timeframe
    conflict, and the candle is recent during regular market hours.
    """
    close = scan_result.get("last_intraday_close")
    atr = scan_result.get("atr14")
    if close is None or atr is None:
        return _unavailable("Missing latest close or ATR(14).")
    try:
        close, atr = float(close), float(atr)
    except (TypeError, ValueError):
        return _unavailable("Latest close and ATR(14) must be numeric.")
    if not (0 < close and 0 < atr):
        return _unavailable("Latest close and ATR(14) must be positive.")

    # A narrow continuation zone above the latest completed 5-minute close.
    entry_low = close
    entry_high = close + (0.10 * atr)
    entry_reference = (entry_low + entry_high) / 2
    stop = entry_low - (1.50 * atr)
    risk_per_share = entry_reference - stop
    target_1 = entry_reference + (1.50 * risk_per_share)
    target_2 = entry_reference + (2.50 * risk_per_share)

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
    else:
        status = "ELIGIBLE_FOR_PAPER_RISK_REVIEW"
        reason = "Bullish timeframe alignment and recent candle status; risk checks still required."

    return {
        "setup_status": status,
        "setup_reason": reason,
        "entry_low": round(entry_low, 2),
        "entry_high": round(entry_high, 2),
        "entry_reference": round(entry_reference, 2),
        "stop_loss": round(stop, 2),
        "target_1": round(target_1, 2),
        "target_2": round(target_2, 2),
        "risk_per_share": round(risk_per_share, 2),
        "target_1_rr": 1.50,
        "target_2_rr": 2.50,
        "risk_reward_1": 1.50,
        "risk_reward_2": 2.50,
        "quantity": None,
        "estimated_max_loss": None,
        "quantity_status": "PENDING_CENTRAL_RISK_CHECK",
        "research_only": True,
    }


def _unavailable(reason: str) -> dict:
    return {
        "setup_status": "UNAVAILABLE",
        "setup_reason": reason,
        "entry_low": None,
        "entry_high": None,
        "entry_reference": None,
        "stop_loss": None,
        "target_1": None,
        "target_2": None,
        "risk_per_share": None,
        "target_1_rr": None,
        "target_2_rr": None,
        "risk_reward_1": None,
        "risk_reward_2": None,
        "quantity": None,
        "estimated_max_loss": None,
        "quantity_status": "NOT_CALCULATED",
        "research_only": True,
    }
