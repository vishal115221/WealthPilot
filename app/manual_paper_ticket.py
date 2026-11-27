"""General manual NSE cash Paper BUY ticket with mandatory risk validation."""
from datetime import datetime
from zoneinfo import ZoneInfo

import streamlit as st

from config.settings import settings
from trading_modes.runtime_settings import get_operating_mode
from trading_modes.portfolio import get_paper_portfolio
from paper_trading.ledger import DEFAULT_DB_PATH, get_paper_kill_switch
from paper_trading.trade_preview import build_paper_trade_preview

IST = ZoneInfo("Asia/Kolkata")


def render_manual_paper_ticket():
    st.title("Manual Paper Trade")
    segment = st.selectbox("Market segment", ["NSE Cash", "NFO Futures & Options"], key="wp_manual_market_segment")
    if segment == "NFO Futures & Options":
        _render_manual_fno_ticket()
        return
    st.caption(
        "Enter your own NSE cash BUY setup. This creates a simulated Paper fill only; "
        "no live Zerodha order is submitted."
    )
    mode = get_operating_mode(default=settings.operating_mode)
    st.metric("Operating mode", mode)
    if mode != "MANUAL":
        st.error("Manual order entry is available only in MANUAL operating mode.")
        return

    with st.form("wp_manual_paper_ticket"):
        symbol = st.text_input("NSE symbol", placeholder="RELIANCE").strip().upper().removesuffix(".NS")
        side = st.selectbox("Side", ["BUY", "SELL"])
        strategy = st.selectbox("Horizon", ["INTRADAY", "SWING"])
        entry = st.number_input("Entry reference (₹)", min_value=0.01, value=100.0, step=0.05)
        stop = st.number_input("Stop loss (₹)", min_value=0.01, value=95.0, step=0.05)
        target = st.number_input("Target 1 (₹)", min_value=0.01, value=110.0, step=0.05)
        submitted = st.form_submit_button("Validate manual Paper trade")

    if submitted:
        st.session_state["wp_manual_paper_setup"] = {
            "symbol": symbol,
            "strategy": strategy,
            "side": side,
            "entry_reference": float(entry),
            "stop_loss": float(stop),
            "target_1": float(target),
            "target_2": None,
            "setup_status": "ELIGIBLE_FOR_PAPER_RISK_REVIEW",
        }
        st.session_state.pop("wp_manual_paper_preview", None)

    setup = st.session_state.get("wp_manual_paper_setup")
    if not setup:
        st.info("Enter a symbol and proposed levels, then validate the setup.")
        return
    if not setup["symbol"]:
        st.error("Enter a valid NSE symbol.")
        return
    if setup.get("side", "BUY") == "BUY" and not (0 < setup["stop_loss"] < setup["entry_reference"] < setup["target_1"]):
        st.error("For a BUY, levels must satisfy: stop loss < entry < target.")
        return

    if setup.get("side", "BUY") == "SELL":
        portfolio = get_paper_portfolio(DEFAULT_DB_PATH)
        positions = [p for p in portfolio.get("positions", []) if p.get("exchange") == "NSE"]
        if not positions:
            st.info("No open NSE cash Paper positions are available to sell.")
            return
        by_label = {f"{p['symbol']} · {p['quantity']} shares": p for p in positions}
        selected = st.selectbox("Open Paper position", list(by_label))
        position = by_label[selected]
        qty = st.number_input("Shares to sell", min_value=1, max_value=int(position["quantity"]), value=int(position["quantity"]), step=1)
        st.caption("SELL only reduces or closes an existing long Paper position. Short selling is disabled.")
        confirmed_sell = st.checkbox("I explicitly approve this NSE SELL in Paper mode only.", key="wp_manual_cash_sell_confirm")
        if st.button("Execute Manual Paper SELL", type="primary", disabled=not confirmed_sell, key="wp_manual_cash_sell_execute"):
            try:
                from brokers.zerodha.client import get_authenticated_client
                from paper_trading.safe_execution import execute_manual_cash_paper_sell
                result = execute_manual_cash_paper_sell(
                    position["symbol"], int(qty), quote_client=get_authenticated_client(),
                    db_path=DEFAULT_DB_PATH, explicit_user_action=True,
                )
                st.success(f"Paper SELL filled: {result['quantity']} {position['symbol']} at ₹{result['execution_price']:.2f}. Order #{result['order_id']}.")
                st.rerun()
            except Exception as exc:
                st.error(f"Paper SELL was not executed: {type(exc).__name__}: {exc}")
        return

    st.subheader("Paper risk validation")
    if st.button("Refresh Paper risk data", key="wp_manual_refresh_risk"):
        try:
            from brokers.zerodha.client import get_authenticated_client
            from paper_trading.daily_pnl_tracker import capture_opening_baseline, update_daily_pnl
            client = get_authenticated_client()
            portfolio = get_paper_portfolio(DEFAULT_DB_PATH)
            daily = portfolio.get("daily_pnl") if portfolio.get("available") else None
            today = datetime.now(IST).date().isoformat()
            if not isinstance(daily, dict) or daily.get("trading_day") != today or not daily.get("baseline_at"):
                capture_opening_baseline(client, db_path=DEFAULT_DB_PATH)
            update_daily_pnl(client, db_path=DEFAULT_DB_PATH)
            st.success("Paper daily P&L refreshed.")
        except Exception as exc:
            st.error(f"Risk data refresh failed: {type(exc).__name__}: {exc}")

    portfolio = get_paper_portfolio(DEFAULT_DB_PATH)
    preview = build_paper_trade_preview(
        setup,
        symbol=setup["symbol"],
        account=portfolio.get("account") if portfolio.get("available") else None,
        positions=portfolio.get("positions", []),
        daily_pnl=portfolio.get("daily_pnl"),
        safety=get_paper_kill_switch(DEFAULT_DB_PATH),
        derivative_positions=portfolio.get("derivative_positions", []),
        now=datetime.now(IST),
        strategy=setup["strategy"],
    )
    st.session_state["wp_manual_paper_preview"] = preview
    st.write({
        "Symbol": setup["symbol"],
        "Preview status": preview["preview_status"],
        "Auto-sized quantity": preview["quantity"],
        "Entry": preview["entry_price"],
        "Stop loss": preview["stop_loss"],
        "Target": preview["target_1"],
        "Estimated total risk (₹)": preview["estimated_total_risk"],
        "Required cash (₹)": preview["required_cash"],
        "Reason": preview["reason"],
    })

    if preview["preview_status"] != "READY_FOR_EXPLICIT_PAPER_APPROVAL":
        st.error("Order blocked. Correct the issue or refresh risk data. Safety checks cannot be bypassed.")
        return

    st.warning("This is a simulated BUY. Confirm only if you accept the displayed entry, stop, quantity and risk.")
    confirmed = st.checkbox("I explicitly approve this NSE BUY in Paper mode only.", key="wp_manual_paper_confirm")
    if st.button("Execute Manual Paper BUY", type="primary", disabled=not confirmed, key="wp_manual_paper_execute"):
        try:
            from brokers.zerodha.client import get_authenticated_client
            from paper_trading.safe_execution import execute_approved_paper_order
            result = execute_approved_paper_order(
                symbol=setup["symbol"],
                exchange="NSE",
                quantity=preview["quantity"],
                entry_price=preview["entry_price"],
                stop_price=preview["stop_loss"],
                quote_client=get_authenticated_client(),
                db_path=DEFAULT_DB_PATH,
                strategy=setup["strategy"],
                explicit_user_action=True,
            )
            st.success(
                f"Paper BUY recorded: {result['quantity']} {setup['symbol']} "
                f"at ₹{result['execution_price']:.2f}. Order #{result['order_id']}."
            )
            st.session_state.pop("wp_manual_paper_setup", None)
            st.session_state.pop("wp_manual_paper_preview", None)
            st.session_state["wp_manual_paper_confirm"] = False
            st.rerun()
        except Exception as exc:
            st.error(f"Paper order was not executed: {type(exc).__name__}: {exc}")


