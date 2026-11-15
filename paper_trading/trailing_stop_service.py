"""Fresh-quote-driven trailing-stop updates for the Paper portfolio.

No broker orders are sent. ATR values must be supplied by the caller from
completed candles; missing ATR data leaves that position unchanged.
"""
from paper_trading.execution import get_paper_positions
from paper_trading.ledger import DEFAULT_DB_PATH, tighten_position_stop_loss, record_paper_risk_event
from paper_trading.execution import _execute_paper_order
from data.zerodha_quote_service import fetch_paper_position_quotes
from risk_manager.trailing_stop import calculate_trailing_stop


STRATEGY_TRAILING_CONFIG = {
    "INTRADAY": {"atr_multiple": 2.0, "profit_lock_trigger_atr": 1.5, "profit_lock_fraction": 0.5},
    "SWING": {"atr_multiple": 3.0, "profit_lock_trigger_atr": 2.0, "profit_lock_fraction": 0.5},
    "UNATTRIBUTED": {"atr_multiple": 2.5, "profit_lock_trigger_atr": 2.0, "profit_lock_fraction": 0.5},
}


def update_paper_trailing_stops(
    quote_client,
    atr_by_instrument,
    *,
    now=None,
    db_path=DEFAULT_DB_PATH,
    apply=True,
):
    """Preview or tighten paper stops using validated fresh quotes and supplied ATRs.

    atr_by_instrument keys use 'NSE:SYMBOL'. Values must be positive ATR
    values calculated from completed candles. A missing ATR skips that
    position; a stale/missing quote rejects the whole update before writes.
    """
    if not isinstance(apply, bool):
        raise ValueError("apply must be a boolean.")
    if quote_client is None:
        raise ValueError("A read-only Zerodha quote client is required.")
    if not isinstance(atr_by_instrument, dict):
        raise ValueError("atr_by_instrument must be a mapping.")

    positions = get_paper_positions(db_path)
    if not positions:
        return {"updated": [], "unchanged": [], "skipped": [], "paper_only": True}

    quotes = fetch_paper_position_quotes(
        quote_client, positions, now=now
    )

    # Calculate every proposal before persisting any change. Bad inputs cannot
    # cause a partially updated batch.
    proposals = []
    skipped = []
    for position in positions:
        key = f'{position["exchange"]}:{position["symbol"]}'
        if position["stop_price"] is None:
            skipped.append({"instrument": key, "reason": "INITIAL_STOP_MISSING"})
            if apply:
                record_paper_risk_event(
                    "STOP_SKIPPED", position["symbol"], position["exchange"],
                    position.get("strategy", "UNATTRIBUTED"), "INITIAL_STOP_MISSING",
                    db_path=db_path,
                )
            continue
        strategy = position.get("strategy", "UNATTRIBUTED")
        market_price = quotes[key]["last_price"]

        # A breached hard stop must be honoured even when ATR refresh failed.
        # ATR is only needed to calculate a tighter trailing stop.
        if market_price <= float(position["stop_price"]):
            result = {
                "triggered": True,
                "changed": False,
                "stop_price": float(position["stop_price"]),
                "reason": "STOP_LOSS_TRIGGERED",
            }
        else:
            if key not in atr_by_instrument:
                skipped.append({"instrument": key, "reason": "ATR_MISSING"})
                if apply:
                    record_paper_risk_event(
                        "STOP_SKIPPED", position["symbol"], position["exchange"],
                        strategy, "ATR_MISSING",
                        market_price=market_price,
                        previous_stop=position["stop_price"], db_path=db_path,
                    )
                continue

            config = STRATEGY_TRAILING_CONFIG.get(
                strategy, STRATEGY_TRAILING_CONFIG["UNATTRIBUTED"]
            )
            result = calculate_trailing_stop(
                entry_price=position["average_price"],
                current_price=market_price,
                current_stop=position["stop_price"],
                atr=atr_by_instrument[key],
                **config,
            )
        proposals.append((position, key, quotes[key], result))
        if apply:
            record_paper_risk_event(
                "STOP_CALCULATED", position["symbol"], position["exchange"],
                strategy, result["reason"],
                market_price=quotes[key]["last_price"],
                previous_stop=position["stop_price"],
                proposed_stop=result["stop_price"],
                quote_timestamp=quotes[key]["quote_timestamp"],
                details={"atr": atr_by_instrument.get(key), "triggered": result["triggered"]},
                db_path=db_path,
            )

    updated = []
    unchanged = []
    preview = []
    for position, key, quote, result in proposals:
        if result["triggered"]:
            if not apply:
                unchanged.append({
                    "instrument": key,
                    "stop_price": result["stop_price"],
                    "reason": "STOP_TRIGGERED_PREVIEW_ONLY",
                    "quote_timestamp": quote["quote_timestamp"],
                })
                continue
            exit_quantity = int(position["quantity"])
            exit_fill = float(quote["last_price"])
            execution = _execute_paper_order(
                position["symbol"], position["exchange"], "SELL",
                exit_quantity, exit_fill, fee_rate=0.001,
                db_path=db_path, strategy=position.get("strategy", "UNATTRIBUTED"),
            )
            record_paper_risk_event(
                "STOP_EXIT", position["symbol"], position["exchange"],
                position.get("strategy", "UNATTRIBUTED"),
                "STOP_LOSS_TRIGGERED_AUTOMATIC_PAPER_EXIT",
                market_price=exit_fill, previous_stop=position["stop_price"],
                executed_quantity=exit_quantity,
                realized_pnl=execution["realized_pnl"],
                quote_timestamp=quote["quote_timestamp"],
                details={"order_id": execution["order_id"], "fees": execution["fees"]},
                db_path=db_path,
            )
            updated.append({
                "instrument": key,
                "reason": "AUTOMATIC_PAPER_STOP_EXIT",
                "exit_price": exit_fill,
                "quantity": exit_quantity,
                "order_id": execution["order_id"],
                "realized_pnl": execution["realized_pnl"],
                "quote_timestamp": quote["quote_timestamp"],
            })
            continue
        if not result["changed"]:
            if apply:
                record_paper_risk_event(
                    "STOP_UNCHANGED", position["symbol"], position["exchange"],
                    position.get("strategy", "UNATTRIBUTED"), result["reason"],
                    market_price=quote["last_price"],
                    previous_stop=position["stop_price"],
                    proposed_stop=result["stop_price"],
                    quote_timestamp=quote["quote_timestamp"], db_path=db_path,
                )
            unchanged.append({
                "instrument": key,
                "stop_price": result["stop_price"],
                "reason": result["reason"],
                "quote_timestamp": quote["quote_timestamp"],
            })
            continue

        if not apply:
            preview.append({
                "instrument": key,
                "previous_stop": position["stop_price"],
                "proposed_stop": result["stop_price"],
                "market_price": quote["last_price"],
                "reason": result["reason"],
                "quote_timestamp": quote["quote_timestamp"],
                "strategy": position.get("strategy", "UNATTRIBUTED"),
            })
            continue

        persisted = tighten_position_stop_loss(
            position["symbol"],
            position["exchange"],
            result["stop_price"],
            quote["last_price"],
            db_path,
        )
        record_paper_risk_event(
            "STOP_MODIFIED", position["symbol"], position["exchange"],
            position.get("strategy", "UNATTRIBUTED"), result["reason"],
            market_price=quote["last_price"],
            previous_stop=position["stop_price"],
            proposed_stop=persisted["stop_price"],
            quote_timestamp=quote["quote_timestamp"], db_path=db_path,
        )
        record = {
            "instrument": key,
            "previous_stop": position["stop_price"],
            "current_stop": persisted["stop_price"],
            "market_price": quote["last_price"],
            "reason": result["reason"],
            "quote_timestamp": quote["quote_timestamp"],
            "strategy": position.get("strategy", "UNATTRIBUTED"),
        }
        (updated if persisted["updated"] else unchanged).append(record)

    return {
        "updated": updated,
        "unchanged": unchanged,
        "skipped": skipped,
        "preview": preview,
        "applied": apply,
        "paper_only": True,
        "broker_orders_placed": 0,
    }
