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
