"""Build immutable approval proposals from validated scanner and Paper preview data.

This module converts research output into a review artifact only. It does not
approve, execute, or place orders.
"""

from decimal import Decimal, InvalidOperation

from scanner.signal_adapters import adapt_scan_result
from trading_modes.trade_approval import TradeProposal


def build_trade_proposal_from_preview(
    scan_result: dict,
    trade_setup: dict,
    preview: dict,
    *,
    strategy: str,
    capability_db_path=None,
) -> TradeProposal:
    """Create an NSE cash proposal only when scanner and central risk preview pass."""
    if not isinstance(preview, dict):
        raise TypeError("preview must be a dictionary.")
    if preview.get("preview_status") != "READY_FOR_EXPLICIT_PAPER_APPROVAL":
        raise ValueError("A READY central Paper risk preview is required.")
    if preview.get("research_only") is not True:
        raise ValueError("Paper preview must remain research-only.")

    key = str(strategy).strip().upper()
    if key not in {"INTRADAY", "SWING"}:
        raise ValueError("Only INTRADAY and SWING proposals are supported.")
    if str(preview.get("strategy", "")).strip().upper() != key:
        raise ValueError("Preview strategy does not match the requested proposal strategy.")

    signal = adapt_scan_result(
        key, scan_result, trade_setup, db_path=capability_db_path
    )
    if signal.direction != "LONG":
        raise ValueError("Scanner signal is not an eligible LONG candidate.")
    if signal.research_only is not True:
        raise ValueError("Scanner signal must remain research-only.")

    symbol = str(preview.get("symbol", "")).strip().upper().removesuffix(".NS")
    if not symbol or symbol != signal.symbol:
        raise ValueError("Preview symbol does not match the validated scanner signal.")

    try:
        entry = float(preview["entry_price"])
        stop = float(preview["stop_loss"])
        target = float(preview["target_1"])
        quantity = preview["quantity"]
        max_loss = float(preview["estimated_total_risk"])
        setup_entry = Decimal(str(trade_setup["entry_reference"]))
        setup_stop = Decimal(str(trade_setup["stop_loss"]))
        setup_target = Decimal(str(trade_setup["target_1"]))
        preview_entry = Decimal(str(preview["entry_price"]))
        preview_stop = Decimal(str(preview["stop_loss"]))
        preview_target = Decimal(str(preview["target_1"]))
    except (KeyError, TypeError, ValueError, InvalidOperation):
        raise ValueError("Preview is missing valid price, quantity or risk values.") from None

    if (
        setup_entry != preview_entry
        or setup_stop != preview_stop
        or setup_target != preview_target
    ):
        raise ValueError(
            "Preview entry, stop or target does not match the scanner setup."
        )

    if (
        isinstance(quantity, bool)
        or not isinstance(quantity, int)
        or quantity <= 0
        or entry <= 0
        or stop <= 0
        or stop >= entry
        or target <= entry
        or max_loss <= 0
    ):
        raise ValueError("Preview contains invalid order or risk values.")

    return TradeProposal(
        symbol=symbol,
        strategy_id=f"{key.lower()}.scanner_v1",
        market="NSE",
        instrument_type="CASH",
        horizon=key,
        direction="LONG",
        score=signal.score,
        entry=entry,
        stop_loss=stop,
        target=target,
        quantity=quantity,
        max_loss_inr=max_loss,
        data_source=signal.data_source,
        data_as_of=signal.as_of,
        rationale=tuple(signal.rationale),
        risk_flags=tuple(signal.risk_flags),
        research_only=True,
    )