def _load_manual_fno_positions(db_path=DEFAULT_DB_PATH):
    """Initialize the shared derivative schema before the page reads positions."""
    from paper_trading.derivative_ledger import (
        initialize_derivative_ledger,
        get_derivative_positions,
    )

    initialize_derivative_ledger(None, db_path=db_path)
    return get_derivative_positions(db_path)


def _render_manual_fno_ticket():
    """Manual long-only NFO Paper entry and position-reducing exit ticket."""
    st.caption("NFO futures and options use contract lots and fresh bid/ask quotes. SELL only reduces an existing long.")
    from instruments.store import InstrumentStore
    from instruments.models import InstrumentType, OptionType
    from paper_trading.instrument_models import PaperInstrument

    try:
        # This lookup happens during rendering, before the Execute button.
        open_positions = _load_manual_fno_positions(DEFAULT_DB_PATH)
    except Exception as exc:
        st.error(
            "NFO Paper positions could not be loaded because the shared Paper "
            f"ledger is not ready: {type(exc).__name__}: {exc}"
        )
        st.caption(
            "Initialize the existing NSE Cash Paper account first. No separate "
            "F&O account or automatic capital allocation will be created."
        )
        return

    store = InstrumentStore()
    contracts = store.list_instruments(market="INDIA", exchange="NFO", active_only=True)
    today = datetime.now(IST).date()
    eligible = [
        item for item in contracts
        if item.instrument_type in (InstrumentType.FUTURE, InstrumentType.OPTION)
        and item.expiry is not None and item.expiry >= today
        and item.provider_symbol
    ]
    if not eligible:
        st.warning("No active unexpired NFO contracts found. Refresh the NFO instrument catalogue first.")
        return

    labels = {}
    for item in eligible:
        label = f"{item.provider_symbol} · {item.instrument_type.value} · {item.expiry}"
        if item.instrument_type == InstrumentType.OPTION:
            label += f" · {item.strike} {item.option_type.value}"
        labels[label] = item
    selected_label = st.selectbox("NFO contract", list(labels), key="wp_manual_nfo_contract")
    selected = labels[selected_label]
    side = st.selectbox("Order side", ["BUY", "SELL"], key="wp_manual_nfo_side")
    lots = st.number_input("Lots", min_value=1, max_value=100, value=1, step=1, key="wp_manual_nfo_lots")
    stop = None
    if side == "BUY":
        stop = st.number_input(
            "Protective stop PRICE (₹ per unit)",
            min_value=0.05, value=0.05, step=0.05,
            help="Enter an absolute NFO contract price, not a ₹ distance from entry. "
                 "For a BUY, it must be below the live simulated ASK fill and aligned to the contract tick size.",
            key="wp_manual_nfo_stop",
        )
        st.caption("The order is rejected unless the stop is below the live fill, tick-aligned, and within the configured per-position loss limit.")
    target = None
    if selected.instrument_type == InstrumentType.OPTION and side == "BUY":
        target_value = st.number_input("Target PRICE (₹ per unit, optional; 0 = none)", min_value=0.0, value=0.0, step=0.05, key="wp_manual_nfo_target")
        target = target_value if target_value > 0 else None
    margin = None
    futures_buy_ready = False
    if selected.instrument_type == InstrumentType.FUTURE and side == "BUY":
        from config.capabilities import get_capability
        futures_capability = get_capability("strategy.futures")
        futures_buy_ready = bool(futures_capability.get("effective_enabled"))
        if not futures_buy_ready:
            st.error(
                "Futures BUY is currently locked by WealthPilot's capability policy: "
                + str(futures_capability.get("effective_blocked_reason") or "strategy.futures is not PAPER_READY")
            )
            st.caption("A manually entered margin estimate cannot override this safety lock.")
        else:
            margin = st.number_input(
                "User-entered estimated margin per lot (₹)",
                min_value=1.0, value=10000.0, step=500.0,
                help="This value is only a Paper-ledger reserve estimate. It is not verified against Zerodha or exchange SPAN/exposure margin.",
                key="wp_manual_nfo_margin",
            )
            st.warning(
                "Margin is not exchange-verified. Do not treat this estimate as the funds required "
                "to carry the contract. Futures entry remains blocked unless the capability policy is PAPER_READY."
            )
    instrument = PaperInstrument(
        symbol=selected.provider_symbol,
        exchange="NFO",
        kind="FUTURE" if selected.instrument_type == InstrumentType.FUTURE else "OPTION",
        strategy="FUTURES" if selected.instrument_type == InstrumentType.FUTURE else "OPTIONS",
        lot_size=int(selected.lot_size),
        tick_size=selected.tick_size,
        underlying=selected.underlying_symbol,
        expiry=selected.expiry,
        strike=selected.strike,
        option_right=selected.option_type.value if selected.option_type else None,
        holding_style="SWING",
    )
    st.write({
        "Contract": instrument.contract_key,
        "Lot size": instrument.lot_size,
        "Total units": instrument.validate_lot_quantity(int(lots)),
        "Expiry": instrument.expiry.isoformat(),
        "Side": side,
    })
    if side == "SELL":
        matching = [p for p in open_positions if p.get("contract_key") == instrument.contract_key]
        if not matching:
            st.error("No matching long Paper derivative position exists. Short selling is disabled.")
            return
        if int(lots) > int(matching[0]["lots"]):
            st.error("SELL lots cannot exceed the open long position.")
            return
    st.warning("Manual NFO Paper orders use live read-only quotes for simulated fills. No broker order is sent.")
    confirmed = st.checkbox("I explicitly approve this NFO Paper order only.", key="wp_manual_nfo_confirm")
    can_submit = confirmed and not (
        selected.instrument_type == InstrumentType.FUTURE
        and side == "BUY" and not futures_buy_ready
    )
    if st.button("Execute Manual NFO Paper Order", type="primary", disabled=not can_submit, key="wp_manual_nfo_execute"):
        try:
            from brokers.zerodha.client import get_authenticated_client
            client = get_authenticated_client()
            initialize_derivative_ledger(None, db_path=DEFAULT_DB_PATH)
            quote_key = "NFO:" + instrument.symbol
            raw = client.quote([quote_key]).get(quote_key)
            if not isinstance(raw, dict):
                raise RuntimeError("Zerodha did not return a quote for this contract.")
            depth = raw.get("depth") or {}
            buys, sells = depth.get("buy") or [], depth.get("sell") or []
            if not buys or not sells:
                raise RuntimeError("A two-sided bid/ask market is required for a Paper fill.")
            quote = {
                "bid": buys[0].get("price"),
                "ask": sells[0].get("price"),
                "timestamp": raw.get("timestamp") or raw.get("last_trade_time"),
            }
            from paper_trading.derivative_execution import execute_derivative_paper_order
            result = execute_derivative_paper_order(
                instrument, side=side, lots=int(lots), quote=quote,
                now=datetime.now(IST), stop_price=float(stop),
                target_price=target, futures_margin_per_lot=margin,
                db_path=DEFAULT_DB_PATH,
            )
            st.success(
                f"NFO Paper {result['side']} FILLED: {result['lots']} lot(s), "
                f"{result['quantity']} units at ₹{result['fill_price']:.2f}. "
                f"Order #{result['order_id']}."
            )
            st.rerun()
        except Exception as exc:
            st.error(f"NFO Paper order was not executed: {type(exc).__name__}: {exc}")
