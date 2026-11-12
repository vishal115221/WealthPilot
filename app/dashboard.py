"""Streamlit research dashboard."""
import pandas as pd
import plotly.express as px
import streamlit as st

from backtesting.engine import run_backtest
from config.settings import settings
from data.market_data import fetch_history
from scanner.scanner import scan_watchlist

st.set_page_config(page_title="WealthPilot", page_icon="📈", layout="wide")
st.title("📈 WealthPilot")
st.caption("Market research and paper-trading prototype — no live orders.")

with st.sidebar:
    st.header("Configuration")
    st.metric("Mode", settings.trading_mode)
    st.metric("Research capital", f"₹{settings.initial_capital_inr:,.0f}")
    market = st.selectbox("Market", ["India", "US"])
    default_symbols = ["RELIANCE.NS", "TCS.NS", "INFY.NS"] if market == "India" else ["NVDA", "AMZN", "AMD"]
    symbols_text = st.text_area("Watchlist (one symbol per line)", "\n".join(default_symbols))
    symbols = [s.strip() for s in symbols_text.splitlines() if s.strip()]
    selected_symbol = st.selectbox("Backtest symbol", symbols or default_symbols)

st.subheader("Watchlist scanner")
if st.button("Scan watchlist", type="primary"):
    with st.spinner("Fetching historical data and calculating indicators..."):
        results = scan_watchlist(symbols)
    st.dataframe(pd.DataFrame(results), use_container_width=True)

st.divider()
st.subheader("Historical research / sample backtest")
if st.button("Run backtest"):
    try:
        with st.spinner(f"Downloading history for {selected_symbol}..."):
            prices = fetch_history(selected_symbol, period="2y", interval="1d")
            result = run_backtest(prices, initial_capital=settings.initial_capital_inr)
        c1, c2, c3 = st.columns(3)
        c1.metric("Final equity", f"₹{result['final_equity']:,.2f}")
        c2.metric("Total return", f"{result['total_return_pct']:.2f}%")
        c3.metric("Max drawdown", f"{result['max_drawdown_pct']:.2f}%")
        st.caption(f"Trade events: {result['trade_events']}. Illustrative historical simulation only.")
        curve = result["equity_curve"].rename("Equity").reset_index()
        st.plotly_chart(px.line(curve, x=curve.columns[0], y="Equity", title="Backtest equity curve"), use_container_width=True)
    except Exception as exc:
        st.error(f"Could not complete backtest: {exc}")

st.info("Data provider: Yahoo Finance via yfinance. Data may be delayed, incomplete, or unavailable. Verify independently.")
