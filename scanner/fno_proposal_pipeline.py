"""Fail-closed F&O option scanner to derivative approval inbox pipeline.

Only long options are eligible. Futures remain research-only. No broker order
or Paper fill is performed here; every proposal remains PENDING for approval.
"""
from __future__ import annotations

from datetime import date, datetime, timezone
from decimal import Decimal, ROUND_FLOOR
from math import isfinite

from paper_trading.instrument_models import PaperInstrument


UTC = timezone.utc


def _aware_timestamp(value, field):
    try:
        stamp = value if isinstance(value, datetime) else datetime.fromisoformat(
            str(value).strip().replace("Z", "+00:00")
        )
    except (TypeError, ValueError):
        raise ValueError(f"{field} must be an ISO timestamp.") from None
    if stamp.tzinfo is None:
        raise ValueError(f"{field} must include a timezone.")
    return stamp.astimezone(UTC)


def _create_option_proposals_from_scan_unlocked(
    scan_result: dict,
    *,
    now: datetime,
    daily_risk: dict,
    approval_db_path=None,
    derivative_db_path=None,
    capability_db_path=None,
    max_quote_age_seconds: int = 10,
    max_daily_risk_age_seconds: int = 120,
) -> dict:
    """Create PENDING long-option proposals after deterministic risk sizing.

    daily_risk must be a current persisted daily P&L snapshot produced by the
    derivative daily-risk tracker from a valid opening-equity baseline/fresh marks.
    Account, open positions and kill-switch state are read directly from the
    derivative Paper ledger, never accepted from the caller.
    """
    from config.capabilities import require_capabilities
    from paper_trading.derivative_ledger import (
        DEFAULT_DB_PATH,
        get_derivative_account,
        get_derivative_daily_risk,
        get_derivative_kill_switch,
        get_derivative_positions,
    )
    from trading_modes.derivative_trade_approval import (
        DerivativeTradeProposal,
        create_derivative_trade_proposal,
        list_derivative_trade_proposals,
    )

    if not isinstance(scan_result, dict) or scan_result.get("research_only") is not True:
        raise ValueError("A research-only F&O scan result is required.")
    if not isinstance(now, datetime) or now.tzinfo is None:
        raise ValueError("now must be a timezone-aware datetime.")
    if not isinstance(daily_risk, dict):
        raise ValueError("A current derivative daily-risk snapshot is required.")
    if isinstance(max_quote_age_seconds, bool) or not isinstance(max_quote_age_seconds, int) or max_quote_age_seconds < 0:
        raise ValueError("max_quote_age_seconds must be a non-negative integer.")
    if isinstance(max_daily_risk_age_seconds, bool) or not isinstance(max_daily_risk_age_seconds, int) or max_daily_risk_age_seconds < 0:
        raise ValueError("max_daily_risk_age_seconds must be a non-negative integer.")

    current = now.astimezone(UTC)
    horizon = str(scan_result.get("horizon", "")).upper()
    if horizon not in {"INTRADAY", "SWING"}:
        raise ValueError("Only INTRADAY and SWING option proposals are supported.")
    source = scan_result.get("data_source")
    if not isinstance(source, str) or "zerodha" not in source.lower():
        raise ValueError("Only Zerodha F&O scan data can create derivative proposals.")
    if not isinstance(daily_risk.get("trading_day"), str):
        raise ValueError("Daily-risk trading_day is required.")

    ledger_path = DEFAULT_DB_PATH if derivative_db_path is None else derivative_db_path
    # The monitor may refresh updated_at during the multi-minute market scan.
    # Compare the actual risk values, but use the persisted timestamp below for
    # freshness. This preserves rejection of forged/changed risk values while
    # avoiding a false mismatch caused only by a routine monitor refresh.
    persisted_risk = get_derivative_daily_risk(daily_risk["trading_day"], ledger_path)
    if persisted_risk is None or any(
        persisted_risk.get(key) != daily_risk.get(key)
        for key in ("trading_day", "daily_pnl", "loss_limit", "breached")
    ):
        raise ValueError("Daily-risk snapshot does not match the persisted Paper ledger record.")

    # The tracker stores updated_at with SQLite CURRENT_TIMESTAMP in UTC,
    # which is intentionally naive; interpret that database field as UTC.
    try:
        pnl_updated = datetime.fromisoformat(str(persisted_risk["updated_at"]))
    except (TypeError, ValueError):
        raise ValueError("Persisted daily-risk timestamp is invalid.") from None
    if pnl_updated.tzinfo is None:
        pnl_updated = pnl_updated.replace(tzinfo=UTC)
    else:
        pnl_updated = pnl_updated.astimezone(UTC)
    pnl_age = (current - pnl_updated).total_seconds()
    if pnl_age < -5 or pnl_age > max_daily_risk_age_seconds:
        raise ValueError("Daily-risk snapshot is stale or future-dated; proposals blocked.")

    # Check freshness before the trading-day boundary so an expired snapshot
    # crossing IST midnight is reported as stale, not merely as yesterday's data.
    from zoneinfo import ZoneInfo
    ist_day = current.astimezone(ZoneInfo("Asia/Kolkata")).date()
    if date.fromisoformat(daily_risk["trading_day"]) != ist_day:
        raise ValueError("Daily-risk snapshot is not for the current IST trading day.")

    cap_kwargs = {} if capability_db_path is None else {"db_path": capability_db_path}
    require_capabilities(
        ("trading.paper", "segment.nfo_options", "strategy.options"),
        **cap_kwargs,
    )
    account = get_derivative_account(ledger_path)
    if account is None:
        raise RuntimeError("Derivative Paper account is not initialized.")
    safety = get_derivative_kill_switch(ledger_path)
    positions = get_derivative_positions(ledger_path)
    if safety["entries_halted"]:
        raise RuntimeError("Derivative Paper entries are halted: " + str(safety["reason"]))
    if len(positions) >= safety["max_open_positions"]:
        raise RuntimeError("Maximum concurrent derivative Paper positions reached.")
    cash = Decimal(str(account["available_cash"]))
    if cash <= 0:
        raise RuntimeError("Derivative Paper account has no available cash.")

    # Active proposals reserve estimated premium cash and a contract slot.
    approval_kwargs = {} if approval_db_path is None else {"db_path": approval_db_path}
    active_proposals = [
        item for item in list_derivative_trade_proposals(state=None, **approval_kwargs)
        if item.get("execution_status") != "EXECUTED"
        and (
            item.get("state") in {"PENDING", "APPROVED"}
            or item.get("execution_status") == "EXECUTING"
        )
    ]
    open_symbols = {str(p.get("symbol") or "").upper() for p in positions}
    active_by_symbol = {}
    reserved_cash = Decimal("0")
    unknown_cash_reservation = False
    for item in active_proposals:
        payload = item.get("proposal") or {}
        active_symbol = str(payload.get("symbol") or "").upper()
        if active_symbol:
            active_by_symbol.setdefault(active_symbol, item)
        try:
            estimated = payload.get("estimated_entry_price")
            if payload.get("instrument_kind") != "OPTION" or estimated is None:
                raise ValueError("missing reservation inputs")
            reserved_cash += (
                Decimal(str(estimated)) * int(payload["lot_size"])
                * int(payload["lots"]) * Decimal("1.001")
            )
        except (TypeError, ValueError, ArithmeticError, KeyError):
            # Legacy active proposals without estimates conservatively reserve
            # all remaining cash rather than allowing over-allocation.
            unknown_cash_reservation = True
    occupied_slots = len(positions) + len(set(active_by_symbol) - open_symbols)
    cash = max(Decimal("0"), cash - reserved_cash)
    if unknown_cash_reservation:
        cash = Decimal("0")

    created, skipped = [], []
    for row in scan_result.get("results", []):
        if not isinstance(row, dict) or row.get("status") != "RESEARCH_CANDIDATE":
            continue
        symbol = str(row.get("contract_symbol") or "").strip().upper()
        try:
            if row.get("recommendation") not in {"BUY CALL", "BUY PUT"}:
                raise ValueError("Only long CALL and PUT option candidates are supported.")
            if not symbol or not str(row.get("underlying") or "").strip():
                raise ValueError("Option contract symbol and underlying are required.")
            quote_at = _aware_timestamp(row.get("quote_timestamp"), "option quote_timestamp")
            quote_age = (current - quote_at).total_seconds()
            if quote_age < -5 or quote_age > max_quote_age_seconds:
                raise ValueError("Option quote is stale or future-dated.")
            expiry = date.fromisoformat(str(row["expiry"]))
            if expiry < current.astimezone(__import__("zoneinfo").ZoneInfo("Asia/Kolkata")).date():
                raise ValueError("Option contract is expired.")
            entry = Decimal(str(row["entry_premium"]))
            stop = Decimal(str(row["premium_stop_loss"]))
            target = Decimal(str(row["premium_target"]))
            lot_size = row["lot_size"]
            if isinstance(lot_size, bool) or not isinstance(lot_size, int) or lot_size <= 1:
                raise ValueError("Option lot_size must be an integer greater than one.")
            strike = Decimal(str(row["strike"]))
            bid, ask = Decimal(str(row["bid"])), Decimal(str(row["ask"]))
            if not all(v.is_finite() and v > 0 for v in (entry, stop, target, strike, bid, ask)):
                raise ValueError("Option premium, strike and quote prices must be finite and positive.")
            if not (stop < entry < target and bid <= ask):
                raise ValueError("Option premium stop, entry, target or bid/ask are invalid.")
            spread = (ask - bid) / entry
            if spread > Decimal("0.02"):
                raise ValueError("Option bid/ask spread exceeds the 2% proposal limit.")
            # Premium candles are supporting evidence. Do not create proposals
            # from an invalid or future-dated candle timestamp.
            candle_at = _aware_timestamp(row.get("premium_candle_timestamp"), "premium_candle_timestamp")
            if (current - candle_at).total_seconds() < -5:
                raise ValueError("Option premium candle is future-dated.")

            instrument = row.get("option_contract")
            if instrument is None:
                raise ValueError("Scanner candidate is missing its validated option contract metadata.")
            kind = getattr(getattr(instrument, "instrument_type", None), "value", getattr(instrument, "instrument_type", None))
            right = getattr(getattr(instrument, "option_type", None), "value", getattr(instrument, "option_type", None))
            if str(kind).upper() != "OPTION" or str(right).upper() not in {"CALL", "PUT"}:
                raise ValueError("Only validated NFO option contract metadata is supported.")
            if str(getattr(instrument, "provider_symbol", "") or getattr(instrument, "symbol", "")).upper() != symbol:
                raise ValueError("Option contract metadata does not match candidate symbol.")
            paper_instrument = PaperInstrument(
                symbol=symbol,
                exchange="NFO",
                kind="OPTION",
                strategy="OPTIONS",
                lot_size=lot_size,
                tick_size=getattr(instrument, "tick_size", Decimal("0.05")),
                underlying=str(row["underlying"]).upper(),
                expiry=expiry,
                strike=strike,
                option_right=str(row["option_type"]).upper(),
                holding_style=horizon,
            )
            paper_instrument.validate_price(stop)

            active = active_by_symbol.get(symbol)
            if active is not None:
                active_payload = active.get("proposal") or {}
                if active_payload.get("holding_style") != horizon:
                    raise ValueError("An active proposal already exists for this contract with a different holding style.")
                created.append({
                    "proposal_id": active["proposal_id"],
                    "state": active["state"],
                    "created_at": active["created_at"],
                    "research_only": True,
                    "execution_performed": False,
                    "reused": True,
                })
                continue

            existing_position = next(
                (p for p in positions if str(p.get("symbol") or "").upper() == symbol),
                None,
            )
            if existing_position is not None and existing_position.get("holding_style") != horizon:
                raise ValueError("An open Paper position already exists for this contract with a different holding style.")
            if occupied_slots >= safety["max_open_positions"] and existing_position is None:
                raise ValueError("Maximum concurrent derivative Paper positions including active proposals reached.")
            if unknown_cash_reservation:
                raise ValueError("An existing active proposal has no estimated entry price; available cash is conservatively reserved.")
            if cash <= 0:
                raise ValueError("Available cash is fully reserved by existing active proposals.")

            per_lot_risk = (entry - stop) * lot_size
            risk_budget = Decimal(str(account["initial_capital"])) * Decimal(str(safety["max_risk_fraction"]))
            lots_by_risk = int((risk_budget / per_lot_risk).to_integral_value(rounding=ROUND_FLOOR))
            per_lot_debit = entry * lot_size * Decimal("1.001")
            lots_by_cash = int((cash / per_lot_debit).to_integral_value(rounding=ROUND_FLOOR))
            lots = min(lots_by_risk, lots_by_cash)
            if lots < 1:
                raise ValueError("Risk budget or available cash cannot support one option lot.")
            if len(positions) >= safety["max_open_positions"]:
                raise ValueError("Maximum concurrent derivative Paper positions reached.")
            proposal = DerivativeTradeProposal(
                instrument=paper_instrument,
                lots=lots,
                stop_price=str(stop),
                target_price=str(target),
                estimated_entry_price=str(entry),
                data_source=source,
                data_as_of=quote_at.isoformat(),
                rationale=(
                    str(row.get("reason") or "F&O scanner directional setup"),
                    f"Option premium risk sizing: {lots} lot(s), {lot_size} units per lot",
                ),
                risk_flags=(
                    "Research-only; long option premium at risk",
                    "Execution requires explicit approval and a fresh quote",
                ),
            )
            kwargs = {} if approval_db_path is None else {"db_path": approval_db_path}
            result = create_derivative_trade_proposal(proposal, **kwargs)
            if result["state"] not in {"PENDING", "APPROVED"}:
                skipped.append({
                    "symbol": symbol,
                    "reason": "Existing proposal is terminal (" + str(result["state"]) + "); no reservation created.",
                })
                continue
            from paper_trading.capital_reservations import reserve_proposal_capital
            try:
                reserve_proposal_capital(
                    result["proposal_id"], "FNO", float(per_lot_debit * lots),
                    db_path=ledger_path,
                )
            except Exception as exc:
                from trading_modes.derivative_trade_approval import fail_unreserved_derivative_proposal
                fail_unreserved_derivative_proposal(
                    result["proposal_id"], str(exc), **kwargs,
                )
                raise ValueError(
                    "Capital reservation failed; proposal was rejected: " + str(exc)
                ) from exc
            created.append(result)
            active_by_symbol[symbol] = {
                "proposal_id": result["proposal_id"],
                "state": result["state"],
                "created_at": result["created_at"],
                "proposal": proposal.to_record(),
            }
            debit_reserved = per_lot_debit * lots
            reserved_cash += debit_reserved
            cash = max(Decimal("0"), cash - debit_reserved)
            if existing_position is None:
                occupied_slots += 1
        except (KeyError, TypeError, ValueError, ArithmeticError) as exc:
            skipped.append({"symbol": symbol or "UNKNOWN", "reason": str(exc)})

    return {
        "created_count": len(created),
        "created": created,
        "skipped": skipped,
        "research_only": True,
        "execution_performed": False,
        "note": "Only long-option proposals passing quote, daily-risk, capability, kill-switch, lot-size, cash and stop-risk checks enter the derivative approval inbox. Futures remain research-only.",
    }


