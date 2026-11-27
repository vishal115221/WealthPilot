"""Read-only Paper trade risk preview for NSE cash-equity research setups."""
from datetime import datetime, timezone
from math import isfinite
from zoneinfo import ZoneInfo

from risk_manager.engine import evaluate_paper_trade
from risk_manager.position_sizing import calculate_quantity
from config.capabilities import require_capabilities, CapabilityError


IST = ZoneInfo("Asia/Kolkata")
MAX_PNL_AGE_SECONDS = 120


def build_paper_trade_preview(
    setup,
    *,
    symbol,
    account,
    positions,
    daily_pnl,
    derivative_positions=None,
    safety,
    round_trip_cost_bps=20.0,
    fee_rate=0.001,
    now=None,
    strategy="SWING",
    capability_db_path=None,
):
    """Calculate a candidate quantity and run central risk checks; never places orders."""
    result = {
        "symbol": str(symbol or "").strip().upper(),
        "preview_status": "BLOCKED",
        "quantity": None,
        "entry_price": None,
        "stop_loss": None,
        "target_1": None,
        "target_2": None,
        "estimated_stop_risk": None,
        "estimated_round_trip_cost": None,
        "estimated_total_risk": None,
        "required_cash": None,
        "available_cash": None,
        "remaining_cash": None,
        "risk_budget": None,
        "daily_pnl": None,
        "reason": None,
        "research_only": True,
        "trading_mode": "PAPER",
        "strategy": str(strategy or "").strip().upper(),
    }

    def block(reason):
        result["reason"] = reason
        return result

    capability_kwargs = {} if capability_db_path is None else {"db_path": capability_db_path}
    selected_strategy = str(strategy or "").strip().upper()
    if selected_strategy not in {"INTRADAY", "SWING"}:
        return block("Strategy must be INTRADAY or SWING.")
    strategy_capability = (
        "strategy.intraday" if selected_strategy == "INTRADAY"
        else "strategy.swing"
    )
    try:
        require_capabilities(
            ("trading.paper", "segment.nse_cash", strategy_capability),
            **capability_kwargs,
        )
    except CapabilityError as exc:
        return block(str(exc))

    if not result["symbol"]:
        return block("A valid NSE symbol is required.")
    if not isinstance(setup, dict) or setup.get("setup_status") != "ELIGIBLE_FOR_PAPER_RISK_REVIEW":
        return block("Scanner setup is not eligible for central Paper risk review.")
    if not isinstance(account, dict):
        return block("Paper account is not initialized.")
    if not isinstance(safety, dict) or safety.get("entries_halted") is not False:
        return block("Paper entry kill switch is active or unavailable.")
    if not isinstance(daily_pnl, dict):
        return block("Today's Paper daily P&L snapshot is unavailable.")

    current_time = now or datetime.now(IST)
    if not isinstance(current_time, datetime) or current_time.tzinfo is None:
        return block("Preview time must include a timezone.")
    today = current_time.astimezone(IST).date().isoformat()
    if daily_pnl.get("trading_day") != today:
        return block("A current IST trading-day P&L snapshot is required.")
    if not daily_pnl.get("baseline_at"):
        return block("Today's Paper opening-equity baseline is missing.")
    try:
        updated_at = datetime.fromisoformat(str(daily_pnl["updated_at"]))
        if updated_at.tzinfo is None:
            updated_at = updated_at.replace(tzinfo=timezone.utc)
        pnl_age = (
            current_time.astimezone(timezone.utc) - updated_at.astimezone(timezone.utc)
        ).total_seconds()
    except (KeyError, TypeError, ValueError):
        return block("Daily P&L refresh timestamp is unavailable or invalid.")
    if pnl_age < -5 or pnl_age > MAX_PNL_AGE_SECONDS:
        return block("Daily P&L snapshot is stale. Refresh Paper P&L before previewing.")

    try:
        cash = float(account["available_cash"])
        entry = float(setup["entry_reference"])
        stop = float(setup["stop_loss"])
        target_1 = float(setup["target_1"])
        target_2 = (
            float(setup["target_2"])
            if setup.get("target_2") is not None else None
        )
        cost_bps = float(round_trip_cost_bps)
        fee = float(fee_rate)
        day_pnl = float(daily_pnl["realized_pnl"]) + float(
            daily_pnl["daily_mark_to_market_pnl"]
        )
    except (KeyError, TypeError, ValueError):
        return block("Required account, setup, cost or P&L values are invalid.")

    values = [cash, entry, stop, target_1, cost_bps, fee, day_pnl]
    if target_2 is not None:
        values.append(target_2)
    if not all(isfinite(value) for value in values):
        return block("Preview inputs must be finite numbers.")
    if cash <= 0 or entry <= 0 or stop <= 0 or stop >= entry:
        return block("Available cash and entry/stop prices are invalid.")
    if target_1 <= entry or (target_2 is not None and target_2 <= target_1):
        return block("Targets must be above entry and Target 2 above Target 1 when supplied.")
    if not 0 <= cost_bps <= 500 or not 0 <= fee < 1:
        return block("Cost assumption or simulated fee rate is outside allowed bounds.")

    positions = positions or []
    if not isinstance(positions, list):
        return block("Paper positions snapshot is invalid.")
    if any(not isinstance(position, dict) for position in positions):
        return block("Paper positions snapshot contains an invalid record.")
    unknown_stops = [
        f"{position.get('exchange')}:{position.get('symbol')}"
        for position in positions
        if position.get("stop_price") is None
    ]
    if unknown_stops:
        return block("Existing Paper positions have unknown stops: " + ", ".join(unknown_stops))
    if any(str(p.get("exchange", "")).upper() != "NSE" for p in positions):
        return block("Only NSE cash-equity Paper positions are supported.")

    matching = [
        p for p in positions
        if str(p.get("symbol", "")).upper() == result["symbol"]
        and str(p.get("exchange", "")).upper() == "NSE"
    ]
    derivative_positions = derivative_positions or []
    if not isinstance(derivative_positions, list) or any(
        not isinstance(position, dict) for position in derivative_positions
    ):
        return block("Shared Paper derivative positions snapshot is invalid.")
    position_count = len(positions) - len(matching) + len(derivative_positions)

    try:
        quantity = calculate_quantity(cash, entry, stop)
        if quantity <= 0:
            return block("Risk budget or available cash is too small for one share.")
        risk_check = evaluate_paper_trade(
            capital=cash,
            entry_price=entry,
            stop_price=stop,
            quantity=quantity,
            daily_pnl=day_pnl,
            open_positions_count=position_count,
        )
    except (ValueError, TypeError) as exc:
        return block(str(exc))

    gross = entry * quantity
    estimated_buy_fee = gross * fee
    required_cash = gross + estimated_buy_fee
    if required_cash > cash:
        return block("Estimated purchase value and simulated fee exceed available Paper cash.")

    stop_risk = (entry - stop) * quantity
    round_trip_cost = gross * cost_bps / 10000.0
    total_risk = stop_risk + round_trip_cost
    result.update({
        "preview_status": "READY_FOR_EXPLICIT_PAPER_APPROVAL",
        "quantity": quantity,
        "entry_price": round(entry, 2),
        "stop_loss": round(stop, 2),
        "target_1": round(target_1, 2),
        "target_2": round(target_2, 2) if target_2 is not None else None,
        "estimated_stop_risk": round(stop_risk, 2),
        "estimated_round_trip_cost": round(round_trip_cost, 2),
        "estimated_total_risk": round(total_risk, 2),
        "required_cash": round(required_cash, 2),
        "available_cash": round(cash, 2),
        "remaining_cash": round(cash - required_cash, 2),
        "risk_budget": round(risk_check["risk_budget"], 2),
        "daily_pnl": round(day_pnl, 2),
        "reason": "Central risk checks passed. Preview only; no order was placed.",
    })
    return result
