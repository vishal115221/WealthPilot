"""Adapters from existing scanner output to the shared strategy contract.

These functions normalize research output only. They do not size positions,
approve trades, or interact with a broker.
"""

from scanner.strategy_contract import StrategySignal


def intraday_result_to_signal(scan_result: dict, trade_setup: dict) -> StrategySignal:
    """Normalize an automated intraday scan and its deterministic setup levels.

    A LONG direction means the existing scanner and setup checks produced a
    candidate for central paper-risk review. It is not an order instruction.
    """
    if not isinstance(scan_result, dict) or not isinstance(trade_setup, dict):
        raise TypeError("scan_result and trade_setup must be dictionaries.")

    required = (
        "symbol",
        "rank_score",
        "score_direction",
        "intraday_as_of_ist",
        "data_source",
        "data_status",
    )
    missing = [key for key in required if key not in scan_result]
    if missing:
        raise ValueError(f"Intraday scan result is missing fields: {', '.join(missing)}")

    rank_score = scan_result["rank_score"]
    if isinstance(rank_score, bool) or not isinstance(rank_score, (int, float)):
        raise ValueError("Intraday rank_score must be numeric.")
    if not 0 <= rank_score <= 10:
        raise ValueError("Intraday rank_score must be between 0 and 10.")

    setup_status = trade_setup.get("setup_status", "UNAVAILABLE")
    is_candidate = (
        scan_result.get("score_direction") == "BULLISH"
        and scan_result.get("daily_trend") == "BULLISH"
        and scan_result.get("15m_signal") == "BULLISH"
        and scan_result.get("5m_signal") == "BULLISH"
        and scan_result.get("timeframe_conflict") is False
        and scan_result.get("data_status") == "RECENT_HISTORICAL_DATA"
        and setup_status == "ELIGIBLE_FOR_PAPER_RISK_REVIEW"
    )

    rationale = [
        f"Three-timeframe context: {scan_result.get('overall', 'UNKNOWN')}",
        f"Setup review: {trade_setup.get('setup_reason', setup_status)}",
        f"Data status: {scan_result['data_status']}",
    ]
    if trade_setup.get("trigger_status"):
        rationale.append(f"Trigger: {trade_setup['trigger_status']}")
    if trade_setup.get("resistance_flag"):
        rationale.append(f"Resistance: {trade_setup['resistance_flag']}")

    risk_flags = []
    if scan_result.get("timeframe_conflict"):
        risk_flags.append("TIMEFRAME_CONFLICT")
    if scan_result.get("data_status") != "RECENT_HISTORICAL_DATA":
        risk_flags.append(f"DATA_{scan_result['data_status']}")
    if trade_setup.get("setup_status") != "ELIGIBLE_FOR_PAPER_RISK_REVIEW":
        risk_flags.append(f"SETUP_{setup_status}")
    if trade_setup.get("resistance_flag") == "RESISTANCE_BEFORE_TARGET_1":
        risk_flags.append("RESISTANCE_BEFORE_TARGET_1")

    prices = {}
    if is_candidate:
        prices = {
            "entry_price": trade_setup.get("entry_reference"),
            "stop_loss": trade_setup.get("stop_loss"),
            "target_1": trade_setup.get("target_1"),
            "target_2": trade_setup.get("target_2"),
        }

    return StrategySignal(
        symbol=str(scan_result["symbol"]).removesuffix(".NS"),
        strategy="INTRADAY",
        direction="LONG" if is_candidate else "NO_TRADE",
        timeframe="5m / 15m / 1d",
        score=round(rank_score * 10),
        score_coverage=100,
        as_of=str(scan_result["intraday_as_of_ist"]),
        data_source=str(scan_result["data_source"]),
        rationale=tuple(rationale),
        risk_flags=tuple(risk_flags),
        **prices,
    )