def create_option_proposals_from_scan(
    scan_result: dict,
    *,
    now: datetime,
    daily_risk: dict,
    approval_db_path=None,
    derivative_db_path=None,
    capability_db_path=None,
    max_quote_age_seconds: int = 10,
    max_daily_risk_age_seconds: int = 120,
) -> dict:
    """Serialize reservation calculation and proposal persistence.

    The lock covers reading active reservations, sizing candidates and writing
    proposals, preventing two independent callers from spending the same cash
    or consuming the same contract slots.
    """
    from paper_trading.ledger import DEFAULT_DB_PATH as DEFAULT_PAPER_DB_PATH
    from trading_modes.derivative_trade_approval import derivative_proposal_pipeline_lock

    # Cash and F&O scanners must serialize against the same shared Paper
    # ledger, not independent approval-inbox databases.
    lock_db = DEFAULT_PAPER_DB_PATH if derivative_db_path is None else derivative_db_path
    with derivative_proposal_pipeline_lock(lock_db, lease_seconds=1800):
        return _create_option_proposals_from_scan_unlocked(
            scan_result,
            now=now,
            daily_risk=daily_risk,
            approval_db_path=approval_db_path,
            derivative_db_path=derivative_db_path,
            capability_db_path=capability_db_path,
            max_quote_age_seconds=max_quote_age_seconds,
            max_daily_risk_age_seconds=max_daily_risk_age_seconds,
        )



