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



def swing_result_to_signal(scan_result: dict, trade_setup: dict) -> StrategySignal:
    """Normalize a daily swing scan and its deterministic setup levels.

    LONG means eligible for the central paper-risk review only. It is not an
    order instruction and does not imply that a broker has supplied live data.
    """
    if not isinstance(scan_result, dict) or not isinstance(trade_setup, dict):
        raise TypeError("scan_result and trade_setup must be dictionaries.")

    required = ("symbol", "date", "score", "score_coverage", "signal")
    missing = [key for key in required if key not in scan_result]
    if missing:
        raise ValueError(f"Swing scan result is missing fields: {', '.join(missing)}")

    score = scan_result["score"]
    if isinstance(score, bool) or not isinstance(score, int) or not 0 <= score <= 100:
        raise ValueError("Swing score must be an integer between 0 and 100.")

    coverage_value = scan_result["score_coverage"]
    if not isinstance(coverage_value, str) or not coverage_value.endswith("%"):
        raise ValueError("Swing score_coverage must be a percentage string.")
    try:
        coverage = int(coverage_value[:-1])
    except ValueError as exc:
        raise ValueError("Swing score_coverage must be a percentage string.") from exc
    if not 0 <= coverage <= 100:
        raise ValueError("Swing score_coverage must be between 0% and 100%.")

    is_candidate = (
        scan_result.get("signal") == "BULLISH_SETUP"
        and score >= 70
        and coverage >= 80
        and trade_setup.get("setup_status") == "ELIGIBLE_FOR_PAPER_RISK_REVIEW"
        and trade_setup.get("research_only") is True
    )

    rationale = [
        f"Daily scanner classification: {scan_result.get('signal', 'UNKNOWN')}",
        f"Daily score: {score}/100 ({coverage}% component coverage)",
        f"Setup review: {trade_setup.get('setup_reason', trade_setup.get('setup_status', 'UNKNOWN'))}",
    ]
    risk_flags = []
    raw_flags = scan_result.get("risk_flags", "NONE")
    if isinstance(raw_flags, str) and raw_flags != "NONE":
        risk_flags.extend(flag.strip() for flag in raw_flags.split(",") if flag.strip())
    if coverage < 100:
        risk_flags.append("PARTIAL_SCORE_COVERAGE")
    if trade_setup.get("setup_status") != "ELIGIBLE_FOR_PAPER_RISK_REVIEW":
        risk_flags.append(f"SETUP_{trade_setup.get('setup_status', 'UNKNOWN')}")

    prices = {}
    if is_candidate:
        prices = {
            "entry_price": trade_setup.get("entry_reference"),
            "stop_loss": trade_setup.get("stop_loss"),
            "target_1": trade_setup.get("target_1"),
            "target_2": trade_setup.get("target_2"),
        }

    return StrategySignal(
        symbol=str(scan_result["symbol"]).strip().upper().removesuffix(".NS"),
        strategy="SWING",
        direction="LONG" if is_candidate else "NO_TRADE",
        timeframe="1d",
        score=score,
        score_coverage=coverage,
        as_of=str(scan_result["date"]),
        data_source=str(scan_result.get("data_source") or "Historical OHLCV supplied to daily scanner"),
        rationale=tuple(rationale),
        risk_flags=tuple(risk_flags),
        **prices,
    )