def run_zerodha_fno_scan_to_approval_inbox(
    *,
    horizon="INTRADAY",
    now,
    daily_risk,
    store=None,
    progress_callback=None,
    approval_db_path=None,
    derivative_db_path=None,
    capability_db_path=None,
    max_quote_age_seconds=10,
    max_daily_risk_age_seconds=120,
):
    """Run the Zerodha F&O scan and serialize its reservation/inbox phase.

    The market scan may run concurrently, but cash/slot sizing and proposal
    persistence are serialized by a database-backed lease. This never approves
    or executes. An abandoned lease expires after its bounded TTL.
    """
    if not isinstance(now, datetime) or now.tzinfo is None:
        raise ValueError("now must be a timezone-aware datetime.")

    from scanner.fno_scanner import scan_zerodha_fno_universe
    scan_result = scan_zerodha_fno_universe(
        horizon=horizon,
        store=store,
        progress_callback=progress_callback,
    )
    # Scanning the full F&O universe can take several minutes. The risk
    # snapshot captured by the worker at cycle start is not suitable for the
    # final 120-second freshness gate. Re-read the persisted tracker record
    # immediately before proposal creation and timestamp validation at this
    # point. Missing/stale records still fail closed in the proposal validator.
    from paper_trading.derivative_ledger import (
        DEFAULT_DB_PATH, get_derivative_daily_risk,
    )
    ledger_path = DEFAULT_DB_PATH if derivative_db_path is None else derivative_db_path
    if not isinstance(daily_risk, dict) or not isinstance(daily_risk.get("trading_day"), str):
        raise ValueError("A current derivative daily-risk snapshot is required.")
    latest_risk = get_derivative_daily_risk(daily_risk["trading_day"], ledger_path)
    if latest_risk is None:
        raise ValueError("Persisted daily-risk snapshot is unavailable; proposals blocked.")
    proposal_now = datetime.now(UTC)
    proposals = create_option_proposals_from_scan(
        scan_result,
        now=proposal_now,
        daily_risk=latest_risk,
        approval_db_path=approval_db_path,
        derivative_db_path=ledger_path,
        capability_db_path=capability_db_path,
        max_quote_age_seconds=max_quote_age_seconds,
        max_daily_risk_age_seconds=max_daily_risk_age_seconds,
    )
    return {
        "scan": {
            "horizon": scan_result.get("horizon"),
            "universe_count": scan_result.get("universe_count", 0),
            "setup_count": scan_result.get("setup_count", 0),
            "candidate_count": scan_result.get("candidate_count", 0),
            "status_counts": scan_result.get("status_counts", {}),
            "rejection_examples": scan_result.get("rejection_examples", {}),
            "error_count": len(scan_result.get("errors", [])),
            "errors": scan_result.get("errors", []),
            "research_only": scan_result.get("research_only") is True,
        },
        "proposals": proposals,
        "approval_required": True,
        "execution_performed": False,
    }
