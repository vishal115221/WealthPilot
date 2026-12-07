"""WealthPilot dark dashboard — Release 1.3 input, table and date contrast fixes."""

from pathlib import Path
import sys

# Ensure repository-root packages resolve regardless of the directory used to launch Streamlit.
PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

import pandas as pd
import plotly.express as px
import plotly.graph_objects as go
import streamlit as st

from backtesting.engine import run_backtest
from config.settings import settings
from trading_modes.runtime_settings import (
    get_operating_mode, set_operating_mode, get_runtime_settings_audit,
)
from config.capabilities import (
    list_capabilities, set_capability_enabled, require_capabilities, CapabilityError,
)
from ai_layer.budget import (
    DEFAULT_DB_PATH as PROJECT_BUDGET_DB_PATH,
    ProjectBudget,
    ProjectBudgetExceededError,
)
from ai_layer.service import AIResearchService
from ai_layer.ollama_provider import OllamaProvider
from ai_layer.gemini_provider import GeminiProvider
from ai_layer.hybrid_provider import HybridProvider
from ai_layer.scanner_context import (
    build_scanner_research_context,
    build_intraday_research_context,
)
from data.market_data import fetch_history
from scanner.scanner import scan_watchlist
from scanner.evaluation import evaluate_scanner_history
from trading_modes.portfolio import get_live_portfolio, get_paper_portfolio
from paper_trading.ledger import (
    DEFAULT_DB_PATH as PAPER_DB_PATH,
    get_paper_kill_switch,
    set_paper_kill_switch,
    adjust_paper_capital,
    get_paper_risk_audit,
)
from paper_trading.execution import get_aggregate_open_risk, get_paper_positions
from paper_trading.trailing_stop_service import update_paper_trailing_stops
from data.zerodha_trailing_atr import build_paper_position_atrs
from instruments.store import InstrumentStore
from instruments.importers.zerodha import ZerodhaInstrumentImporter
from data.zerodha_intraday import fetch_intraday_candles
from scanner.intraday import add_intraday_indicators, classify_intraday_setup
from ai_layer.market_analyst.service import MarketAnalyst
from ai_layer.gemini_vision_provider import GeminiVisionProvider
from scanner.signal_adapters import list_strategy_adapters
from app.strategy_lab import render_strategy_lab
from app.manual_paper_ticket import render_manual_paper_ticket

def capability_active(*capability_ids):
    """Return whether a dashboard action is currently available by capability policy."""
    try:
        require_capabilities(capability_ids)
        return True
    except CapabilityError:
        return False


try:
    from brokers.zerodha.snapshot_store import (
        DEFAULT_DB_PATH,
        get_all_snapshots,
        initialize_database,
        get_worker_health,
        get_archived_live_orders,
        get_archived_live_trades,
    )
    from brokers.zerodha.monitoring import get_freshness_status
    MONITORING_AVAILABLE = True
except Exception:
    DEFAULT_DB_PATH = Path("data/wealthpilot.db")
    MONITORING_AVAILABLE = False


st.set_page_config(
    page_title="WealthPilot",
    page_icon="📈",
    layout="wide",
    initial_sidebar_state="expanded",
)

# Global theme and explicit contrast for sidebar navigation and data tables.
st.markdown("""
<style>
:root {
    --wp-bg: #101824;
    --wp-sidebar: #141f2d;
    --wp-panel: #1b2939;
    --wp-panel-hover: #24384c;
    --wp-border: #304155;
    --wp-text: #edf3fa;
    --wp-muted: #aab9ca;
    --wp-green: #45d6a0;
    --wp-red: #ff6b78;
}
.stApp { background: var(--wp-bg); color: var(--wp-text); }
[data-testid="stHeader"] { background: rgba(16,24,36,.96); }
[data-testid="stSidebar"] {
    background: var(--wp-sidebar);
    border-right: 1px solid var(--wp-border);
}
[data-testid="stSidebar"] [data-testid="stMarkdownContainer"] p,
[data-testid="stSidebar"] [data-testid="stCaptionContainer"] {
    color: var(--wp-muted) !important;
}
h1, h2, h3, h4 { color: var(--wp-text) !important; letter-spacing: -.02em; }
p, label, [data-testid="stMarkdownContainer"] {
    color: var(--wp-text);
}
.wp-muted { color: var(--wp-muted) !important; font-size: .88rem; margin-top: -.55rem; }
.wp-pill {
    display:inline-block; padding:5px 10px; border-radius:999px;
    font-size:.72rem; font-weight:700; background:#203d37;
    color:#75e7bb !important; border:1px solid #326b5b;
}

/* Sidebar navigation: high-contrast labels and a teal selected state. */
[data-testid="stSidebar"] div[role="radiogroup"] {
    gap: 5px;
}
[data-testid="stSidebar"] div[role="radiogroup"] label {
    background: transparent !important;
    border: 1px solid transparent !important;
    border-radius: 9px !important;
    padding: 7px 10px !important;
    min-height: 36px;
}
[data-testid="stSidebar"] div[role="radiogroup"] label p,
[data-testid="stSidebar"] div[role="radiogroup"] label span {
    color: #dce6f2 !important;
    font-weight: 500 !important;
}
[data-testid="stSidebar"] div[role="radiogroup"] label:has(input:checked) {
    background: #203d3a !important;
    border: 1px solid #367c68 !important;
}
[data-testid="stSidebar"] div[role="radiogroup"] label:has(input:checked) p,
[data-testid="stSidebar"] div[role="radiogroup"] label:has(input:checked) span {
    color: #75e7bb !important;
    font-weight: 700 !important;
}
[data-testid="stSidebar"] div[role="radiogroup"] label [data-testid="stMarkdownContainer"] p {
    color: inherit !important;
}

/* Cards and metrics. */
[data-testid="stMetric"] {
    background: var(--wp-panel);
    border: 1px solid var(--wp-border);
    border-radius: 12px;
    padding: 14px 16px;
}
[data-testid="stMetricLabel"] { color: var(--wp-muted) !important; }
[data-testid="stMetricValue"] { color: var(--wp-text) !important; }
/* Keep full currency balances visible in dashboard metric cards. */
[data-testid="stMetricValue"] div {
    font-size: clamp(1.25rem, 1.8vw, 1.75rem) !important;
    line-height: 1.2 !important;
    white-space: nowrap !important;
    overflow: visible !important;
    text-overflow: clip !important;
}
[data-testid="stMetricDelta"] { color: var(--wp-muted) !important; }

/* Inputs and buttons. */
div.stButton > button {
    background: #1d4b42 !important;
    color: #eafff6 !important;
    border: 1px solid #3b806d !important;
    border-radius: 9px !important;
    font-weight: 600 !important;
    min-height: 40px;
}
div.stButton > button:hover {
    background: #286452 !important;
    color: #ffffff !important;
    border-color: var(--wp-green) !important;
}
div[data-baseweb="select"] > div,
div[data-baseweb="input"] > div,
div[data-baseweb="textarea"] > div {
    background: var(--wp-panel) !important;
    border-color: var(--wp-border) !important;
}
div[data-baseweb="select"] *,
div[data-baseweb="input"] *,
div[data-baseweb="textarea"] * {
    color: var(--wp-text) !important;
}
hr { border-color: var(--wp-border) !important; }

/* Budget Settings: keep native table headers and expander labels readable
   against the dashboard's dark theme. */
[data-testid="stDataFrame"] [role="columnheader"],
[data-testid="stDataFrame"] [role="columnheader"] *,
[data-testid="stTable"] thead th,
[data-testid="stTable"] thead th * {
    background-color: #26384c !important;
    color: #edf3fa !important;
}
[data-testid="stExpander"] details,
[data-testid="stExpander"] details > summary,
[data-testid="stExpander"] details > summary p,
[data-testid="stExpander"] details > summary span,
[data-testid="stExpander"] details > summary svg {
    background: var(--wp-panel) !important;
    color: #edf3fa !important;
    fill: #edf3fa !important;
}
[data-testid="stExpander"] details {
    border: 1px solid var(--wp-border) !important;
    border-radius: 10px !important;
}
[data-testid="stExpander"] details > summary:hover {
    background: var(--wp-panel-hover) !important;
}
div[data-testid="stFormSubmitButton"] button,
div[data-testid="stFormSubmitButton"] button p {
    background: #1d4b42 !important;
    color: #eafff6 !important;
    -webkit-text-fill-color: #eafff6 !important;
    border: 1px solid #3b806d !important;
    border-radius: 9px !important;
}

/* Alerts: dark surfaces with readable text. */
[data-testid="stAlert"],
[data-testid="stAlert"] > div,
div[data-baseweb="notification"] {
    background: #1b2939 !important;
    color: #edf3fa !important;
    border: 1px solid #40546b !important;
    border-radius: 10px !important;
}
[data-testid="stAlert"] *,
div[data-baseweb="notification"] * {
    color: #edf3fa !important;
}
[data-testid="stAlert"] svg,
div[data-baseweb="notification"] svg {
    fill: #aab9ca !important;
    color: #aab9ca !important;
}

/* Streamlit chat composer uses its own test id and is not covered by
   the standard text-input selectors below. Keep typed text and placeholder visible. */
[data-testid="stChatInput"] textarea,
[data-testid="stChatInput"] textarea:focus,
[data-testid="stChatInput"] textarea::placeholder {
    color: #edf3fa !important;
    -webkit-text-fill-color: #edf3fa !important;
    caret-color: #45d6a0 !important;
    opacity: 1 !important;
}
[data-testid="stChatInput"] > div,
[data-testid="stChatInput"] div[data-baseweb="textarea"] {
    background-color: #1b2939 !important;
    border-color: #40546b !important;
}
[data-testid="stChatInput"] button {
    color: #edf3fa !important;
}
/* Explicitly style the actual textarea/input element, not only its wrapper. */
[data-testid="stTextArea"] textarea,
div[data-baseweb="textarea"] textarea,
[data-testid="stTextInput"] input,
div[data-baseweb="input"] input {
    background-color: #1b2939 !important;
    color: #edf3fa !important;
    -webkit-text-fill-color: #edf3fa !important;
    caret-color: #45d6a0 !important;
    border: 1px solid #40546b !important;
}
[data-testid="stTextArea"] textarea::placeholder,
div[data-baseweb="textarea"] textarea::placeholder,
[data-testid="stTextInput"] input::placeholder {
    color: #aab9ca !important;
    -webkit-text-fill-color: #aab9ca !important;
    opacity: 1 !important;
}
[data-testid="stCaptionContainer"] p {
    color: #aab9ca !important;
}

/* Streamlit dataframe container and toolbar. Cell colours are also set via Styler. */
[data-testid="stDataFrame"] {
    border: 1px solid var(--wp-border) !important;
    border-radius: 10px !important;
    overflow: hidden !important;
}
[data-testid="stDataFrame"] [data-testid="glideDataEditor"] {
    background: var(--wp-panel) !important;
}
</style>
""", unsafe_allow_html=True)


def money(value):
    try:
        return f"₹{float(value):,.2f}"
    except (TypeError, ValueError):
        return "—"


def display_table(data, *, height=None):
    """Render a styled, horizontally scrollable table with aligned values."""
    frame = data if isinstance(data, pd.DataFrame) else pd.DataFrame(data)
    if frame.empty:
        st.caption("No records to display.")
        return

    numeric_columns = frame.select_dtypes(include="number").columns.tolist()
    styled = (
        frame.style
        .format(precision=2, na_rep="—")
        .set_properties(**{
            "background-color": "#1b2939",
            "color": "#edf3fa",
            "border": "1px solid #40546b",
            "padding": "8px 10px",
            "white-space": "nowrap",
            "vertical-align": "middle",
        })
        .set_properties(
            subset=numeric_columns,
            **{"text-align": "right", "font-variant-numeric": "tabular-nums"},
        )
        .set_table_styles([
            {
                "selector": "th",
                "props": [
                    ("background-color", "#26384c"),
                    ("color", "#ffffff"),
                    ("font-weight", "700"),
                    ("border", "1px solid #40546b"),
                    ("padding", "9px 10px"),
                    ("text-align", "left"),
                    ("white-space", "nowrap"),
                    ("vertical-align", "middle"),
                ],
            },
            {
                "selector": "td",
                "props": [
                    ("background-color", "#1b2939"),
                    ("color", "#edf3fa"),
                    ("border", "1px solid #40546b"),
                    ("padding", "8px 10px"),
                ],
            },
            {
                "selector": "table",
                "props": [
                    ("background-color", "#1b2939"),
                    ("border-collapse", "collapse"),
                    ("width", "100%"),
                ],
            },
        ])
    )
    # Streamlit's dataframe provides a horizontal scrollbar for wide tables;
    # the static st.table layout clipped the rightmost analytics columns.
    st.dataframe(
        styled,
        use_container_width=True,
        hide_index=True,
        height=height if height is not None else "content",
    )


def read_local_account_state():
    """Read SQLite only; never calls Zerodha endpoints."""
    if not MONITORING_AVAILABLE:
        return {}, None, "Zerodha monitoring modules are unavailable."
    try:
        # Ensure a fresh local database has the archive and health tables
        # before dashboard read paths query them. This is schema-only;
        # it does not authenticate or call Zerodha.
        initialize_database()
        return get_all_snapshots(), get_worker_health(), None
    except Exception as exc:
        return {}, None, str(exc)


def get_freshness_rows(snapshots):
    rows = []
    for dataset, snapshot in snapshots.items():
        record = {**snapshot, "dataset": dataset}
        try:
            freshness = get_freshness_status(record)
        except Exception:
            freshness = {"status": "UNKNOWN", "age_seconds": None}
        rows.append({
            "Dataset": dataset.title(),
            "Snapshot": snapshot.get("status", "UNKNOWN"),
            "Freshness": freshness["status"],
            "Age (sec)": freshness["age_seconds"],
            "Last successful sync": snapshot.get("last_good_at") or "Never",
            "Failures": snapshot.get("consecutive_failures", 0),
        })
    return rows


def page_header(title, subtitle):
    st.title(title)
    st.markdown(
        f'<div class="wp-muted">{subtitle}</div>',
        unsafe_allow_html=True,
    )


def prepare_cash_proposals_from_scan(scan_result):
    """Move a completed full-market research scan into the human approval inbox.

    The proposal service performs fresh central Paper sizing and reservation;
    this dashboard action never approves or executes a trade.
    """
    from datetime import datetime
    from zoneinfo import ZoneInfo
    from scanner.opportunity_pipeline import create_proposals_from_scan

    mode = get_operating_mode(default=settings.operating_mode)
    if mode != "SEMI_AUTOMATED":
        raise RuntimeError("Switch to SEMI_AUTOMATED mode before preparing approval proposals.")
    portfolio = get_paper_portfolio(PAPER_DB_PATH)
    if not portfolio.get("available"):
        raise RuntimeError("Initialize the Paper account before preparing proposals.")
    daily_pnl = portfolio.get("daily_pnl")
    if not isinstance(daily_pnl, dict):
        raise RuntimeError("A current Paper daily P&L snapshot is required; refresh Paper risk first.")
    return create_proposals_from_scan(
        scan_result,
        preview_context={
            "daily_pnl": daily_pnl,
            "now": datetime.now(ZoneInfo("Asia/Kolkata")),
        },
        paper_db_path=PAPER_DB_PATH,
    )


def plot_style(fig, height=380):
    fig.update_layout(
        height=height,
        paper_bgcolor="#1b2939",
        plot_bgcolor="#1b2939",
        font={"color": "#dce6f2"},
        margin={"l": 12, "r": 12, "t": 45, "b": 12},
        xaxis={
            "gridcolor": "#304155",
            "zerolinecolor": "#304155",
            "tickfont": {"color": "#dce6f2"},
            "title_font": {"color": "#dce6f2"},
            "showticklabels": True,
        },
        yaxis={
            "gridcolor": "#304155",
            "zerolinecolor": "#304155",
            "tickfont": {"color": "#dce6f2"},
            "title_font": {"color": "#dce6f2"},
            "showticklabels": True,
        },
    )
    return fig


# Sidebar navigation.
with st.sidebar:
    st.markdown("""
    <div style="display:flex;align-items:center;gap:10px;padding:8px 0 14px">
      <div style="background:#203d4c;border-radius:10px;padding:9px;color:#45d6a0;font-size:22px">↗</div>
      <div>
        <div style="font-size:21px;font-weight:800;color:#edf3fa">WealthPilot</div>
        <div style="font-size:10px;letter-spacing:1.2px;color:#aab9ca">TRADING INTELLIGENCE</div>
      </div>
    </div>
    """, unsafe_allow_html=True)
    selected_mode = st.selectbox(
        "Portfolio view",
        ["PAPER", "LIVE"],
        index=0,
        key="wp_portfolio_mode",
        help=(
            "Changes which account data is displayed. LIVE is read-only and "
            "does not enable live order execution."
        ),
    )
    if selected_mode == "PAPER":
        st.markdown(
            '<span class="wp-pill">PAPER PORTFOLIO</span>',
            unsafe_allow_html=True,
        )
    else:
        st.markdown(
            '<span class="wp-pill">LIVE PORTFOLIO · READ ONLY</span>',
            unsafe_allow_html=True,
        )
        st.caption("Live order execution remains disabled.")

    st.divider()
    st.caption("ENTRY OPERATING MODE")
    try:
        active_operating_mode = get_operating_mode(default=settings.operating_mode)
        chosen_operating_mode = st.selectbox(
            "New-entry authorization",
            ["MANUAL", "SEMI_AUTOMATED", "FULLY_AUTOMATED"],
            index=["MANUAL", "SEMI_AUTOMATED"].index(active_operating_mode),
            key="wp_operating_mode",
            help=(
                "MANUAL requires direct user action. SEMI_AUTOMATED allows "
                "Paper entries only after an approved proposal. Fully automated "
                "execution is locked."
            ),
        )
        if chosen_operating_mode != active_operating_mode:
            try:
                set_operating_mode(chosen_operating_mode, actor="dashboard")
            except ValueError as exc:
                st.warning(str(exc))
                st.session_state["wp_operating_mode"] = active_operating_mode
            else:
                st.success(f"Operating mode changed to {chosen_operating_mode}.")
                st.rerun()
        st.caption(
            "MANUAL and SEMI_AUTOMATED are selectable. FULLY_AUTOMATED is visible but locked until its autonomous pipeline passes validation. Live execution remains separately disabled."
        )
    except Exception as exc:
        st.error(f"Operating mode could not be loaded safely: {exc}")
    st.divider()
    st.caption("NAVIGATION")
    pages = [
        "Market", "AI Analyst", "News & Events", "Trading", "Settings",
    ]
    selected_page = st.radio(
        "Navigation",
        pages,
        index=0,
        label_visibility="collapsed",
        key="wealthpilot_navigation",
    )
    st.divider()
    st.caption("ACCOUNT CONFIGURATION")
    st.metric("Configured research capital", money(settings.initial_capital_inr))
    st.caption("Configuration value only — not verified broker funds.")
    st.caption("Market scope: Indian equities")
    st.caption("Broker integration: Zerodha")
    st.caption("Portfolio selector changes displayed data only; live execution stays disabled.")


def render_dashboard():
    if selected_mode == "PAPER":
        page_header(
            "Paper Trading Overview",
            "Simulated account performance. Broker balances and live orders are not shown.",
        )
        portfolio = get_paper_portfolio()
        if not portfolio["available"]:
            st.info(portfolio["reason"])
            st.metric("Configured paper starting capital", money(settings.initial_capital_inr))
            return

        account = portfolio["account"]
        a, b, c, d, e = st.columns(5)
        a.metric("Portfolio mode", "PAPER")
        b.metric("Available cash", money(account["available_cash"]))
        c.metric("Lifetime realised P&L", money(account["realized_pnl"]))
        d.metric("Open positions", len(portfolio["positions"]))
        e.metric("Paper orders", len(portfolio["orders"]))

        daily = portfolio["daily_pnl"]
        if daily:
            st.subheader("Paper daily performance")
            p1, p2, p3 = st.columns(3)
            p1.metric("Opening equity", money(daily["opening_equity"]))
            p2.metric("Realised today", money(daily["realized_pnl"]))
            p3.metric(
                "Daily mark-to-market component",
                money(daily["daily_mark_to_market_pnl"]),
            )
            st.caption(
                f'Baseline: {daily["baseline_type"] or "UNKNOWN"} · '
                f'{daily["baseline_at"] or "Timestamp unavailable"} · '
                f'Trading day: {daily["trading_day"]}'
            )
        else:
            st.info("Today's paper P&L is unavailable until a valid daily baseline is recorded.")

        fno_result = st.session_state.get("wp_fno_scan_result")
        if fno_result:
            st.subheader("Latest F&O research scan")
            x, y, z = st.columns(3)
            x.metric("F&O underlyings scanned", fno_result.get("universe_count", 0))
            y.metric("Directional setups", fno_result.get("setup_count", 0))
            z.metric("Option candidates", fno_result.get("candidate_count", 0))
            st.caption("Research-only results. Open F&O Scanner for contract-level details.")
        st.subheader("Open paper positions")
        display_table(portfolio["positions"])
        st.caption("All figures on this page come from the paper ledger only.")
        return

    page_header(
        "Live Account Overview",
        "Read-only Zerodha account snapshots. Live order execution remains disabled.",
    )
    snapshots, health, error = read_local_account_state()
    if error:
        st.error(error)
        return
    portfolio = get_live_portfolio(snapshots)
    # Use two rows instead of five narrow cards so long labels and currency
    # values remain inside their containers at common desktop widths.
    a, b, c = st.columns(3)
    a.metric("Portfolio mode", "LIVE")
    a.caption("Read-only · execution disabled")
    b.metric("Broker available balance", money(portfolio["available_balance"]))
    c.metric("Live position P&L", money(portfolio["position_pnl"]["total"]))
    d, e = st.columns(2)
    d.metric("Live net positions", len(portfolio["positions"] or []))
    e.metric("Live broker orders", len(portfolio["orders"] or []))

    if not portfolio["available"]:
        st.warning(portfolio["reason"])
        st.caption("No paper data is substituted for missing live broker data.")
        return

    st.subheader("Zerodha synchronisation")
    if not health:
        st.info("No worker-health record found. Start the background sync worker.")
    else:
        status = health.get("status", "UNKNOWN")
        if status == "RUNNING":
            st.success("Zerodha sync worker is running.")
        elif status == "STOPPED":
            st.warning("Worker is stopped. This is expected after Ctrl+C.")
        else:
            st.error(f"Worker status: {status}")
        left, right = st.columns(2)
        left.caption(f"Last successful cycle: {health.get('last_success_at') or 'Not recorded'}")
        right.caption(f"Last error: {health.get('last_error') or 'None recorded'}")

    rows = get_freshness_rows(snapshots)
    if rows:
        display_table(rows)
    else:
        st.info("No successful broker snapshots are available.")

    st.caption("Live overview uses read-only broker snapshots and never reads paper account balances.")



def render_markets():
    page_header(
        "Markets & Opportunities",
        "Explore supported instruments, then apply a trading style. Catalogue data is separate from live prices.",
    )
    tab_catalogue, tab_intraday, tab_swing, tab_market_analyst, tab_history = st.tabs([
        "Instrument Explorer", "Intraday Research", "Swing Research", "AI Market Analyst", "Historical Chart"
    ])

    with tab_catalogue:
        st.subheader("Market and trading style")
        market_col, style_col = st.columns(2)
        market_col.selectbox("Market", ["India"], key="wp_catalogue_market")
        style = style_col.selectbox(
            "Trading style",
            ["Intraday", "Swing (1–4 weeks)", "Positional", "Long-term"],
            key="wp_catalogue_style",
            help="Trading style is a strategy/time-horizon filter, not an exchange segment.",
        )
        st.caption(
            f"Selected style: {style}. Contract availability is determined by the exchange segment."
        )

        store = InstrumentStore()
        exchange_col, segment_col, search_col = st.columns([1, 2, 2])
        exchange_label = exchange_col.selectbox(
            "Exchange", ["NSE — Cash Equities", "NFO — Futures & Options"],
            key="wp_catalogue_exchange",
        )
        exchange = "NSE" if exchange_label.startswith("NSE") else "NFO"
        segment_options = (
            ["All NSE cash", "Cash equities"] if exchange == "NSE" else [
                "All NFO derivatives", "Index futures", "Stock futures",
                "Index options", "Stock options",
            ]
        )
        selected_segment = segment_col.selectbox(
            "Instrument segment", segment_options, key="wp_catalogue_segment"
        )
        search_text = search_col.text_input(
            "Search symbol / underlying", placeholder="e.g. RELIANCE, NIFTY",
            key="wp_catalogue_search",
        )

        st.subheader("Instrument master")
        st.caption(
            "Refresh downloads Zerodha's contract catalogue. It requires a valid "
            "Zerodha login session. This does not start live streaming or place orders."
        )
        refresh_col1, refresh_col2, validate_col = st.columns(3)
        refresh_nse = refresh_col1.button(
            "Refresh NSE cash catalogue", key="wp_refresh_nse_catalogue",
            use_container_width=True,
        )
        refresh_nfo = refresh_col2.button(
            "Refresh NFO F&O catalogue", key="wp_refresh_nfo_catalogue",
            use_container_width=True,
        )
        validate_nfo = validate_col.button(
            "Validate NFO data", key="wp_validate_nfo_data",
            use_container_width=True,
            help="Runs read-only sample checks for stored NFO contracts, quotes and historical candles.",
        )
        if refresh_nse or refresh_nfo:
            target_exchange = "NSE" if refresh_nse else "NFO"
            try:
                from brokers.zerodha.client import get_authenticated_client
                with st.spinner(f"Refreshing {target_exchange} instrument master..."):
                    report = ZerodhaInstrumentImporter.fetch_and_refresh(
                        get_authenticated_client(), store, exchange=target_exchange,
                    )
                st.success(
                    f"{target_exchange} catalogue refreshed: {report.imported_count:,} "
                    f"instruments ({report.inserted_count:,} new, "
                    f"{report.updated_count:,} updated, {report.unchanged_count:,} unchanged)."
                )
                if report.skipped_count:
                    st.info(f"{report.skipped_count:,} unsupported rows were skipped.")
                st.rerun()
            except Exception as exc:
                st.error(
                    f"Could not refresh {target_exchange} catalogue: {exc}. "
                    "Check Zerodha credentials and today's login session."
                )

        if validate_nfo:
            try:
                from brokers.zerodha.client import get_authenticated_client
                from scanner.fno_data_validation import validate_zerodha_fno_data

                with st.spinner("Running read-only Zerodha NFO data diagnostics..."):
                    diagnostic = validate_zerodha_fno_data(
                        get_authenticated_client(), store,
                    )
                st.session_state["wp_nfo_data_diagnostic"] = diagnostic
            except Exception as exc:
                st.error(f"NFO data diagnostics could not run: {exc}")

        diagnostic = st.session_state.get("wp_nfo_data_diagnostic")
        if diagnostic:
            summary = diagnostic["summary"]
            status_label = diagnostic["status"]
            st.subheader(f"NFO data diagnostics · {status_label}")
            st.caption(
                f"Expired active catalogue rows: {summary.get('expired_active_contracts', 0):,} · "
                f"Approximate NSE regular session: "
                f"{'Yes' if summary.get('approximate_nse_session') else 'No'}"
            )
            d1, d2, d3, d4 = st.columns(4)
            d1.metric("Checks passed", summary["passed"])
            d2.metric("Warnings", summary["warnings"])
            d3.metric("Failures", summary["failed"])
            d4.metric("Sampled contracts", summary["sampled_futures"] + summary["sampled_options"])
            display_table(pd.DataFrame([
                {
                    "Check": item["name"],
                    "Status": item["status"],
                    "Details": item["message"],
                    "Valid candles": item.get("valid_candles"),
                    "Returned rows": item.get("returned_rows"),
                    "Token": item.get("instrument_token"),
                    "Requested range": (
                        f"{item.get('requested_from')} → {item.get('requested_to')}"
                        if item.get("requested_from") else None
                    ),
                    "LTP": item.get("last_price", item.get("raw_last_price")),
                    "Volume": item.get("volume", item.get("raw_volume")),
                    "OI": item.get("open_interest", item.get("raw_open_interest")),
                    "Bid": item.get("bid"),
                    "Ask": item.get("ask"),
                    "Spread % (midpoint)": item.get("spread_pct"),
                    "Midpoint": item.get("midpoint"),
                    "LTP within bid/ask": item.get("ltp_within_bid_ask"),
                    "Underlying reference": item.get("underlying_price"),
                    "Quote timestamp": item.get("quote_timestamp"),
                }
                for item in diagnostic["checks"]
            ]))
            st.info(diagnostic["message"])

        segment_map = {
            "All NSE cash": None, "Cash equities": "CASH",
            "All NFO derivatives": None, "Index futures": "INDEX_FUTURES",
            "Stock futures": "STOCK_FUTURES", "Index options": "INDEX_OPTIONS",
            "Stock options": "STOCK_OPTIONS",
        }
        page_size = 100
        search_query = search_text.strip()
        query_filters = {
            "market": "INDIA",
            "exchange": exchange,
            "segment": segment_map[selected_segment],
            "active_only": True,
            "search": search_query,
        }
        total_instruments = store.count_instruments(**query_filters)
        total_pages = max(1, (total_instruments + page_size - 1) // page_size)
        page_col, size_col = st.columns([1, 3])
        current_page = page_col.number_input(
            "Page", min_value=1, max_value=total_pages, value=1,
            step=1, key="wp_catalogue_page",
        )
        size_col.caption(
            f"Showing up to {page_size} rows per page · "
            f"{total_instruments:,} matching active instruments across {total_pages:,} pages."
        )
        instruments = store.list_instruments(
            **query_filters,
            limit=page_size,
            offset=(int(current_page) - 1) * page_size,
        )

        st.subheader("Available contracts")
        st.metric("Matching active instruments", f"{total_instruments:,}")
        if instruments:
            rows = [{
                "Symbol": item.symbol,
                "Underlying": item.underlying_symbol or "—",
                "Segment": item.segment,
                "Type": item.instrument_type.value,
                "Expiry": item.expiry.isoformat() if item.expiry else "—",
                "Strike": float(item.strike) if item.strike is not None else None,
                "Option": item.option_type.value if item.option_type else "—",
                "Lot size": item.lot_size,
                "Tick size": float(item.tick_size),
                "Exchange": item.exchange,
            } for item in instruments]
            display_table(pd.DataFrame(rows))
        else:
            st.info(
                "No matching instruments are stored yet. Refresh the selected "
                "exchange catalogue after completing Zerodha login."
            )

        history = store.list_refresh_runs(limit=5)
        if history:
            st.subheader("Recent catalogue refreshes")
            display_table(pd.DataFrame([{
                "Exchange": run["exchange"], "Segments": run["segments"],
                "Imported": run["imported_count"], "New": run["inserted_count"],
                "Updated": run["updated_count"], "Unchanged": run["unchanged_count"],
                "Deactivated": run["deactivated_count"],
                "Completed (UTC)": run["completed_at"],
            } for run in history]))
        st.warning(
            "Currently supported: NSE cash equities and NFO index/stock futures and options. "
            "MCX commodities, BSE and US instrument catalogues are not enabled yet. "
            "Contract metadata is not a live quote or option chain."
        )

    with tab_intraday:
        selected_universe_tab, market_wide_tab = st.tabs([
            "Selected watchlist", "Market-wide NSE discovery"
        ])

        with selected_universe_tab:
            st.subheader("Intraday Candles")
            st.caption(
                "Read-only NSE candle research. Zerodha Kite only; Yahoo fallback is disabled. "
                "Neither source is presented as a continuous live trading feed."
            )
            nse_instruments = store.list_instruments(
                market="INDIA", exchange="NSE", segment="CASH", active_only=True,
            )
            if not nse_instruments:
                st.info("Refresh the NSE cash catalogue first to load tradable symbols and instrument tokens.")
            else:
                instrument_by_label = {
                    f"{item.symbol} · token {item.provider_token}": item
                    for item in nse_instruments if item.provider_token
                }
                if not instrument_by_label:
                    st.warning("The stored NSE catalogue has no instrument tokens. Refresh it before requesting candles.")
                else:
                    left, middle, right = st.columns([2, 1, 1])
                    instrument_labels = list(instrument_by_label)
                    preferred_symbols = ["RELIANCE", "HDFCBANK", "ICICIBANK", "INFY", "TCS"]
                    default_label = next(
                        (
                            label for symbol in preferred_symbols
                            for label, item in instrument_by_label.items()
                            if item.symbol.upper() == symbol
                        ),
                        instrument_labels[0],
                    )
                    selected_label = left.selectbox(
                        "NSE instrument", instrument_labels,
                        index=instrument_labels.index(default_label),
                        key="wp_intraday_instrument",
                        help="Type a symbol such as RELIANCE to search. Select a contract from the Zerodha instrument master.",
                    )
                    selected_interval = middle.selectbox(
                        "Candle interval", ["1 minute", "5 minutes", "15 minutes"],
                        index=1, key="wp_intraday_interval",
                    )
                    lookback = right.selectbox(
                        "Lookback (days)", [1, 2, 5, 10, 20, 30],
                        index=2, key="wp_intraday_lookback",
                    )
                    interval_limits = {
                        "1 minute": 30, "5 minutes": 90, "15 minutes": 180,
                    }
                    if lookback > interval_limits[selected_interval]:
                        st.info(
                            f"Maximum lookback for {selected_interval} in this view is "
                            f"{interval_limits[selected_interval]} days."
                        )
                    if st.button(
                        "Load intraday candles", type="primary",
                        key="wp_load_zerodha_intraday",
                        disabled=lookback > interval_limits[selected_interval],
                    ):
                        selected_instrument = instrument_by_label[selected_label]
                        # Never leave an older symbol's candles visible after a failed refresh.
                        st.session_state.pop("wp_intraday_candles", None)
                        st.session_state.pop("wp_intraday_source", None)
                        st.session_state.pop("wp_daily_candles", None)
                        st.session_state.pop("wp_daily_symbol", None)
                        st.session_state.pop("wp_daily_error", None)
                        try:
                            from brokers.zerodha.client import get_authenticated_client
                            with st.spinner(
                                f"Loading {selected_interval} candles for {selected_instrument.symbol}..."
                            ):
                                candles = fetch_intraday_candles(
                                    get_authenticated_client(),
                                    selected_instrument.provider_token,
                                    interval=selected_interval,
                                    lookback_days=lookback,
                                )
                            st.session_state["wp_intraday_candles"] = candles
                            st.session_state["wp_intraday_symbol"] = selected_instrument.symbol
                            st.session_state["wp_intraday_loaded_interval"] = selected_interval
                            st.session_state["wp_intraday_loaded_at"] = pd.Timestamp.now(tz="Asia/Kolkata")
                            st.session_state["wp_intraday_source"] = "Zerodha historical candles"
                        except Exception as zerodha_exc:
                            st.session_state.pop("wp_intraday_candles", None)
                            st.session_state.pop("wp_intraday_source", None)
                            st.error(
                                f"Zerodha candles unavailable: {zerodha_exc}. "
                                "Yahoo fallback is disabled. Check the Zerodha login "
                                "session, instrument catalogue and Kite data permissions."
                            )

                        if st.session_state.get("wp_intraday_candles") is not None:
                            try:
                                with st.spinner("Loading daily historical candles for trend context..."):
                                    daily_candles = fetch_history(
                                        f"{selected_instrument.symbol}.NS",
                                        period="6mo",
                                        interval="1d",
                                    )
                                st.session_state["wp_daily_candles"] = daily_candles
                                st.session_state["wp_daily_symbol"] = selected_instrument.symbol
                            except Exception as daily_exc:
                                st.session_state["wp_daily_error"] = str(daily_exc)

                    candles = st.session_state.get("wp_intraday_candles")
                    if candles is not None and not candles.empty:
                        st.caption(
                            f'{st.session_state.get("wp_intraday_symbol")} · '
                            f'{st.session_state.get("wp_intraday_loaded_interval", "—")} · '
                            f'{len(candles):,} candles · latest '
                            f'{candles.index[-1].tz_convert("Asia/Kolkata").strftime("%d %b %Y %H:%M IST") if candles.index.tz is not None else candles.index[-1]} · '
                            f'Source: {st.session_state.get("wp_intraday_source", "Zerodha historical candles")}'
                        )
                        enriched = add_intraday_indicators(candles)
                        from data.quality import assess_candle_quality
                        source_label = st.session_state.get(
                            "wp_intraday_source", "Unknown source"
                        )
                        quality = assess_candle_quality(
                            candles,
                            interval={
                                "1 minute": "1m",
                                "5 minutes": "5m",
                                "15 minutes": "15m",
                            }.get(
                                st.session_state.get("wp_intraday_loaded_interval"),
                                "unknown",
                            ),
                            source=source_label,
                            exchange_timezone="UTC",
                        )
                        latest_utc = pd.Timestamp(candles.index[-1])
                        # Older cached/session-state frames may still have naive
                        # timestamps; the shared normalizer defines these as UTC.
                        if latest_utc.tzinfo is None:
                            latest_utc = latest_utc.tz_localize("UTC")
                        else:
                            latest_utc = latest_utc.tz_convert("UTC")
                        age_minutes = max(
                            (
                                pd.Timestamp.now(tz="UTC") - latest_utc
                            ).total_seconds() / 60,
                            0.0,
                        )
                        quality_cols = st.columns(3)
                        quality_cols[0].metric("Candles loaded", f'{quality.candle_count:,}')
                        quality_cols[1].metric("Data age", f'{age_minutes:.0f} min')
                        quality_cols[2].metric("Duplicate timestamps", quality.duplicate_count)
                        if not quality.valid:
                            st.warning(
                                "Candle quality checks found issues: "
                                + " ".join(quality.issues)
                            )
                        st.caption(
                            "Basic historical-data checks only. This does not certify a live feed "
                            "or guarantee that every expected exchange candle is present."
                        )
                        display_enriched = enriched.copy()
                        if display_enriched.index.tz is not None:
                            display_enriched.index = display_enriched.index.tz_convert("Asia/Kolkata")
                        try:
                            from scanner.multi_timeframe import (
                                build_multi_timeframe_summary,
                                classify_daily_trend,
                                combine_three_timeframes,
                            )
                            multi_timeframe = build_multi_timeframe_summary(candles)
                            daily_candles = st.session_state.get("wp_daily_candles")
                            daily_symbol = st.session_state.get("wp_daily_symbol")
                            daily_error = st.session_state.get("wp_daily_error")
                            if daily_candles is not None and daily_symbol == st.session_state.get("wp_intraday_symbol"):
                                daily_trend = classify_daily_trend(daily_candles)
                                multi_timeframe = combine_three_timeframes(
                                    daily_trend,
                                    multi_timeframe["timeframes"]["15-minute"],
                                    multi_timeframe["timeframes"]["5-minute"],
                                )
                                st.subheader("Three-timeframe research alignment")
                                st.caption(
                                    f'Daily trend source: Zerodha Kite historical candles daily candles · '
                                    f'Last daily candle: {pd.Timestamp(daily_trend["as_of"]).strftime("%Y-%m-%d")}'
                                )
                                daily_cols = st.columns(3)
                                daily_cols[0].metric("Daily trend", daily_trend["direction"])
                                daily_cols[1].metric("Close vs SMA 20", f'{daily_trend["close"]:.2f} / {daily_trend["sma20"]:.2f}')
                                daily_cols[2].metric("SMA 50", f'{daily_trend["sma50"]:.2f}')
                            else:
                                st.subheader("Multi-timeframe research alignment")
                                if daily_error:
                                    st.warning(f"Daily trend unavailable: {daily_error}")
                                else:
                                    st.info("Daily trend data is not available for this symbol yet.")
                            alignment_label = multi_timeframe["overall"].replace("_", " ")
                            st.metric("Combined context", alignment_label)
                            alignment_cols = st.columns(2)
                            for column, (timeframe, timeframe_setup) in zip(
                                alignment_cols, multi_timeframe["timeframes"].items()
                            ):
                                column.metric(
                                    f'{timeframe} signal',
                                    timeframe_setup["signal"].replace("_SETUP", "").replace("_", " "),
                                )
                                column.caption(
                                    f'Bullish {timeframe_setup["bullish_points"]}/5 · '
                                    f'Bearish {timeframe_setup["bearish_points"]}/5'
                                )
                            st.info(multi_timeframe["explanation"])
                            st.caption(multi_timeframe["warning"])

                            st.subheader("Indicator snapshots by timeframe")
                            snapshot_cols = st.columns(2)
                            for snapshot_col, timeframe in zip(
                                snapshot_cols, ("5-minute", "15-minute")
                            ):
                                timeframe_setup = multi_timeframe["timeframes"][timeframe]
                                signal_label = timeframe_setup["signal"].replace(
                                    "_SETUP", ""
                                ).replace("_", " ")
                                with snapshot_col:
                                    st.markdown(f"**{timeframe} indicators**")
                                    metrics_row = st.columns(2)
                                    metrics_row[0].metric("Research signal", signal_label)
                                    metrics_row[1].metric("VWAP", f'{timeframe_setup["vwap"]:.2f}')
                                    metrics_row = st.columns(2)
                                    metrics_row[0].metric("RSI (14)", f'{timeframe_setup["rsi14"]:.1f}')
                                    metrics_row[1].metric(
                                        "MACD histogram",
                                        f'{timeframe_setup["macd_hist"]:.4f}',
                                    )
                                    metrics_row = st.columns(2)
                                    metrics_row[0].metric(
                                        "Relative volume",
                                        f'{timeframe_setup["relative_volume"]:.2f}x',
                                    )
                                    metrics_row[1].metric(
                                        "ATR (14)",
                                        (
                                            f'{timeframe_setup["atr14"]:.2f}'
                                            if timeframe_setup["atr14"] is not None
                                            else "Warming up"
                                        ),
                                    )
                                    st.caption(
                                        f'Bullish checks: {timeframe_setup["bullish_points"]}/5 · '
                                        f'Bearish checks: {timeframe_setup["bearish_points"]}/5'
                                    )
                            st.info(
                                "Both snapshots use the same indicator definitions. "
                                "The 15-minute snapshot is calculated from completed 15-minute candles only."
                            )
                            st.caption(multi_timeframe["warning"])
                        except ValueError as exc:
                            st.info(f"Indicator warm-up: {exc}")

                        # Use a sequential trading-bar axis instead of Plotly date
                        # rangebreaks. This removes overnight/weekend gaps reliably,
                        # while retaining each candle's real IST timestamp in hover.
                        bar_positions = list(range(len(display_enriched)))
                        session_dates = pd.Index(display_enriched.index.date)
                        custom_times = [
                            timestamp.strftime("%d %b %Y %H:%M IST")
                            for timestamp in display_enriched.index
                        ]
                        session_tickvals = []
                        session_ticktext = []
                        session_start = 0
                        for position in range(1, len(session_dates) + 1):
                            if (
                                position == len(session_dates)
                                or session_dates[position] != session_dates[session_start]
                            ):
                                session_tickvals.append((session_start + position - 1) / 2)
                                session_ticktext.append(
                                    display_enriched.index[session_start].strftime("%d %b")
                                )
                                session_start = position

                        # Insert explicit gaps between VWAP sessions, but retain
                        # the first VWAP value of each session.
                        vwap_x = []
                        vwap_y = []
                        previous_session = None
                        for position, (timestamp, value) in enumerate(
                            zip(display_enriched.index, display_enriched["VWAP"])
                        ):
                            current_session = timestamp.date()
                            if previous_session is not None and current_session != previous_session:
                                vwap_x.append(None)
                                vwap_y.append(None)
                            vwap_x.append(position)
                            vwap_y.append(value)
                            previous_session = current_session

                        price_fig = go.Figure()
                        price_fig.add_trace(go.Candlestick(
                            x=bar_positions,
                            open=display_enriched["Open"],
                            high=display_enriched["High"],
                            low=display_enriched["Low"],
                            close=display_enriched["Close"],
                            name="Price",
                            customdata=custom_times,
                            increasing_line_color="#20b99a",
                            decreasing_line_color="#ff5b61",
                            hovertemplate=(
                                "%{customdata}<br>Open: %{open:.2f}"
                                "<br>High: %{high:.2f}<br>Low: %{low:.2f}"
                                "<br>Close: %{close:.2f}<extra></extra>"
                            ),
                        ))
                        price_fig.add_trace(go.Scatter(
                            x=vwap_x, y=vwap_y,
                            name="Session VWAP", mode="lines",
                            line={"color": "#72c7ff", "width": 2},
                            connectgaps=False,
                            hovertemplate="Session VWAP: %{y:.2f}<extra></extra>",
                        ))
                        price_fig = plot_style(price_fig, 620)
                        price_fig.update_layout(
                            title="Price and session VWAP · IST · each trading bar equally spaced",
                            hovermode="x unified",
                            xaxis={
                                "title": "Trading session (IST)",
                                "tickmode": "array",
                                "tickvals": session_tickvals,
                                "ticktext": session_ticktext,
                                "gridcolor": "#304155",
                                "zerolinecolor": "#304155",
                                "tickfont": {"color": "#dce6f2"},
                                "showticklabels": True,
                            },
                            margin={"l": 12, "r": 12, "t": 55, "b": 45},
                        )
                        st.plotly_chart(
                            price_fig, use_container_width=True,
                            key="wp_intraday_price_chart",
                        )

                        volume_fig = go.Figure([go.Bar(
                            x=bar_positions,
                            y=display_enriched["Volume"],
                            name="Volume",
                            customdata=custom_times,
                            marker_color="#2685d8",
                            hovertemplate="%{customdata}<br>Volume: %{y:,.0f}<extra></extra>",
                        )])
                        volume_fig = plot_style(volume_fig, 260)
                        volume_fig.update_layout(
                            title="Traded volume · aligned with price candles",
                            hovermode="x unified",
                            xaxis={
                                "title": "Trading session (IST)",
                                "tickmode": "array",
                                "tickvals": session_tickvals,
                                "ticktext": session_ticktext,
                                "gridcolor": "#304155",
                                "zerolinecolor": "#304155",
                                "tickfont": {"color": "#dce6f2"},
                                "showticklabels": True,
                            },
                            margin={"l": 12, "r": 12, "t": 45, "b": 45},
                        )
                        st.plotly_chart(
                            volume_fig, use_container_width=True,
                            key="wp_intraday_volume_chart",
                        )
                        candle_table = display_enriched.tail(20).reset_index()
                        if "Date" in candle_table.columns:
                            candle_table = candle_table.rename(
                                columns={"Date": "Time (IST)"}
                            )
                            candle_table["Time (IST)"] = pd.to_datetime(
                                candle_table["Time (IST)"]
                            ).dt.strftime("%Y-%m-%d %H:%M")
                        if "ABOVE_VWAP" in candle_table.columns:
                            candle_table["ABOVE_VWAP"] = candle_table[
                                "ABOVE_VWAP"
                            ].map({True: "YES", False: "NO"})
                        display_table(candle_table)
                        st.caption(
                            "Table timestamps are Indian Standard Time (IST). "
                            "ABOVE_VWAP shows YES when Close is above session VWAP, otherwise NO."
                        )
                    else:
                        st.info(
                            "Choose an NSE instrument, interval and lookback, then load candles. "
                            "Zerodha historical data is subject to your Kite Connect plan and API limits."
                        )


        with market_wide_tab:
            st.subheader("Market-wide NSE cash-equity discovery")
            st.caption(
                "Evaluates every active NSE cash equity using intraday candles and intraday strategies only. "
                "No swing strategies or daily candles are used in this section. Research only."
            )
            market_store = InstrumentStore()
            active_nse_equities = market_store.list_instruments(
                market="INDIA", exchange="NSE", segment="CASH",
                instrument_type="SPOT", asset_class="EQUITY", active_only=True,
            )
            catalogue_count = len(active_nse_equities)
            st.metric("Active NSE cash equities in catalogue", f"{catalogue_count:,}")
            if not active_nse_equities:
                st.warning(
                    "No NSE cash-equity universe is stored. Open Instrument Explorer and "
                    "select Refresh NSE cash catalogue before running market-wide discovery."
                )
            else:
                st.info(
                    "This scanner evaluates the complete stored NSE cash-equity universe using only intraday strategies. "
                    "It does not evaluate swing setups or place orders."
                )
                from scanner.market_scan_jobs import (
                    create_market_scan_job, get_market_scan_job, run_market_scan_job,
                )
                active_job_id = st.session_state.get("wp_full_market_scan_job_id")
                if st.button(
                    "Scan Entire NSE — Intraday Strategies",
                    type="primary",
                    key="wp_start_full_market_scan",
                    disabled=not capability_active("strategy.intraday", "segment.nse_cash"),
                ):
                    try:
                        job_id = create_market_scan_job()
                        run_market_scan_job(job_id, active_nse_equities, horizon="INTRADAY")
                        st.session_state["wp_full_market_scan_job_id"] = job_id
                        st.session_state.pop("wp_full_market_scan_result", None)
                        active_job_id = job_id
                        st.success("Full NSE scan queued.")
                    except Exception as exc:
                        st.error(f"Could not queue full NSE scan: {exc}")

                if active_job_id:
                    try:
                        job = get_market_scan_job(active_job_id)
                        st.caption(f"Scan job: {active_job_id[:10]} · Started: {job.get('created_at', '—')}")
                        if job["status"] in ("QUEUED", "RUNNING"):
                            completed = int(job.get("progress_completed") or 0)
                            total = int(job.get("progress_total") or catalogue_count)
                            st.info(
                                f"{job['status']} · Processed {completed:,} of {total:,} stocks · "
                                f"Current: {job.get('current_symbol') or 'Starting'}"
                            )
                            st.progress(min(1.0, completed / total) if total else 0.0)
                            if st.button("Refresh scan progress", key="wp_refresh_full_scan"):
                                st.rerun()
                        elif job["status"] == "FAILED":
                            st.error(f"Full NSE scan failed: {job.get('error') or 'Unknown error'}")
                        elif job["status"] == "COMPLETED":
                            result = job.get("result") or {}
                            st.session_state["wp_full_market_scan_result"] = result
                            st.success(
                                f"Scan completed: {result.get('universe_count', 0):,} stocks attempted; "
                                f"{result.get('candidate_count', 0):,} candidates found."
                            )
                            summary = st.columns(4)
                            summary[0].metric("NSE universe", f"{result.get('universe_count', 0):,}")
                            summary[1].metric("Intraday data", f"{result.get('symbols_fetched', 0):,}")
                            summary[2].metric("Strategies", len(result.get("strategies_available", [])))
                            summary[3].metric("Strategy evaluations", f"{result.get('strategies_evaluated', 0):,}")
                            st.write("**Scan type:** Intraday only · 5-minute historical candles")
                            candidates = result.get("candidates") or []
                            if candidates:
                                rows = []
                                for item in candidates[:50]:
                                    signal = item.get("signal") or {}
                                    if not isinstance(signal, dict):
                                        signal = vars(signal) if hasattr(signal, "__dict__") else {}
                                    rows.append({
                                        "Symbol": signal.get("symbol", item.get("symbol", "—")),
                                        "Strategy": item.get("strategy_id", "—"),
                                        "Intraday score": item.get("base_score", signal.get("score")),

                                        "Direction": signal.get("direction", "—"),
                                    })
                                st.subheader("Top intraday opportunities")
                                display_table(pd.DataFrame(rows))
                            else:
                                st.warning("No qualifying long candidates were found. No trade is preferable to a weak setup.")
                            if result.get("fetch_errors"):
                                st.warning(
                                    f"{len(result['fetch_errors']):,} symbol/horizon data requests failed. "
                                    "Coverage is incomplete; inspect the failure sample."
                                )
                                display_table(pd.DataFrame(result["fetch_errors"][:50]))
                            st.caption(
                                f"Source: {result.get('data_source')} · Scope: {result.get('universe_scope')} · "
                                "Historical research only. No orders were placed."
                            )
                            st.divider()
                            st.subheader("Prepare cash approval proposals")
                            st.caption(
                                "This step rechecks every candidate against current Paper capital, "
                                "daily P&L, combined positions, risk limits and the emergency halt. "
                                "Successful proposals remain PENDING; no order is executed."
                            )
                            if st.button(
                                "Prepare eligible intraday proposals",
                                key="wp_prepare_full_intraday_proposals",
                                disabled=(
                                    get_operating_mode(default=settings.operating_mode)
                                    != "SEMI_AUTOMATED"
                                    or not result.get("candidates")
                                ),
                            ):
                                try:
                                    proposal_result = prepare_cash_proposals_from_scan(result)
                                    st.session_state["wp_full_intraday_proposal_result"] = proposal_result
                                    st.success(
                                        f"{proposal_result['created_count']} proposal(s) created/reused; "
                                        f"{len(proposal_result['skipped'])} candidate(s) blocked or skipped. "
                                        "Review them in Trade Approval Inbox."
                                    )
                                    if proposal_result.get("skipped"):
                                        display_table(proposal_result["skipped"][:50])
                                except Exception as exc:
                                    st.error(f"Cash proposals were not prepared: {exc}")
                    except Exception as exc:
                        st.error(f"Could not read scan job status: {exc}")

    with tab_swing:
        st.subheader("Market-wide NSE swing discovery")
        st.caption(
            "Evaluates every active NSE cash equity using daily candles and swing strategies only. "
            "Intraday strategies and intraday candles are excluded. Research only."
        )
        swing_instruments = InstrumentStore().list_instruments(
            market="INDIA", exchange="NSE", segment="CASH",
            instrument_type="SPOT", asset_class="EQUITY", active_only=True,
        )
        st.metric("Active NSE cash equities in catalogue", f"{len(swing_instruments):,}")
        if not swing_instruments:
            st.info("Refresh the NSE cash catalogue in Instrument Explorer first.")
        else:
            st.info("This section evaluates swing setups only. It does not place orders.")
            from scanner.market_scan_jobs import (
                create_market_scan_job, get_market_scan_job, run_market_scan_job,
            )
            from scanner.market_scan_jobs import (
                list_market_scan_jobs, request_market_scan_cancel,
            )
            active_jobs = [
                item for item in list_market_scan_jobs()
                if item["status"] in ("QUEUED", "RUNNING", "CANCEL_REQUESTED")
            ]
            st.markdown("**Scan Job Manager**")
            if active_jobs:
                for active in active_jobs:
                    job_key = active["job_id"]
                    left, right = st.columns([5, 1])
                    with left:
                        st.caption(
                            f"{job_key[:10]} · {active['status']} · "
                            f"{active['progress_completed']:,}/{active['progress_total']:,} "
                            f"· Current: {active.get('current_symbol') or 'Preparing'} "
                            f"· Last update: {active['updated_at']}"
                        )
                    with right:
                        if st.button(
                            "Cancel" if active["status"] == "QUEUED" else "Stop",
                            key=f"cancel_scan_{job_key}",
                            disabled=active["status"] == "CANCEL_REQUESTED",
                        ):
                            request_market_scan_cancel(job_key)
                            st.rerun()
                st.caption(
                    "Running scans stop cooperatively at a progress checkpoint. "
                    "An in-flight broker request may need to finish first."
                )
            else:
                st.caption("No active market scan jobs.")
            swing_job_id = st.session_state.get("wp_full_swing_scan_job_id")
            if st.button(
                "Scan Entire NSE — Swing Strategies",
                type="primary", key="wp_start_full_swing_scan",
                disabled=(bool(active_jobs) or not capability_active("strategy.swing", "segment.nse_cash")),
            ):
                try:
                    new_job_id = create_market_scan_job()
                    run_market_scan_job(new_job_id, swing_instruments, horizon="SWING")
                    st.session_state["wp_full_swing_scan_job_id"] = new_job_id
                    swing_job_id = new_job_id
                    st.success("Full NSE swing scan queued.")
                except Exception as exc:
                    st.error(f"Could not queue swing scan: {exc}")
            if swing_job_id:
                try:
                    job = get_market_scan_job(swing_job_id)
                    st.caption(f"Scan job: {swing_job_id[:10]} · Started: {job.get('created_at', '—')}")
                    if job["status"] in ("QUEUED", "RUNNING", "CANCEL_REQUESTED"):
                        @st.fragment(run_every="2s")
                        def _render_swing_scan_live_status(job_id, fallback_total):
                            from datetime import datetime, timezone
                            live = get_market_scan_job(job_id)
                            done = int(live.get("progress_completed") or 0)
                            total = int(live.get("progress_total") or fallback_total)
                            created = datetime.fromisoformat(live["created_at"])
                            if created.tzinfo is None:
                                created = created.replace(tzinfo=timezone.utc)
                            elapsed = max(0, int((datetime.now(timezone.utc) - created).total_seconds()))
                            minutes, seconds = divmod(elapsed, 60)
                            stage = live.get("stage") or "INITIALIZING"
                            current = live.get("current_symbol") or "Preparing market data"
                            st.info(
                                f"{live['status']} · {stage} · "
                                f"Processed {done:,} of {total:,} stocks · "
                                f"Current: {current} · Elapsed: {minutes:02d}:{seconds:02d}"
                            )
                            st.progress(min(1.0, done / total) if total else 0.0)
                            if live["status"] == "FAILED":
                                st.error(f"Swing scan failed: {live.get('error') or 'Unknown error'}")
                            elif live["status"] == "COMPLETED":
                                st.success("Swing scan completed. Refresh the page to view results.")
                        _render_swing_scan_live_status(swing_job_id, len(swing_instruments))
                    elif job["status"] == "FAILED":
                        st.error(f"Swing scan failed: {job.get('error') or 'Unknown error'}")
                    elif job["status"] == "COMPLETED":
                        result = job.get("result") or {}
                        st.success(f"Swing scan completed: {result.get('universe_count', 0):,} stocks attempted; {result.get('candidate_count', 0):,} candidates found.")
                        m = st.columns(4)
                        m[0].metric("NSE universe", f"{result.get('universe_count', 0):,}")
                        m[1].metric("Daily data", f"{result.get('symbols_fetched', 0):,}")
                        m[2].metric("Swing strategies", len(result.get("strategies_available", [])))
                        m[3].metric("Strategy evaluations", f"{result.get('strategies_evaluated', 0):,}")
                        candidates = result.get("candidates") or []
                        if candidates:
                            rows = []
                            for item in candidates[:50]:
                                signal = item.get("signal") or {}
                                if not isinstance(signal, dict):
                                    signal = vars(signal) if hasattr(signal, "__dict__") else {}
                                rows.append({
                                    "Symbol": signal.get("symbol", "—"),
                                    "Strategy": item.get("strategy_id", "—"),
                                    "Base score": item.get("base_score", signal.get("score")),
                                    "Adaptive score": item.get("adaptive_score"),
                                    "Direction": signal.get("direction", "—"),
                                })
                            st.subheader("Top swing opportunities")
                            display_table(pd.DataFrame(rows))
                        else:
                            st.warning("No qualifying long swing candidates were found.")
                        if result.get("fetch_errors"):
                            st.warning(f"{len(result['fetch_errors']):,} daily-data requests failed; coverage is incomplete.")
                            display_table(pd.DataFrame(result["fetch_errors"][:50]))
                        st.caption("Daily historical research only. No orders were placed.")
                        st.divider()
                        st.subheader("Prepare cash approval proposals")
                        st.caption(
                            "This step rechecks candidates against current Paper capital, daily P&L, "
                            "combined positions, risk limits and the emergency halt. Proposals remain "
                            "PENDING for explicit approval; no order is executed."
                        )
                        if st.button(
                            "Prepare eligible swing proposals",
                            key="wp_prepare_full_swing_proposals",
                            disabled=(
                                get_operating_mode(default=settings.operating_mode)
                                != "SEMI_AUTOMATED"
                                or not result.get("candidates")
                            ),
                        ):
                            try:
                                proposal_result = prepare_cash_proposals_from_scan(result)
                                st.session_state["wp_full_swing_proposal_result"] = proposal_result
                                st.success(
                                    f"{proposal_result['created_count']} proposal(s) created/reused; "
                                    f"{len(proposal_result['skipped'])} candidate(s) blocked or skipped. "
                                    "Review them in Trade Approval Inbox."
                                )
                                if proposal_result.get("skipped"):
                                    display_table(proposal_result["skipped"][:50])
                            except Exception as exc:
                                st.error(f"Cash proposals were not prepared: {exc}")
                except Exception as exc:
                    st.error(f"Could not read swing scan job status: {exc}")

    with tab_market_analyst:
        st.subheader("AI Market Analyst")
        st.caption("Research-only candle analysis and locally generated charts. Zerodha Kite historical candles are used; historical candles are not a streaming live feed.")
        c1, c2, c3 = st.columns([2, 1, 1])
        symbol = c1.text_input("NSE symbol", "RELIANCE.NS", key="wp_analyst_symbol")
        period = c2.selectbox("History", ["1mo", "3mo", "6mo", "1y"], index=2, key="wp_analyst_period")
        interval = c3.selectbox("Candle interval", ["1d", "1wk"], key="wp_analyst_interval")
        if st.button("Load candles for AI analysis", type="primary", key="wp_analyst_load"):
            try:
                with st.spinner("Loading historical candles..."):
                    frame = fetch_history(symbol.strip(), period=period, interval=interval)
                if frame is None or frame.empty:
                    st.session_state.pop("wp_analyst_frame", None)
                    st.warning("No candles returned.")
                else:
                    st.session_state["wp_analyst_frame"] = frame
                    st.session_state["wp_analyst_loaded_symbol"] = symbol.strip()
                    st.session_state["wp_analyst_loaded_interval"] = interval
            except Exception as exc:
                st.session_state.pop("wp_analyst_frame", None)
                st.error(f"Could not load candles: {exc}")

        frame = st.session_state.get("wp_analyst_frame")
        if frame is not None and not frame.empty:
            loaded_symbol = st.session_state.get("wp_analyst_loaded_symbol", symbol)
            loaded_interval = st.session_state.get("wp_analyst_loaded_interval", interval)
            st.caption(f"{loaded_symbol} · {loaded_interval} · {len(frame):,} candles · latest {frame.index[-1]} · Zerodha Kite historical candles")
            st.warning("Historical research only. This is not a live market feed and does not create orders or change risk controls.")
            consent = st.checkbox(
                "I consent to sending this chart and structured candle research data to Google Gemini for visual analysis.",
                value=False, key="wp_analyst_vision_consent",
                disabled=not capability_active("ai.assistant"),
                help="When unchecked, analysis and chart generation remain local. Data is sent only after you enable this option and run analysis.",
            )
            question = st.text_area(
                "Analysis question",
                "Analyze candlestick structure, trend, volume and risks. Compare bullish, bearish and neutral scenarios. Separate facts from hypotheses.",
                key="wp_analyst_question", height=100,
            )
            if st.button("Analyze candles and generate chart", type="primary", key="wp_run_analyst"):
                try:
                    provider = GeminiVisionProvider() if consent else None
                    result = MarketAnalyst(vision_provider=provider).analyze(
                        frame, symbol=loaded_symbol, timeframe=loaded_interval,
                        use_vision=consent, question=question,
                    )
                    st.session_state["wp_analyst_result"] = result
                    st.session_state["wp_analyst_result_symbol"] = loaded_symbol
                except Exception as exc:
                    st.error(f"Market analysis could not be completed: {exc}")

            result = st.session_state.get("wp_analyst_result")
            if result is not None and st.session_state.get("wp_analyst_result_symbol") == loaded_symbol:
                st.subheader("Generated candlestick chart")
                st.image(result.chart_png, caption=f"{loaded_symbol} · {loaded_interval} · research chart", use_container_width=True)
                analysis = result.analysis
                st.subheader("Deterministic candle analysis")
                cols = st.columns(4)
                cols[0].metric("Latest close", f"{analysis['latest_candle']['close']:,.2f}")
                cols[1].metric("Candle direction", analysis["latest_candle"]["direction"])
                cols[2].metric("Market structure", analysis["market_structure"]["classification"])
                atr = analysis["volatility"]["atr14_simple_average_true_range"]
                cols[3].metric("ATR(14)", f"{atr:.2f}" if atr is not None else "Unavailable")
                st.write("Candle patterns:", ", ".join(analysis["latest_candle"]["patterns"]) or "None detected")
                st.write("Trend context:", analysis["trend_context"])
                st.write("Market structure:", analysis["market_structure"])
                st.write("Volume context:", analysis["volume_context"])
                st.caption("Pattern labels describe candle geometry; they are not standalone predictions.")
                st.subheader("Visual AI interpretation")
                if result.visual_status == "COMPLETED":
                    st.write(result.visual_analysis)
                elif result.visual_status == "NOT_REQUESTED":
                    st.info("Visual AI was not requested. Local candle analysis is complete.")
                else:
                    st.warning(f"Visual AI status: {result.visual_status}. Configure GEMINI_API_KEY and a verified GEMINI_VISION_MODEL to enable it. Local analysis remains available.")
                st.download_button("Download research chart (PNG)", data=result.chart_png, file_name=f"{loaded_symbol.replace('.', '_')}_{loaded_interval}_research.png", mime="image/png", key="wp_analyst_download")
        else:
            st.info("Load historical candles above to start AI Market Analyst research.")

    with tab_history:
        st.subheader("Historical Market Research")
        st.caption("Historical candles via Zerodha Kite. These are broker-sourced historical candles, not streaming live quotes.")
        c1, c2, c3 = st.columns([2, 1, 1])
        symbol = c1.text_input("NSE symbol", "RELIANCE.NS", key="wp_market_symbol_input")
        period = c2.selectbox("History", ["1mo", "3mo", "6mo", "1y", "2y", "5y"], index=2, key="wp_market_period")
        interval = c3.selectbox("Candle interval", ["1d", "1wk", "1mo"], key="wp_market_interval")
        if st.button("Load historical chart", type="primary", key="wp_load_market_history"):
            if not symbol.strip():
                st.error("Enter a symbol.")
            else:
                try:
                    with st.spinner(f"Loading {symbol}..."):
                        frame = fetch_history(symbol.strip(), period=period, interval=interval)
                    if frame is None or frame.empty:
                        st.warning("No historical candles returned.")
                    else:
                        st.session_state["wp_market_frame"] = frame
                        st.session_state["wp_market_symbol"] = symbol.strip()
                except Exception as exc:
                    st.error(f"Market history could not be loaded: {exc}")
        frame = st.session_state.get("wp_market_frame")
        if frame is not None and not frame.empty:
            st.caption(
                f'{st.session_state.get("wp_market_symbol")} · {len(frame)} candles · '
                f'latest {frame.index[-1]}'
            )
            fig = go.Figure([go.Candlestick(
                x=frame.index, open=frame["Open"], high=frame["High"],
                low=frame["Low"], close=frame["Close"],
            )])
            st.plotly_chart(plot_style(fig, 480), use_container_width=True)
            recent = frame.tail(10).copy().reset_index()
            recent = recent.rename(columns={recent.columns[0]: "Date"})
            display_table(recent)
        else:
            st.info("Choose a symbol and load historical candles to display a chart.")


def render_scanner():
    page_header(
        "Stock Scanner",
        "Technical research signals from the existing WealthPilot scanner.",
    )
    stock_tab, intraday_tab = st.tabs(["Stock Scanner · Swing Research", "Automated Intraday Scanner"])

    with stock_tab:
        default_list = (
            "RELIANCE.NS\nTCS.NS\nINFY.NS\nHDFCBANK.NS\nICICIBANK.NS"
        )
        watchlist = st.text_area(
            "NSE watchlist — one symbol per line",
            value=st.session_state.get("wp_watchlist", default_list),
            height=145,
        )
        st.session_state["wp_watchlist"] = watchlist
        symbols = list(dict.fromkeys(
            line.strip().upper()
            for line in watchlist.splitlines()
            if line.strip()
        ))

        if st.button(
            "Run stock scanner", type="primary",
            disabled=not capability_active("strategy.swing"),
        ):
            if not symbols:
                st.warning("Add at least one symbol.")
            else:
                try:
                    with st.spinner(f"Scanning {len(symbols)} symbols..."):
                        st.session_state["wp_scanner_results"] = scan_watchlist(symbols)
                        st.session_state["wp_scanner_scanned_at"] = pd.Timestamp.now(tz="Asia/Kolkata").isoformat()
                except Exception as exc:
                    st.error(f"Stock scanner is unavailable: {exc}")

        results = st.session_state.get("wp_scanner_results")
        if results:
            frame = pd.DataFrame(results)
            if "signal" in frame.columns:
                frame["signal"] = frame["signal"].replace({
                    "BULLISH_SETUP": "BULLISH",
                    "BEARISH_SETUP": "BEARISH",
                    "NEUTRAL": "NEUTRAL",
                    "DATA_ERROR": "DATA ERROR",
                })
            visible_columns = [
                "symbol", "date", "close", "score", "score_coverage",
                "signal", "rsi14", "macd_hist", "relative_volume",
                "risk_flags", "trend_score", "momentum_score",
                "volume_score", "price_action_score", "error",
            ]
            frame = frame[[name for name in visible_columns if name in frame.columns]]
            display_table(frame)
            st.caption(
                "Score combines trend (30), momentum (25), volume (20) and "
                "price action (25). Coverage shows which inputs were available. "
                "Signals are research information, not orders or guaranteed recommendations."
            )

            st.divider()
            st.subheader("Swing research setups")
            st.caption(
                "Daily long-only research candidates for a 1–4 week holding horizon. "
                "Uses the daily scanner's latest available OHLCV candle and third-party "
                "Zerodha Kite historical candles data. Levels are indicative; no orders or "
                "position sizes are created here."
            )
            swing_cost_bps = st.number_input(
                "Swing illustrative round-trip cost (bps)",
                min_value=0.0, max_value=500.0, value=20.0, step=5.0,
                key="wp_swing_round_trip_cost_bps",
                help="Research assumption only; not an exact Zerodha fee/tax quote.",
            )
            from scanner.swing_trade_setup import build_swing_trade_setup
            from scanner.signal_adapters import swing_result_to_signal

            swing_rows = []
            swing_signals = []
            swing_setup_by_symbol = {}
            swing_scan_by_symbol = {}
            for item in results:
                if item.get("signal") == "DATA_ERROR" or item.get("error"):
                    continue
                try:
                    setup = build_swing_trade_setup(
                        item, round_trip_cost_bps=swing_cost_bps
                    )
                    signal = swing_result_to_signal(item, setup)
                    swing_signals.append(signal)
                    swing_setup_by_symbol[signal.symbol] = setup
                    swing_scan_by_symbol[signal.symbol] = item
                    status_labels = {
                        "ELIGIBLE_FOR_PAPER_RISK_REVIEW": "Eligible for risk review",
                        "NOT_ELIGIBLE_TREND": "Trend conditions not met",
                        "NOT_ELIGIBLE_MOMENTUM": "Momentum conditions not met",
                        "NOT_ELIGIBLE_SCANNER_SCORE": "Scanner score / coverage too low",
                        "NOT_ELIGIBLE_STOP_TOO_WIDE": "Stop-loss distance too wide",
                        "NOT_ELIGIBLE_AFTER_COSTS": "Reward/risk too low after costs",
                        "UNAVAILABLE": "Required indicator data unavailable",
                    }
                    swing_rows.append({
                        "symbol": signal.symbol,
                        "as_of": signal.as_of,
                        "direction": signal.direction,
                        "score": signal.score,
                        "coverage": f"{signal.score_coverage}%",
                        "entry_reference": setup.get("entry_reference"),
                        "stop_loss": setup.get("stop_loss"),
                        "stop_method": setup.get("stop_method"),
                        "target_1": setup.get("target_1"),
                        "target_2": setup.get("target_2"),
                        "net_rr_1": setup.get("net_risk_reward_1"),
                        "setup_status": setup.get("setup_status"),
                        "status_label": status_labels.get(
                            setup.get("setup_status"), setup.get("setup_status", "Unknown")
                        ),
                        "setup_reason": setup.get("setup_reason", "No reason supplied."),
                        "rsi14": item.get("rsi14"),
                        "macd_hist": item.get("macd_hist"),
                        "close": item.get("close"),
                        "sma20": item.get("sma20"),
                        "sma50": item.get("sma50"),
                        "risk_flags": ", ".join(signal.risk_flags) or "NONE",
                        "data_source": signal.data_source,
                    })
                except (TypeError, ValueError, KeyError) as exc:
                    swing_rows.append({
                        "symbol": item.get("symbol", "UNKNOWN"),
                        "direction": "NO_TRADE",
                        "setup_status": f"INVALID_SCAN_RESULT: {exc}",
                    })

            st.session_state["wp_latest_swing_allocation_signals"] = [
                signal.to_dict() for signal in swing_signals
            ]

            if swing_rows:
                swing_frame = pd.DataFrame(swing_rows)
                st.subheader("Setup levels")
                level_columns = [
                    "symbol", "direction", "score", "entry_reference",
                    "stop_loss", "target_1", "target_2", "net_rr_1",
                ]
                display_table(swing_frame[
                    [name for name in level_columns if name in swing_frame.columns]
                ])

                st.subheader("Eligibility decisions")
                decision_columns = ["symbol", "status_label", "setup_reason"]
                display_table(swing_frame[
                    [name for name in decision_columns if name in swing_frame.columns]
                ])

                st.subheader("Indicator diagnostics")
                indicator_columns = [
                    "symbol", "rsi14", "macd_hist", "close", "sma20", "sma50",
                ]
                display_table(swing_frame[
                    [name for name in indicator_columns if name in swing_frame.columns]
                ])

                st.subheader("Risk flags")
                flag_columns = ["symbol", "risk_flags"]
                display_table(swing_frame[
                    [name for name in flag_columns if name in swing_frame.columns]
                ])
                eligible_swing_count = sum(
                    signal.direction == "LONG" for signal in swing_signals
                )
                st.metric("Swing candidates eligible for central risk review", eligible_swing_count)
                sources = sorted({
                    str(value) for value in swing_frame.get("data_source", [])
                    if value
                })
                if sources:
                    st.caption("Historical data source: " + " · ".join(sources))

                if settings.operating_mode == "SEMI_AUTOMATED":
                    st.subheader("Swing Paper risk preview and proposal")
                    from paper_trading.trade_preview import build_paper_trade_preview

                    swing_portfolio = get_paper_portfolio(PAPER_DB_PATH)
                    swing_safety = get_paper_kill_switch(PAPER_DB_PATH)
                    swing_preview_by_symbol = {}
                    if swing_portfolio.get("available"):
                        for signal in swing_signals:
                            if signal.direction != "LONG":
                                continue
                            setup = swing_setup_by_symbol[signal.symbol]
                            swing_preview_by_symbol[signal.symbol] = build_paper_trade_preview(
                                setup,
                                symbol=signal.symbol,
                                account=swing_portfolio.get("account"),
                                positions=swing_portfolio.get("positions", []),
                                daily_pnl=swing_portfolio.get("daily_pnl"),
                                safety=swing_safety,
                                round_trip_cost_bps=swing_cost_bps,
                                strategy="SWING",
                            )
                    else:
                        st.info(
                            "Initialize the Paper account before preparing swing proposals."
                        )

                    if swing_preview_by_symbol:
                        swing_preview_rows = [
                            {
                                "symbol": symbol,
                                "status": preview["preview_status"],
                                "quantity": preview["quantity"],
                                "entry": preview["entry_price"],
                                "stop": preview["stop_loss"],
                                "estimated_total_risk": preview["estimated_total_risk"],
                                "reason": preview["reason"],
                            }
                            for symbol, preview in swing_preview_by_symbol.items()
                        ]
                        display_table(pd.DataFrame(swing_preview_rows))
                        ready_swing_symbols = [
                            symbol for symbol, preview in swing_preview_by_symbol.items()
                            if preview["preview_status"] == "READY_FOR_EXPLICIT_PAPER_APPROVAL"
                        ]
                        if ready_swing_symbols:
                            selected_swing_symbol = st.selectbox(
                                "Swing candidate to propose",
                                ready_swing_symbols,
                                key="wp_swing_proposal_symbol",
                            )
                            if st.button(
                                "Send swing candidate to Trade Approval Inbox",
                                key="wp_create_swing_trade_proposal",
                            ):
                                try:
                                    from trading_modes.proposal_factory import (
                                        build_trade_proposal_from_preview,
                                    )
                                    from trading_modes.trade_approval import create_trade_proposal

                                    proposal = build_trade_proposal_from_preview(
                                        swing_scan_by_symbol[selected_swing_symbol],
                                        swing_setup_by_symbol[selected_swing_symbol],
                                        swing_preview_by_symbol[selected_swing_symbol],
                                        strategy="SWING",
                                    )
                                    created = create_trade_proposal(proposal)
                                    st.success(
                                        f"Proposal {created['proposal_id'][:12]} saved as "
                                        f"{created['state']}. No order has been placed."
                                    )
                                except Exception as exc:
                                    st.error(f"Swing proposal could not be created: {exc}")
                        else:
                            st.info(
                                "No swing candidate currently passes the central Paper risk preview. "
                                "Refresh Paper daily P&L and review the displayed block reasons."
                            )

                st.caption(
                    "Diagnostics show the exact configured eligibility reason and the "
                    "indicator values used: RSI(14), MACD histogram, closing price, SMA20 "
                    "and SMA50. LONG means the daily scanner and deterministic setup checks "
                    "passed. It is not an order instruction. In SEMI_AUTOMATED mode, an eligible "
                    "candidate must also pass the central Paper risk preview before a proposal "
                    "can be created."
                )
            else:
                st.info(
                    "No valid daily scanner results are available for swing setup analysis. "
                    "Run the stock scanner first."
                )
        else:
            st.info("Run the scanner to see technical research results.")


    with intraday_tab:
        st.subheader("Automated intraday scanner")
        st.caption(
            "Scans a bounded NSE watchlist using daily, 15-minute and 5-minute "
            "historical candles. Zerodha Kite historical candles are used; "
            "not a live market feed. No orders are placed."
        )
        intraday_default = (
            "RELIANCE\nTCS\nINFY\nHDFCBANK\nICICIBANK"
        )
        intraday_watchlist = st.text_area(
            "Intraday scan universe — up to 25 NSE symbols, one per line",
            value=st.session_state.get("wp_intraday_scan_watchlist", intraday_default),
            height=130,
            key="wp_intraday_scan_watchlist_input",
        )
        st.session_state["wp_intraday_scan_watchlist"] = intraday_watchlist
        intraday_symbols = list(dict.fromkeys(
            line.strip().upper()
            for line in intraday_watchlist.splitlines()
            if line.strip()
        ))
        st.caption(f"{len(intraday_symbols)} unique symbols selected · maximum 25 per scan")

        if st.button(
            "Run automated intraday scan", type="primary",
            key="wp_run_intraday_scan",
            disabled=not capability_active("strategy.intraday"),
        ):
            if not intraday_symbols:
                st.warning("Add at least one NSE symbol.")
            elif len(intraday_symbols) > 25:
                st.error("The automated intraday scanner is limited to 25 symbols per run.")
            else:
                try:
                    from scanner.automated_intraday import scan_intraday_universe
                    with st.spinner(
                        f"Scanning {len(intraday_symbols)} symbols across daily, 15-minute "
                        "and 5-minute timeframes. This may take a few minutes..."
                    ):
                        st.session_state["wp_automated_intraday_results"] = (
                            scan_intraday_universe(intraday_symbols)
                        )
                        st.session_state["wp_automated_intraday_scanned_at"] = pd.Timestamp.now(tz="Asia/Kolkata").isoformat()
                except Exception as exc:
                    st.error(f"Automated intraday scan failed: {exc}")

        automated_results = st.session_state.get("wp_automated_intraday_results")
        if automated_results:
            scan_frame = pd.DataFrame(automated_results)
            visible_scan_columns = [
                "symbol", "overall", "rank_score", "score_direction", "timeframe_conflict", "daily_trend",
                "15m_signal", "15m_bullish_checks", "15m_bearish_checks",
                "5m_signal", "5m_bullish_checks", "5m_bearish_checks",
                "last_intraday_close", "relative_volume", "atr14",
                "data_status", "intraday_age_minutes", "daily_as_of_ist",
                "intraday_as_of_ist", "data_source", "error",
            ]
            scan_frame = scan_frame[
                [name for name in visible_scan_columns if name in scan_frame.columns]
            ]
            if "timeframe_conflict" in scan_frame.columns:
                scan_frame["timeframe_conflict"] = scan_frame["timeframe_conflict"].map(
                    {True: "YES", False: "NO"}
                )
            display_table(scan_frame)

            st.subheader("ATR-based research trade setups")
            from scanner.trade_setup import build_intraday_trade_setup

            cost_bps = st.number_input(
                "Illustrative round-trip trading cost (bps)",
                min_value=0.0, max_value=500.0, value=20.0, step=5.0,
                help="Assumption for research comparison only; not an exact Zerodha fee/tax quote.",
                key="wp_intraday_round_trip_cost_bps",
            )
            setup_rows = []
            eligible_candidates = []
            intraday_allocation_signals = []
            from scanner.signal_adapters import intraday_result_to_signal
            for item in automated_results:
                if item.get("overall") == "DATA_ERROR":
                    continue
                setup = build_intraday_trade_setup(
                    item, round_trip_cost_bps=cost_bps
                )
                setup_rows.append({"symbol": item.get("symbol"), **setup})
                try:
                    intraday_allocation_signals.append(
                        intraday_result_to_signal(item, setup).to_dict()
                    )
                except (TypeError, ValueError, KeyError):
                    pass
                if setup.get("setup_status") == "ELIGIBLE_FOR_PAPER_RISK_REVIEW":
                    eligible_candidates.append((item.get("symbol"), setup))
            st.session_state["wp_latest_intraday_allocation_signals"] = (
                intraday_allocation_signals
            )
            if setup_rows:
                setup_frame = pd.DataFrame(setup_rows)
                setup_columns = [
                    "symbol", "setup_status", "entry_trigger", "trigger_status",
                    "entry_low", "entry_high", "stop_loss", "stop_method",
                    "target_1", "target_2", "resistance_20bar", "resistance_flag",
                    "net_risk_reward_1", "net_risk_reward_2",
                    "estimated_cost_per_share", "structural_risk_atr",
                    "quantity_status", "setup_reason",
                ]
                display_table(setup_frame[
                    [name for name in setup_columns if name in setup_frame.columns]
                ])
                st.caption(
                    "Entry trigger is the latest completed 5-minute candle high. "
                    "Stop uses the tighter of 1.5 ATR or the 20-bar swing low buffer; "
                    "setups with stop distance above 2 ATR are rejected. Targets are 1.5R/2.5R. "
                    "Net R:R deducts the illustrative round-trip cost assumption."
                )
                st.subheader("Central risk-engine Paper trade preview")
                st.caption(
                    "Read-only sizing preview for eligible setups. It uses the isolated "
                    "Paper ledger, current daily P&L snapshot and persistent entry kill switch. "
                    "It does not submit or record an order."
                )
                from datetime import datetime
                from zoneinfo import ZoneInfo
                from data.market_calendar import is_trading_day

                risk_refresh_date = datetime.now(
                    ZoneInfo("Asia/Kolkata")
                ).date()
                try:
                    risk_refresh_is_trading_day = is_trading_day(
                        "NSE", risk_refresh_date
                    )
                    risk_calendar_available = True
                except Exception as calendar_error:
                    risk_refresh_is_trading_day = False
                    risk_calendar_available = False
                    st.error(
                        "NSE calendar could not be verified. Paper risk refresh is "
                        f"disabled for safety: {calendar_error}"
                    )

                if risk_calendar_available and not risk_refresh_is_trading_day:
                    st.info(
                        "NSE is closed today. Daily Paper P&L baselines and risk "
                        "snapshots can only be refreshed on an NSE trading day. "
                        "Try again on the next exchange trading day."
                    )

                if st.button(
                    "Refresh Paper risk snapshot",
                    key="wp_refresh_paper_risk_snapshot",
                    disabled=not risk_refresh_is_trading_day or not risk_calendar_available,
                ):
                    try:
                        from brokers.zerodha.client import get_authenticated_client
                        from paper_trading.daily_pnl_tracker import (
                            capture_opening_baseline, update_daily_pnl,
                        )

                        quote_client = get_authenticated_client()
                        portfolio = get_paper_portfolio(PAPER_DB_PATH)
                        today = risk_refresh_date.isoformat()
                        daily = portfolio.get("daily_pnl") if portfolio.get("available") else None
                        if not daily or daily.get("trading_day") != today or not daily.get("baseline_at"):
                            capture_opening_baseline(quote_client, db_path=PAPER_DB_PATH)
                        update_daily_pnl(quote_client, db_path=PAPER_DB_PATH)
                        st.success("Paper daily P&L and account snapshot refreshed from validated Zerodha quotes.")
                        st.rerun()
                    except Exception as exc:
                        st.error(f"Paper risk snapshot could not be refreshed: {exc}")

                if not eligible_candidates:
                    st.info(
                        "No scanner setups currently qualify for Paper risk review. "
                        "The system will not calculate a trade size for ineligible setups."
                    )
                else:
                    paper_portfolio = get_paper_portfolio(PAPER_DB_PATH)
                    paper_safety = get_paper_kill_switch(PAPER_DB_PATH)
                    from paper_trading.trade_preview import build_paper_trade_preview

                    preview_rows = []
                    preview_by_symbol = {}
                    setup_by_symbol = {}
                    scan_result_by_symbol = {
                        str(item.get("symbol", "")).strip().upper(): item
                        for item in automated_results
                    }
                    for candidate_symbol, candidate_setup in eligible_candidates:
                        preview = build_paper_trade_preview(
                            candidate_setup,
                            symbol=candidate_symbol,
                            account=paper_portfolio.get("account") if paper_portfolio.get("available") else None,
                            positions=paper_portfolio.get("positions", []),
                            daily_pnl=paper_portfolio.get("daily_pnl"),
                            safety=paper_safety,
                            round_trip_cost_bps=cost_bps,
                            strategy="INTRADAY",
                        )
                        preview_by_symbol[candidate_symbol] = preview
                        setup_by_symbol[candidate_symbol] = candidate_setup
                        preview_rows.append({
                            "symbol": candidate_symbol,
                            "preview_status": preview["preview_status"],
                            "quantity": preview["quantity"],
                            "entry": preview["entry_price"],
                            "stop": preview["stop_loss"],
                            "target_1": preview["target_1"],
                            "target_2": preview["target_2"],
                            "estimated_stop_risk": preview["estimated_stop_risk"],
                            "estimated_total_risk": preview["estimated_total_risk"],
                            "required_cash": preview["required_cash"],
                            "available_cash": preview["available_cash"],
                            "remaining_cash": preview["remaining_cash"],
                            "reason": preview["reason"],
                        })
                    display_table(preview_rows)
                    st.warning(
                        "A READY preview is not an order approval. Risk estimates assume the "
                        "stop executes as planned; gaps, slippage and actual fees can increase losses."
                    )

                    if settings.operating_mode == "SEMI_AUTOMATED":
                        st.subheader("Create semi-automated approval proposal")
                        st.caption(
                            "This saves the selected eligible scanner candidate to the Trade "
                            "Approval Inbox. It does not approve or execute an order."
                        )
                        if st.button(
                            "Send candidate to Trade Approval Inbox",
                            key="wp_create_intraday_trade_proposal",
                            disabled=(
                                selected_preview["preview_status"]
                                != "READY_FOR_EXPLICIT_PAPER_APPROVAL"
                            ),
                        ):
                            try:
                                from trading_modes.proposal_factory import (
                                    build_trade_proposal_from_preview,
                                )
                                from trading_modes.trade_approval import create_trade_proposal

                                scan_result = scan_result_by_symbol.get(
                                    str(selected_candidate).strip().upper()
                                )
                                if scan_result is None:
                                    raise ValueError(
                                        "The original scanner result is unavailable. Run the scan again."
                                    )
                                proposal = build_trade_proposal_from_preview(
                                    scan_result,
                                    setup_by_symbol[selected_candidate],
                                    selected_preview,
                                    strategy="INTRADAY",
                                )
                                created = create_trade_proposal(proposal)
                                st.success(
                                    f"Proposal {created['proposal_id'][:12]} saved as "
                                    f"{created['state']}. No order has been placed."
                                )
                            except Exception as exc:
                                st.error(f"Proposal could not be created: {exc}")

                    st.subheader("Manual Paper order confirmation")
                    st.caption(f"Active operating mode: {settings.operating_mode}")
                    if settings.operating_mode != "MANUAL":
                        st.warning(
                            "Manual Paper entries are disabled because the active operating "
                            f"mode is {settings.operating_mode}. Use its dedicated workflow only "
                            "after that workflow has been implemented and validated."
                        )
                    st.caption(
                        "This submits a simulated BUY to the isolated Paper ledger only. "
                        "Before recording a fill, WealthPilot re-fetches a fresh Zerodha quote "
                        "and rechecks price deviation, daily loss, available cash, stops and the kill switch. "
                        "No Zerodha broker order is sent."
                    )
                    selected_candidate = st.selectbox(
                        "Candidate to approve",
                        list(preview_by_symbol),
                        key="wp_paper_approval_symbol",
                    )
                    selected_preview = preview_by_symbol[selected_candidate]
                    st.write({
                        "Status": selected_preview["preview_status"],
                        "Quantity": selected_preview["quantity"],
                        "Indicative entry": selected_preview["entry_price"],
                        "Stop-loss": selected_preview["stop_loss"],
                        "Estimated total risk": selected_preview["estimated_total_risk"],
                        "Estimated cash required": selected_preview["required_cash"],
                    })
                    approval_confirmed = st.checkbox(
                        "I approve this simulated NSE BUY in Paper mode only.",
                        key="wp_paper_order_approval_confirmed",
                    )
                    if st.button(
                        "Approve and execute Paper BUY",
                        type="primary",
                        key="wp_execute_approved_paper_buy",
                        disabled=(
                            settings.operating_mode != "MANUAL"
                            or selected_preview["preview_status"] != "READY_FOR_EXPLICIT_PAPER_APPROVAL"
                            or not approval_confirmed
                        ),
                    ):
                        try:
                            from brokers.zerodha.client import get_authenticated_client
                            from paper_trading.safe_execution import execute_approved_paper_order

                            with st.spinner("Revalidating fresh Zerodha quote and Paper risk controls..."):
                                execution = execute_approved_paper_order(
                                    symbol=selected_candidate,
                                    exchange="NSE",
                                    quantity=selected_preview["quantity"],
                                    entry_price=selected_preview["entry_price"],
                                    stop_price=selected_preview["stop_loss"],
                                    quote_client=get_authenticated_client(),
                                    fee_rate=0.001,
                                    db_path=PAPER_DB_PATH,
                                    strategy="INTRADAY",
                                    explicit_user_action=True,
                                )
                            st.success(
                                f"Paper BUY filled: {execution['quantity']} {selected_candidate} "
                                f"at ₹{execution['price']:.2f}. Paper order #{execution['order_id']}."
                            )
                            st.session_state["wp_paper_order_approval_confirmed"] = False
                            st.rerun()
                        except Exception as exc:
                            st.error(f"Paper BUY was not executed: {exc}")

            successful = sum(
                1 for item in automated_results if item.get("overall") != "DATA_ERROR"
            )
            st.caption(
                f"{successful}/{len(automated_results)} symbols scanned successfully. "
                "Ranking uses daily/15m/5m alignment and relative volume; it is not a probability "
                "or recommendation. Data status and candle age are shown; Zerodha historical candles are not streaming live quotes."
            )
            st.warning(
                "Zerodha-data research scanner. ATR levels are indicative calculations, not "
                "approved orders or guaranteed fills. Any Paper preview is read-only "
                "and requires a separate explicit approval workflow before execution."
            )
        else:
            st.info("Run the automated intraday scan to compare the selected NSE symbols.")

def render_analytics():
    page_header(
        "Backtesting & Analytics",
        "Test strategy rules, evaluate scanner signals and review out-of-sample validation plans.",
    )
    strategy_tab, swing_tab, portfolio_tab, scanner_tab, walk_forward_tab = st.tabs([
        "Strategy Backtesting",
        "Swing Strategy Backtest",
        "Portfolio Strategy Backtest",
        "Scanner Performance",
        "Walk-Forward Validation",
    ])

    with strategy_tab:
        st.subheader("Moving Average + RSI strategy")
        st.caption(
            "Long-only research baseline: enter when Close > SMA20 > SMA50 and "
            "RSI is 45–70; exit when Close < SMA20 or RSI >= 75. Signals execute "
            "at the following session open."
        )
        c1, c2, c3 = st.columns([2, 1, 1])
        strategy_symbol = c1.text_input(
            "Stock symbol", "RELIANCE.NS", key="wp_strategy_bt_symbol"
        )
        strategy_period = c2.selectbox(
            "Historical period", ["1y", "2y", "5y"], index=1,
            key="wp_strategy_bt_period",
        )
        initial_capital = c3.number_input(
            "Initial capital (₹)", min_value=1000.0,
            max_value=100000000.0, value=50000.0, step=5000.0,
            key="wp_strategy_bt_capital",
        )
        fee_rate = st.number_input(
            "Estimated fee per side (%)",
            min_value=0.0, max_value=2.0, value=0.1, step=0.05,
            key="wp_strategy_bt_fee",
            help="Simplified per-side fee assumption; not a full Indian tax/charges model.",
        ) / 100.0
        if st.button(
            "Run strategy backtest", type="primary",
            key="wp_run_strategy_backtest",
            disabled=not capability_active("research.backtesting", "strategy.swing"),
        ):
            try:
                require_capabilities(("research.backtesting", "strategy.swing"))
                with st.spinner("Running moving-average/RSI historical simulation..."):
                    strategy_prices = fetch_history(
                        strategy_symbol.strip(), period=strategy_period, interval="1d"
                    )
                    strategy_result = run_backtest(
                        strategy_prices,
                        initial_capital=initial_capital,
                        fee_rate=fee_rate,
                    )
                st.session_state["wp_strategy_backtest_result"] = {
                    **strategy_result,
                    "symbol": strategy_symbol.strip().upper(),
                    "period": strategy_period,
                }
            except Exception as exc:
                st.error(f"Strategy backtest could not be completed: {exc}")

        strategy_result = st.session_state.get("wp_strategy_backtest_result")
        if strategy_result:
            st.caption(
                f'{strategy_result["symbol"]} · {strategy_result["period"]} · '
                "daily historical candles"
            )
            m1, m2, m3, m4 = st.columns(4)
            m1.metric("Initial capital", money(strategy_result["initial_capital"]))
            m2.metric("Final equity", money(strategy_result["final_equity"]))
            m3.metric(
                "Total return",
                f'{strategy_result["total_return_pct"]:.2f}%',
            )
            m4.metric(
                "Maximum drawdown",
                f'{strategy_result["max_drawdown_pct"]:.2f}%',
            )
            st.metric("Trade events (entries + exits)", strategy_result["trade_events"])
            st.line_chart(strategy_result["equity_curve"])
            st.warning(
                "This is a simplified, all-in/all-out strategy backtest. It does not "
                "model slippage, liquidity, partial fills, taxes or all broker charges. "
                "It is not a live or Paper trade recommendation."
            )
        else:
            st.info("Run the strategy backtest to view its equity curve and results.")

    with swing_tab:
        st.subheader("Daily swing strategy — historical validation")
        st.caption(
            "Replays the current daily scanner and swing eligibility rules. "
            "Signals are evaluated at a completed daily close and entered at the "
            "next session open. Stop-loss and Target 2 are simulated using daily OHLC. "
            "If stop and target are both touched in one candle, stop is assumed first."
        )
        sc1, sc2, sc3 = st.columns([2, 1, 1])
        swing_bt_symbol = sc1.text_input(
            "NSE stock symbol", "RELIANCE.NS", key="wp_swing_bt_symbol"
        )
        swing_bt_period = sc2.selectbox(
            "Historical period", ["2y", "3y", "5y"], index=2,
            key="wp_swing_bt_period",
        )
        swing_bt_cost = sc3.number_input(
            "Round-trip cost (bps)", min_value=0.0, max_value=500.0,
            value=20.0, step=5.0, key="wp_swing_bt_cost",
            help="Illustrative combined cost assumption, not an exact Zerodha fee/tax quote.",
        )
        swing_bt_holding = st.selectbox(
            "Maximum holding period (sessions)", [5, 10, 15, 20, 30],
            index=3, key="wp_swing_bt_holding",
        )
        if st.button(
            "Run swing strategy backtest", type="primary",
            key="wp_run_swing_backtest",
            disabled=not capability_active("research.backtesting", "strategy.swing"),
        ):
            try:
                require_capabilities(("research.backtesting", "strategy.swing"))
                from scanner.swing_backtest import evaluate_swing_strategy_history

                with st.spinner(
                    "Replaying daily swing signals, entries, stops and targets..."
                ):
                    swing_prices = fetch_history(
                        swing_bt_symbol.strip(),
                        period=swing_bt_period,
                        interval="1d",
                    )
                    swing_bt_result = evaluate_swing_strategy_history(
                        swing_prices,
                        symbol=swing_bt_symbol.strip().upper(),
                        round_trip_cost_bps=float(swing_bt_cost),
                        holding_sessions=int(swing_bt_holding),
                    )
                st.session_state["wp_swing_backtest_result"] = swing_bt_result
            except Exception as exc:
                st.error(f"Swing strategy backtest could not be completed: {exc}")

        swing_bt_result = st.session_state.get("wp_swing_backtest_result")
        if swing_bt_result:
            st.caption(
                f'{swing_bt_result["symbol"]} · {swing_bt_result["date_start"]} to '
                f'{swing_bt_result["date_end"]} · '
                f'{swing_bt_result["round_trip_cost_bps"]:.1f} bps round-trip cost · '
                f'{swing_bt_result["holding_sessions"]} session maximum hold'
            )
            summary = swing_bt_result["summary"]
            m1, m2, m3, m4 = st.columns(4)
            m1.metric("Completed trades", summary["trades"])
            m2.metric(
                "Win rate",
                f'{summary["win_rate_pct"]:.2f}%' if summary["win_rate_pct"] is not None else "N/A",
            )
            m3.metric(
                "Net expectancy / trade",
                f'{summary["expectancy_per_trade_pct"]:.3f}%' if summary["expectancy_per_trade_pct"] is not None else "N/A",
            )
            m4.metric(
                "Profit factor",
                f'{summary["profit_factor"]:.2f}' if summary["profit_factor"] is not None else "N/A",
            )
            m5, m6, m7, m8 = st.columns(4)
            m5.metric(
                "Compounded return",
                f'{summary["compounded_return_pct"]:.2f}%' if summary["compounded_return_pct"] is not None else "N/A",
            )
            m6.metric(
                "Trade-sequence drawdown",
                f'{summary["trade_sequence_drawdown_pct"]:.2f}%' if summary["trade_sequence_drawdown_pct"] is not None else "N/A",
            )
            m7.metric(
                "Target 1 hit rate",
                f'{summary["target_1_hit_rate_pct"]:.1f}%' if summary["target_1_hit_rate_pct"] is not None else "N/A",
            )
            m8.metric(
                "Stop-loss exit rate",
                f'{summary["stop_loss_rate_pct"]:.1f}%' if summary["stop_loss_rate_pct"] is not None else "N/A",
            )
            st.subheader("Exit outcomes and trade log")
            display_table(swing_bt_result["trades"])
            st.subheader("Why signals were rejected")
            display_table(swing_bt_result["rejection_counts"])
            st.caption(
                f'Skipped overlapping eligible signals: '
                f'{swing_bt_result["skipped_overlapping_signals"]}'
            )
            st.caption(swing_bt_result["methodology"])
            if summary["trades"] < 30:
                st.warning(
                    "Small historical sample: fewer than 30 completed trades. "
                    "Treat all performance metrics as preliminary."
                )
            st.warning(
                "Research only. This is a single-symbol, non-overlapping trade study, "
                "not a portfolio simulation. It does not model position sizing, "
                "partial fills, liquidity, market impact, taxes or exact broker charges. "
                "Daily OHLC cannot reveal intraday price order; stop-first is assumed "
                "when stop and target are both touched."
            )
        else:
            st.info(
                "Run this evaluation on one NSE symbol first. Five years of daily "
                "history is recommended to build a broader historical sample."
            )

    with portfolio_tab:
        st.subheader("Multi-stock swing strategy — shared portfolio simulation")
        st.caption(
            "Tests the existing swing rules across multiple NSE stocks using one shared "
            "cash balance, a common risk budget and a global position limit. This is "
            "historical research only; it does not read or modify your Paper ledger."
        )
        default_symbols = (
            "RELIANCE.NS\nTCS.NS\nINFY.NS\nHDFCBANK.NS\nICICIBANK.NS\n"
            "SBIN.NS\nLT.NS\nITC.NS\nBHARTIARTL.NS\nAXISBANK.NS"
        )
        portfolio_symbols_text = st.text_area(
            "NSE universe — one NSE symbol per line",
            value=st.session_state.get("wp_portfolio_bt_symbols", default_symbols),
            height=180,
            key="wp_portfolio_bt_symbols_input",
        )
        st.session_state["wp_portfolio_bt_symbols"] = portfolio_symbols_text
        portfolio_symbols = list(dict.fromkeys(
            line.strip().upper()
            for line in portfolio_symbols_text.splitlines()
            if line.strip()
        ))
        p1, p2, p3 = st.columns(3)
        portfolio_period = p1.selectbox(
            "Historical period", ["2y", "3y", "5y"], index=2,
            key="wp_portfolio_bt_period",
        )
        paper_state = get_paper_portfolio(PAPER_DB_PATH)
        default_capital = (
            float(paper_state["account"]["initial_capital"])
            if paper_state.get("available") and paper_state.get("account")
            else 60_000.0
        )
        portfolio_capital = p2.number_input(
            "Simulation capital (₹)", min_value=1000.0,
            max_value=100000000.0, value=default_capital, step=5000.0,
            key="wp_portfolio_bt_capital",
            help="Defaults to the current Paper allocation when the Paper ledger is available. The simulation remains isolated.",
        )
        portfolio_cost = p3.number_input(
            "Estimated round-trip costs (bps)", min_value=0.0,
            max_value=500.0, value=20.0, step=5.0,
            key="wp_portfolio_bt_cost",
        )
        p4, p5, p6 = st.columns(3)
        portfolio_holding = p4.selectbox(
            "Maximum holding period (sessions)", [5, 10, 15, 20, 30],
            index=3, key="wp_portfolio_bt_holding",
        )
        portfolio_risk = p5.number_input(
            "Risk budget per trade (%)", min_value=0.1, max_value=2.0,
            value=0.5, step=0.1, key="wp_portfolio_bt_risk",
            help="Initial capital risk budget. This does not change the live or Paper risk settings.",
        )
        portfolio_max_positions = p6.number_input(
            "Maximum concurrent positions", min_value=1, max_value=20,
            value=3, step=1, key="wp_portfolio_bt_max_positions",
        )
        if st.button(
            "Run multi-stock portfolio backtest", type="primary",
            key="wp_run_portfolio_swing_backtest",
            disabled=not capability_active("research.backtesting", "strategy.swing"),
        ):
            if not portfolio_symbols:
                st.warning("Add at least one NSE symbol.")
            elif len(portfolio_symbols) > 30:
                st.warning("Use no more than 30 symbols per run to keep data requests manageable.")
            else:
                try:
                    require_capabilities(("research.backtesting", "strategy.swing"))
                    from scanner.swing_portfolio_backtest import evaluate_swing_portfolio

                    histories = {}
                    failed_symbols = []
                    with st.spinner(f"Loading daily history for {len(portfolio_symbols)} stocks..."):
                        for stock_symbol in portfolio_symbols:
                            try:
                                stock_history = fetch_history(
                                    stock_symbol, period=portfolio_period, interval="1d"
                                )
                                if stock_history is None or stock_history.empty:
                                    failed_symbols.append({"symbol": stock_symbol, "reason": "No historical candles returned"})
                                else:
                                    histories[stock_symbol] = stock_history
                            except Exception as data_error:
                                failed_symbols.append({"symbol": stock_symbol, "reason": str(data_error)[:180]})
                    benchmark_history = fetch_history(
                        "^NSEI", period=portfolio_period, interval="1d"
                    )
                    if not histories:
                        raise ValueError("No usable stock histories were downloaded.")
                    portfolio_result = evaluate_swing_portfolio(
                        histories,
                        initial_capital=float(portfolio_capital),
                        round_trip_cost_bps=float(portfolio_cost),
                        holding_sessions=int(portfolio_holding),
                        risk_per_trade_pct=float(portfolio_risk),
                        max_positions=int(portfolio_max_positions),
                        benchmark=benchmark_history,
                    )
                    portfolio_result["failed_symbols"] = pd.DataFrame(failed_symbols)
                    st.session_state["wp_portfolio_swing_backtest_result"] = portfolio_result
                except Exception as exc:
                    st.error(f"Portfolio backtest could not be completed: {exc}")

        portfolio_result = st.session_state.get("wp_portfolio_swing_backtest_result")
        if portfolio_result:
            summary = portfolio_result["summary"]
            st.caption(
                f'{len(portfolio_result["symbols"])} symbols · {portfolio_result["date_start"]} to '
                f'{portfolio_result["date_end"]} · shared-capital simulation'
            )
            q1, q2, q3, q4 = st.columns(4)
            q1.metric("Final equity", money(summary["final_equity"]))
            q2.metric("Portfolio return", f'{summary["total_return_pct"]:.2f}%')
            q3.metric("CAGR", f'{summary["cagr_pct"]:.2f}%')
            q4.metric("Maximum drawdown", f'{summary["max_drawdown_pct"]:.2f}%')
            q5, q6, q7, q8 = st.columns(4)
            q5.metric("Completed trades", summary["trades"])
            q6.metric(
                "Win rate",
                f'{summary["win_rate_pct"]:.1f}%' if summary["win_rate_pct"] is not None else "N/A",
            )
            q7.metric(
                "Profit factor",
                f'{summary["profit_factor"]:.2f}' if summary["profit_factor"] is not None else "N/A",
            )
            q8.metric(
                "NIFTY 50 return",
                f'{summary["benchmark_return_pct"]:.2f}%' if summary["benchmark_return_pct"] is not None else "N/A",
            )
            equity_plot = portfolio_result["equity_curve"].set_index("date")[["equity"]]
            st.subheader("Portfolio equity curve")
            st.line_chart(equity_plot)
            st.subheader("Executed simulated trades")
            display_table(portfolio_result["trades"])
            st.subheader("Entries skipped by portfolio constraints")
            display_table(portfolio_result["skipped_entries"])
            st.subheader("Signal rejection diagnostics")
            display_table(portfolio_result["rejection_counts"])
            if not portfolio_result["failed_symbols"].empty:
                st.subheader("Symbols with data errors")
                display_table(portfolio_result["failed_symbols"])
            st.caption(portfolio_result["methodology"])
            if summary["trades"] < 30:
                st.warning("Fewer than 30 completed portfolio trades: performance metrics are preliminary.")
            st.warning(
                "Research only. Historical data may contain survivorship and data-quality bias. "
                "The simulation estimates costs and does not model market impact, liquidity, "
                "partial fills, exact Indian taxes or intraday price ordering."
            )
        else:
            st.info(
                "Start with the default 10 liquid NSE symbols. Five years is recommended; "
                "you can edit the universe and risk assumptions before running."
            )

    with scanner_tab:
        st.subheader("Scanner signal performance")
        c1, c2, c3 = st.columns([2, 1, 1])
        symbol = c1.text_input(
            "Stock symbol", "RELIANCE.NS", key="wp_eval_symbol"
        )
        period = c2.selectbox(
            "Historical period", ["1y", "2y", "5y"], index=1,
            key="wp_eval_period",
        )
        cost_bps = c3.number_input(
            "Costs (bps)", min_value=0.0,
            max_value=500.0, value=20.0, step=5.0,
            help="Illustrative combined fees and slippage estimate. "
                 "Not a broker/exchange tax calculation.",
        )
        minimum_score = st.slider(
            "Minimum score for simulated entries",
            min_value=50, max_value=95, value=70, step=5,
            key="wp_eval_minimum_score",
        )
        if st.button(
            "Evaluate scanner history", type="primary", key="wp_evaluate_scanner",
            disabled=not capability_active("research.backtesting", "strategy.swing"),
        ):
            try:
                require_capabilities(("research.backtesting", "strategy.swing"))
                with st.spinner("Evaluating historical signals and Nifty 50..."):
                    prices = fetch_history(
                        symbol.strip(), period=period, interval="1d"
                    )
                    benchmark = fetch_history(
                        "^NSEI", period=period, interval="1d"
                    )
                    result = evaluate_scanner_history(
                        prices,
                        benchmark,
                        symbol=symbol.strip().upper(),
                        benchmark_symbol="^NSEI",
                        round_trip_cost_bps=cost_bps,
                        minimum_score=minimum_score,
                    )
                st.session_state["wp_scanner_evaluation"] = result
            except Exception as exc:
                st.error(f"Scanner evaluation could not be completed: {exc}")

        result = st.session_state.get("wp_scanner_evaluation")
        if result:
            st.subheader("Evaluation coverage")
            st.caption(
                f'{result["symbol"]} · {result["date_start"]} to '
                f'{result["date_end"]} · {result["event_count"]:,} '
                f'signal/horizon observations · benchmark: '
                f'{result["benchmark_symbol"] or "not available"}'
            )
            st.subheader("Score-band forward returns")
            display_table(result["score_bands"])
            st.subheader("Non-overlapping threshold simulation")
            display_table(result["threshold_simulation"])
            st.caption(
                "Metrics include expectancy, profit factor, gross winning/losing "
                "return totals, compounded return and trade-sequence drawdown. "
                "Compounding assumes sequential full-capital reinvestment."
            )
            st.caption(result["methodology"])
            if result["threshold_simulation"]["trades"].max() < 30:
                st.warning(
                    "Small historical sample: fewer than 30 non-overlapping trades "
                    "were generated for at least one horizon. Treat metrics as preliminary."
                )
            st.warning(
                "Historical results are not predictions. Score-band event studies "
                "contain overlapping observations; use the separate non-overlapping "
                "simulation for a more realistic single-instrument view. Costs are estimates."
            )
        else:
            st.info(
                "Run an evaluation to measure 5-, 10- and 20-session outcomes "
                "for each score band and compare with Nifty 50."
            )

    with walk_forward_tab:
        st.subheader("Rolling walk-forward validation")
        st.caption(
            "The score threshold is selected using only completed trades in each "
            "training window, then frozen for the next unseen test window."
        )
        c1, c2, c3 = st.columns([2, 1, 1])
        wf_symbol = c1.text_input(
            "Stock symbol", "RELIANCE.NS", key="wp_wf_symbol"
        )
        wf_period = c2.selectbox(
            "Historical period", ["3y", "5y"], index=1, key="wp_wf_period"
        )
        wf_horizon = c3.selectbox(
            "Holding horizon (sessions)", [5, 10, 20], index=0,
            key="wp_wf_horizon",
        )
        c4, c5, c6 = st.columns(3)
        wf_train = c4.number_input(
            "Training window (sessions)", min_value=100, max_value=1000,
            value=252, step=21, key="wp_wf_train",
        )
        wf_test = c5.number_input(
            "Unseen test window (sessions)", min_value=20, max_value=252,
            value=63, step=21, key="wp_wf_test",
        )
        wf_step = c6.number_input(
            "Roll forward by (sessions)", min_value=20, max_value=252,
            value=63, step=21, key="wp_wf_step",
        )
        wf_cost = st.number_input(
            "Estimated round-trip costs (bps)", min_value=0.0,
            max_value=500.0, value=20.0, step=5.0,
            key="wp_wf_cost",
        )
        wf_min_trades = st.number_input(
            "Minimum completed training trades", min_value=1,
            max_value=100, value=5, step=1, key="wp_wf_min_trades",
        )
        if st.button(
            "Run walk-forward validation", type="primary",
            key="wp_run_walk_forward",
            disabled=not capability_active("research.backtesting", "strategy.swing"),
        ):
            try:
                require_capabilities(("research.backtesting", "strategy.swing"))
                from scanner.walk_forward import walk_forward_validate

                with st.spinner("Running rolling training and unseen test windows..."):
                    wf_prices = fetch_history(
                        wf_symbol.strip(), period=wf_period, interval="1d"
                    )
                    wf_result = walk_forward_validate(
                        wf_prices,
                        symbol=wf_symbol.strip().upper(),
                        horizon=int(wf_horizon),
                        round_trip_cost_bps=float(wf_cost),
                        train_sessions=int(wf_train),
                        test_sessions=int(wf_test),
                        step_sessions=int(wf_step),
                        minimum_training_trades=int(wf_min_trades),
                    )
                st.session_state["wp_walk_forward_result"] = wf_result
            except Exception as exc:
                st.error(f"Walk-forward validation could not be completed: {exc}")

        wf_result = st.session_state.get("wp_walk_forward_result")
        if wf_result:
            st.subheader("Out-of-sample aggregate")
            summary = wf_result["out_of_sample_summary"]
            m1, m2, m3, m4 = st.columns(4)
            m1.metric("Completed test trades", summary["trades"])
            m2.metric(
                "Win rate",
                f'{summary["win_rate_pct"]:.2f}%' if summary["win_rate_pct"] is not None else "N/A",
            )
            m3.metric(
                "Expectancy / trade",
                f'{summary["expectancy_per_trade_pct"]:.3f}%' if summary["expectancy_per_trade_pct"] is not None else "N/A",
            )
            m4.metric(
                "Profit factor",
                f'{summary["profit_factor"]:.2f}' if summary["profit_factor"] is not None else "N/A",
            )
            st.caption(
                f'{wf_result["symbol"]} · {wf_result["tested_fold_count"]}/'
                f'{wf_result["fold_count"]} folds had sufficient training trades · '
                f'{wf_result["horizon_sessions"]}-session holding horizon · '
                f'{wf_result["round_trip_cost_bps"]:.1f} bps estimated round-trip cost'
            )
            st.subheader("Fold-by-fold training and unseen test results")
            display_table(wf_result["folds"])
            st.caption(wf_result["methodology"])
            st.warning(
                "Research only. Thresholds are selected in-sample within each "
                "training window and evaluated only in the following test window. "
                "This is not a position-sized portfolio simulation and does not "
                "include slippage, taxes, liquidity or broker execution."
            )
        else:
            st.info(
                "Choose a symbol and window sizes, then run validation. "
                "Five years of daily history is recommended for multiple folds."
            )


def render_portfolio():
    if selected_mode == "PAPER":
        page_header(
            "Paper Portfolio",
            "Simulated balances, positions and P&L from the isolated paper ledger.",
        )
        portfolio = get_paper_portfolio()
        if not portfolio["available"]:
            st.info(portfolio["reason"])
            st.caption("No live broker data is shown in Paper mode.")
            return

        account = portfolio["account"]
        daily = portfolio["daily_pnl"]

        st.subheader("Adjust paper trading capital")
        st.caption(
            "Change the total simulated allocation. Increasing adds paper cash; "
            "decreasing withdraws only uninvested available cash. Open positions "
            "and trade history are preserved."
        )
        with st.form("paper_capital_adjustment_form"):
            new_paper_capital = st.number_input(
                "New total paper capital (₹)",
                min_value=1.0,
                value=float(account["initial_capital"]),
                step=1000.0,
                key="wp_new_paper_capital",
            )
            adjustment_note = st.text_input(
                "Reason (optional)",
                max_chars=250,
                key="wp_paper_capital_note",
            )
            capital_submitted = st.form_submit_button(
                "Update paper capital",
                type="primary",
            )
        if capital_submitted:
            try:
                adjustment = adjust_paper_capital(
                    new_paper_capital,
                    note=adjustment_note,
                    db_path=PAPER_DB_PATH,
                )
                if adjustment["changed"]:
                    st.success(
                        f'Paper allocation updated to {money(adjustment["new_capital"])}. '
                        f'Available cash is now {money(adjustment["available_cash"])}.'
                    )
                else:
                    st.info("The new amount matches the current paper allocation.")
                st.rerun()
            except (ValueError, RuntimeError) as exc:
                st.error(str(exc))

        a, b, c = st.columns(3)
        a.metric("Initial paper capital", money(account["initial_capital"]))
        b.metric("Available paper cash", money(account["available_cash"]))
        c.metric("Lifetime realised P&L", money(account["realized_pnl"]))

        st.subheader("Paper daily P&L")
        if daily:
            d1, d2, d3 = st.columns(3)
            d1.metric("Opening equity", money(daily["opening_equity"]))
            d2.metric("Realised today", money(daily["realized_pnl"]))
            d3.metric(
                "Daily mark-to-market component",
                money(daily["daily_mark_to_market_pnl"]),
            )
            st.caption(
                f'Baseline: {daily["baseline_type"] or "UNKNOWN"} · '
                f'{daily["baseline_at"] or "Timestamp unavailable"} · '
                f'Trading day: {daily["trading_day"]}'
            )
        else:
            st.info("No paper daily P&L baseline has been recorded yet.")

        st.subheader("F&O Paper positions")
        st.caption(
            "Cash and derivatives use the same Paper account and capital pool. "
            "F&O positions are shown separately here to avoid hiding derivative exposure."
        )
        try:
            from paper_trading.derivative_ledger import (
                get_derivative_positions, initialize_derivative_ledger,
            )
            initialize_derivative_ledger(None, db_path=PAPER_DB_PATH)
            derivative_positions = get_derivative_positions(PAPER_DB_PATH)
            if derivative_positions:
                derivative_rows = []
                for position in derivative_positions:
                    average = position.get("average_price_paise")
                    mark = position.get("mark_price_paise")
                    stop = position.get("stop_price_paise")
                    target = position.get("target_price_paise")
                    derivative_rows.append({
                        "Contract": position.get("symbol"),
                        "Underlying": position.get("underlying"),
                        "Type": position.get("instrument_kind"),
                        "Right": position.get("option_right") or "—",
                        "Expiry": position.get("expiry"),
                        "Holding": position.get("holding_style"),
                        "Lots": position.get("lots"),
                        "Quantity": position.get("quantity"),
                        "Average price": average / 100 if average is not None else None,
                        "Current mark": mark / 100 if mark is not None else None,
                        "Stop": stop / 100 if stop is not None else None,
                        "Target": target / 100 if target is not None else None,
                        "Reserved margin": (
                            position.get("margin_reserved_paise", 0) / 100
                        ),
                        "Mark updated": position.get("mark_updated_at"),
                    })
                display_table(derivative_rows)
                unmarked = sum(1 for item in derivative_positions if item.get("mark_price_paise") is None)
                if unmarked:
                    st.warning(
                        f"{unmarked} F&O position(s) have no current mark. "
                        "Combined risk remains incomplete until the Paper monitor refreshes them."
                    )
            else:
                st.info("No open F&O Paper positions.")
        except Exception as exc:
            st.error(f"F&O Paper positions could not be loaded: {exc}")

        st.subheader("Strategy performance")
        strategy_rows = []
        for strategy_name, metrics in portfolio.get("strategy_summary", {}).items():
            strategy_rows.append({
                "Strategy": strategy_name,
                "Realised P&L": money(metrics["realized_pnl"]),
                "Executed fills": metrics["trade_count"],
                "Open positions": metrics["open_positions"],
                "Deployed cost basis": money(metrics["deployed_cost"]),
            })
        display_table(strategy_rows)
        st.caption(
            "UNATTRIBUTED records are legacy trades created before strategy "
            "tracking was introduced; they are not assigned retrospectively."
        )

        st.subheader("Strategy capital allocation planner")
        st.caption(
            "Planning-only envelopes based on the latest eligible research signals "
            "from this dashboard session. Allocation uses available paper cash, "
            "retains a 20% cash reserve and caps each strategy at 70% of the "
            "deployable budget. It does not size, approve or place orders."
        )
        from risk_manager.capital_allocation import allocate_strategy_capital

        latest_intraday = st.session_state.get(
            "wp_latest_intraday_allocation_signals", []
        )
        latest_swing = st.session_state.get(
            "wp_latest_swing_allocation_signals", []
        )
        allocation_signals = list(latest_intraday) + list(latest_swing)
        allocation = allocate_strategy_capital(
            available_cash=account["available_cash"],
            candidates=allocation_signals,
        )
        allocation_rows = []
        for strategy_name in ("INTRADAY", "SWING"):
            allocation_rows.append({
                "Strategy": strategy_name,
                "Eligible candidates": allocation["eligible_candidate_counts"][strategy_name],
                "Average quality": allocation["strategy_quality"].get(strategy_name, "—"),
                "Recommended cash envelope": money(
                    allocation["allocations"][strategy_name]
                ),
            })
        display_table(allocation_rows)
        reserve_col, deploy_col, unused_col = st.columns(3)
        reserve_col.metric("Protected cash reserve", money(allocation["cash_reserve"]))
        deploy_col.metric("Allocated envelopes", money(allocation["allocated_total"]))
        unused_col.metric("Additional unallocated cash", money(allocation["unallocated_cash"]))
        if not allocation_signals:
            st.info(
                "No scanner results are available in this dashboard session yet. "
                "Run the intraday and/or daily swing scanner first. Until then, "
                "both strategy envelopes remain zero."
            )
        elif allocation["allocated_total"] == 0:
            st.info(
                "No eligible LONG research candidates were found. All available "
                "cash remains unallocated apart from the displayed reserve."
            )
        st.warning(
            "Research allocation only. These cash envelopes are not position sizes "
            "or risk budgets. Every future paper trade must independently pass the "
            "central risk engine. No orders are created here."
        )

        st.subheader("Open paper positions")
        display_table(portfolio["positions"])
        st.caption("Paper data source: data/paper_trading.db")
        return

    page_header(
        "Live Portfolio",
        "Read-only Zerodha account snapshots. Live execution is disabled.",
    )
    snapshots, health, error = read_local_account_state()
    if error:
        st.error(error)
        return
    portfolio = get_live_portfolio(snapshots)
    if not portfolio["available"]:
        st.warning(portfolio["reason"])
        st.caption("No paper data is substituted for missing live broker data.")
        return

    margins_status = portfolio["datasets"]["margins"]
    positions_status = portfolio["datasets"]["positions"]
    a, b, c = st.columns(3)
    a.metric("Broker available balance", money(portfolio["available_balance"]))
    a.caption(
        f'Margins snapshot: {margins_status["status"]} · '
        f'{margins_status["last_good_at"] or "Never synced"}'
    )
    pnl = portfolio["position_pnl"]
    b.metric("Live realised P&L", money(pnl["realized"]))
    c.metric("Live unrealised P&L", money(pnl["unrealized"]))
    st.caption(
        f'Positions snapshot: {positions_status["status"]} · '
        f'{positions_status["last_good_at"] or "Never synced"}'
    )
    if positions_status["status"] == "ERROR" or margins_status["status"] == "ERROR":
        st.warning(
            "One or more broker datasets failed their latest sync. Displayed "
            "values, if present, are last-known snapshots and may be stale."
        )

    st.subheader("Live net positions")
    if portfolio["positions"] is not None:
        display_table(portfolio["positions"])
    else:
        st.info("No successful live positions snapshot is available.")

    st.subheader("Live holdings")
    if portfolio["holdings"] is not None:
        display_table(portfolio["holdings"])
    else:
        st.info("No successful live holdings snapshot is available.")

    st.caption(
        "Live data source: read-only Zerodha snapshots. Holdings P&L is kept "
        "separate from position P&L to avoid double counting."
    )




def render_trade_approval_inbox():
    from trading_modes.trade_approval import (
        decide_trade_proposal,
        list_trade_proposals,
    )

    def execute_approved_proposal(proposal_id):
        """Execute only the exact proposal approved by the user, after fresh checks."""
        from brokers.zerodha.client import get_authenticated_client
        from paper_trading.safe_execution import (
            execute_approved_proposal_paper_order,
        )

        with st.spinner("Revalidating fresh quotes and Paper risk controls..."):
            return execute_approved_proposal_paper_order(
                proposal_id,
                get_authenticated_client(),
                db_path=PAPER_DB_PATH,
            )

    page_header(
        "Trade Approval Inbox",
        "Review each research proposal. Approve authorizes a risk-checked Paper order; Reject discards the proposal.",
    )
    st.metric("Active operating mode", settings.operating_mode)
    if settings.operating_mode != "SEMI_AUTOMATED":
        st.warning(
            "Proposal approval and Paper execution are available only in SEMI_AUTOMATED mode. "
            "Changing the PAPER/LIVE portfolio view does not change this setting."
        )

    state_filter = st.selectbox(
        "Proposal status",
        ["PENDING", "APPROVED", "REJECTED", "EXPIRED", "ALL"],
        index=0,
        key="wp_trade_approval_state_filter",
    )
    proposals = list_trade_proposals(
        state=None if state_filter == "ALL" else state_filter,
        limit=200,
    )
    if not proposals:
        st.info(
            "No proposals are waiting for review. WealthPilot will place qualifying "
            "research proposals here when automatic market scanning is running."
        )
        return

    for item in proposals:
        proposal_id = item["proposal_id"]
        proposal = item["proposal"]
        label = (
            f'{proposal.get("symbol", "Unknown")} · '
            f'{proposal.get("horizon", "Unknown")} · '
            f'{item["state"]} · {proposal_id[:10]}'
        )
        with st.expander(label):
            st.write({
                "Proposal ID": proposal_id,
                "Market": proposal.get("market"),
                "Instrument": proposal.get("instrument_type"),
                "Direction": proposal.get("direction"),
                "Strategy": proposal.get("strategy_id"),
                "Score": proposal.get("score"),
                "Entry": proposal.get("entry"),
                "Stop-loss": proposal.get("stop_loss"),
                "Target": proposal.get("target"),
                "Quantity": proposal.get("quantity"),
                "Estimated max loss (proposal)": proposal.get("max_loss_inr"),
                "Data source": proposal.get("data_source"),
                "Data as of": proposal.get("data_as_of"),
                "Approval state": item["state"],
                "Execution status": item.get("execution_status", "NOT_EXECUTED"),
                "Paper order ID": item.get("execution_order_id"),
                "Approved by": item.get("decided_by"),
                "Decision reason": item.get("decision_reason"),
            })
            st.caption("Research rationale")
            for reason in proposal.get("rationale", []):
                st.write(f"• {reason}")
            if proposal.get("risk_flags"):
                st.warning("Risk flags: " + "; ".join(proposal["risk_flags"]))

            if item["state"] == "PENDING":
                approve_col, reject_col = st.columns(2)
                with approve_col:
                    if st.button(
                        "Approve & execute Paper trade",
                        type="primary",
                        key=f"wp_approve_{proposal_id}",
                        disabled=settings.operating_mode != "SEMI_AUTOMATED",
                    ):
                        try:
                            decision = decide_trade_proposal(
                                proposal_id,
                                "APPROVE",
                                decided_by="dashboard_user",
                                reason="Explicitly approved for risk-checked Paper execution in Trade Approval Inbox.",
                            )
                            if decision.get("execution_performed"):
                                raise RuntimeError("Unexpected execution occurred during approval recording.")
                            result = execute_approved_proposal(proposal_id)
                            st.success(
                                f"Approved and Paper BUY filled: {result['quantity']} "
                                f"{result['symbol']} at ₹{result['execution_price']:.2f}. "
                                f"Paper order #{result['order_id']}."
                            )
                            st.rerun()
                        except Exception as exc:
                            st.error(
                                f"Approval was recorded or execution was blocked: {exc}. "
                                "Check the proposal status before retrying. No live order was placed."
                            )
                with reject_col:
                    if st.button(
                        "Reject proposal",
                        key=f"wp_reject_{proposal_id}",
                        disabled=settings.operating_mode != "SEMI_AUTOMATED",
                    ):
                        try:
                            decide_trade_proposal(
                                proposal_id,
                                "REJECT",
                                decided_by="dashboard_user",
                                reason="Rejected in Trade Approval Inbox.",
                            )
                            st.info("Proposal rejected. No order was placed.")
                            st.rerun()
                        except Exception as exc:
                            st.error(f"Rejection failed: {exc}")

            elif (
                item["state"] == "APPROVED"
                and item.get("execution_status", "NOT_EXECUTED") != "EXECUTED"
            ):
                st.warning(
                    "This proposal is approved but has no recorded Paper fill. "
                    "A previous attempt may have been interrupted or blocked by fresh risk checks."
                )
                if st.button(
                    "Retry approved Paper execution",
                    key=f"wp_retry_execute_proposal_{proposal_id}",
                    disabled=settings.operating_mode != "SEMI_AUTOMATED",
                ):
                    try:
                        result = execute_approved_proposal(proposal_id)
                        st.success(
                            f"Paper BUY filled: {result['quantity']} {result['symbol']} "
                            f"at ₹{result['execution_price']:.2f}. "
                            f"Paper order #{result['order_id']}."
                        )
                        st.rerun()
                    except Exception as exc:
                        st.error(f"Paper execution was not completed: {exc}. No live order was placed.")
            elif item["state"] == "APPROVED":
                st.success(
                    f"Already executed in Paper ledger. Order #{item.get('execution_order_id')}."
                )
            else:
                st.caption("This proposal is terminal and cannot be changed.")

def render_fno_approval_inbox():
    from trading_modes.derivative_trade_approval import (
        decide_derivative_trade_proposal,
        list_derivative_trade_proposals,
        execute_approved_derivative_paper_proposal,
    )
    from trading_modes.runtime_settings import get_operating_mode

    mode = get_operating_mode(default=settings.operating_mode)
    page_header(
        "F&O Approval Inbox",
        "Options-only Paper proposals · one explicit approval · automatic risk-checked Paper execution",
    )
    st.metric("Operating mode", mode)
    if mode != "SEMI_AUTOMATED":
        st.warning("Set Operating mode to SEMI_AUTOMATED in the sidebar before approving proposals.")

    status = st.selectbox(
        "Proposal status", ["PENDING", "APPROVED", "REJECTED", "EXPIRED", "ALL"],
        key="wp_fno_approval_filter",
    )
    items = list_derivative_trade_proposals(
        state=None if status == "ALL" else status, limit=200,
    )
    if not items:
        st.info("No F&O proposals. WealthPilot will add qualified option candidates here when automatic scanning is running.")
        return

    def execute_paper_proposal(proposal_id, proposal):
        from datetime import datetime
        from zoneinfo import ZoneInfo
        from brokers.zerodha.client import get_authenticated_client
        from data.providers.zerodha_provider import ZerodhaMarketDataProvider

        provider = ZerodhaMarketDataProvider(kite=get_authenticated_client())
        key = f'NFO:{proposal["symbol"]}'
        raw = provider.get_quote(
            [key], exchange="NFO", segment_id="segment.nfo_options",
        ).get(key) or {}
        depth = raw.get("depth") or {}
        buys = depth.get("buy") or []
        sells = depth.get("sell") or []
        stamp = raw.get("timestamp")
        if not buys or not sells or stamp is None:
            raise ValueError("Fresh quote must include bid, ask and exchange timestamp.")
        return execute_approved_derivative_paper_proposal(
            proposal_id,
            quote={
                "bid": buys[0].get("price"),
                "ask": sells[0].get("price"),
                "timestamp": stamp,
            },
            now=datetime.now(ZoneInfo("Asia/Kolkata")),
        )

    for item in items:
        proposal_id = item["proposal_id"]
        proposal = item["proposal"]
        with st.expander(
            f'{proposal["symbol"]} · {proposal["underlying"]} · '
            f'{proposal["expiry"]} · {item["state"]}'
        ):
            st.write({
                "Right": proposal["option_right"],
                "Strike": proposal["strike"],
                "Lots": proposal["lots"],
                "Lot size": proposal["lot_size"],
                "Stop": proposal["stop_price"],
                "Research timestamp": proposal["data_as_of"],
                "Execution": item["execution_status"],
                "Paper order": item["execution_order_id"],
            })
            for reason in proposal["rationale"]:
                st.write("• " + reason)

            if item["state"] == "PENDING":
                approve_col, reject_col = st.columns(2)
                if approve_col.button(
                    "Approve & execute Paper trade",
                    type="primary",
                    key=f"wp_fno_approve_execute_{proposal_id}",
                    disabled=mode != "SEMI_AUTOMATED",
                ):
                    try:
                        decision = decide_derivative_trade_proposal(
                            proposal_id, "APPROVE", decided_by="dashboard_user",
                            reason="Explicit approval for risk-checked Paper execution in F&O Approval Inbox.",
                        )
                        if decision.get("execution_performed"):
                            raise RuntimeError("Unexpected execution occurred while recording approval.")
                        result = execute_paper_proposal(proposal_id, proposal)
                        st.success(
                            f'Approved and Paper-filled: {result["quantity"]} units '
                            f'at ₹{result["execution_price"]:.2f}; order #{result["order_id"]}. '
                            "No broker order placed."
                        )
                        st.rerun()
                    except Exception as exc:
                        st.error(
                            f"Approval may be recorded but Paper execution was blocked: {exc}. "
                            "Check proposal status before retrying. No live broker order was placed."
                        )
                if reject_col.button(
                    "Reject proposal",
                    key=f"wp_fno_reject_{proposal_id}",
                    disabled=mode != "SEMI_AUTOMATED",
                ):
                    try:
                        decide_derivative_trade_proposal(
                            proposal_id, "REJECT", decided_by="dashboard_user",
                            reason="Rejected in F&O Approval Inbox.",
                        )
                        st.info("Proposal rejected. No order was placed.")
                        st.rerun()
                    except Exception as exc:
                        st.error(f"Rejection failed: {exc}")

            elif item["state"] == "APPROVED" and item["execution_status"] != "EXECUTED":
                st.warning(
                    "Approval is recorded, but execution did not complete. "
                    "A retry rechecks fresh quotes and every Paper risk gate."
                )
                if st.button(
                    "Retry approved Paper execution",
                    key=f"wp_fno_execute_{proposal_id}",
                    disabled=mode != "SEMI_AUTOMATED",
                ):
                    try:
                        result = execute_paper_proposal(proposal_id, proposal)
                        st.success(
                            f'Paper fill: {result["quantity"]} units at '
                            f'₹{result["execution_price"]:.2f}; order #{result["order_id"]}.'
                        )
                        st.rerun()
                    except Exception as exc:
                        st.error(f"Paper execution blocked or failed: {exc}. No live order was placed.")
            elif item["execution_status"] == "EXECUTED":
                st.success(f'Executed in Paper ledger · order #{item["execution_order_id"]}')


def render_orders():
    if selected_mode == "PAPER":
        page_header(
            "Paper Orders & Trades",
            "Simulated order and execution history from the paper ledger only.",
        )
        portfolio = get_paper_portfolio()
        if not portfolio["available"]:
            st.info(portfolio["reason"])
            st.caption("No live broker orders are shown in Paper mode.")
            return
        st.subheader("Paper orders")
        display_table(portfolio["orders"])
        st.subheader("Paper trades")
        display_table(portfolio["trades"])
        return

    page_header(
        "Live Orders & Trades",
        "Read-only Zerodha broker order and trade history.",
    )
    snapshots, _health, error = read_local_account_state()
    if error:
        st.error(error)
        return

    # Retained broker history survives replacement of the latest snapshots
    # and remains viewable even when live execution is disabled.
    archived_orders = get_archived_live_orders()
    archived_trades = get_archived_live_trades()
    portfolio = get_live_portfolio(
        snapshots,
        archived_orders=archived_orders,
        archived_trades=archived_trades,
    )

    if not portfolio["available"]:
        st.warning(portfolio["reason"])
        if not portfolio["history_available"]:
            st.caption("No paper orders or trades are substituted in Live mode.")
            return
        st.info(
            "Current live account snapshots are unavailable. The following "
            "records are retained historical Zerodha orders and trades."
        )

    for dataset, title in [
        ("orders", "Live broker orders"),
        ("trades", "Live broker trades"),
    ]:
        state = portfolio["datasets"][dataset]
        records = portfolio[dataset]
        st.subheader(title)
        if isinstance(records, list) and records:
            display_table(records)
        elif isinstance(records, list):
            st.info(f"No {title.lower()} are recorded.")
        else:
            st.info(f"No successful {title.lower()} snapshot is available.")
        st.caption(
            f'Snapshot status: {state["status"]} · '
            f'Last successful sync: {state["last_good_at"] or "Never"}'
        )
    st.warning(
        "Read-only: live order placement, modification and cancellation remain disabled."
    )


def market_research_horizon(question):
    """Route stock-selection questions to the correct deterministic scanner."""
    from ai_layer.intent import classify_market_research_intent
    return classify_market_research_intent(question)


def is_market_candidate_question(question):
    """Backward-compatible boolean detector for market-candidate requests."""
    return market_research_horizon(question) is not None


def render_ai_assistant():
    page_header(
        "AI Assistant",
        "Gemini Flash-Lite primary with local Qwen3 fallback.",
    )
    st.caption(
        "Chat naturally about everyday questions, Python, trading concepts and "
        "WealthPilot. The assistant is research-only and cannot place or approve orders."
    )
    ai_available = capability_active("ai.assistant")
    if not ai_available:
        st.info("AI Assistant is disabled or unavailable. Enable it in Settings after its readiness requirements are met.")
    # Local Ollama is the default provider and stays on this computer.
    # Do not require a second opt-in checkbox just to unlock the chat composer;
    # no provider request is made until the user submits a message.
    enabled = ai_available
    import os
    gemini_key_available = bool(os.getenv("GEMINI_API_KEY", "").strip())
    use_gemini = False
    if gemini_key_available:
        use_gemini = st.checkbox(
            "I understand that questions sent to Google's free Gemini tier may be used by Google to improve its products. Do not send credentials or sensitive account data.",
            value=False,
            key="wp_gemini_data_consent",
        )
        st.caption(
            "With consent: Gemini Flash-Lite is tried first, then Qwen3:4B is used "
            "if Gemini is unavailable. Without consent: questions stay on this computer."
        )
    else:
        st.warning(
            "GEMINI_API_KEY is not configured. The assistant will use local Ollama only."
        )
    st.caption(
        "Provider: " + ("Gemini Flash-Lite → Ollama fallback" if use_gemini
                        else "Local Ollama only")
        + " · Trading execution: disabled"
    )

    scanner_results = st.session_state.get("wp_scanner_results") or []
    include_scanner_context = False
    if scanner_results:
        include_scanner_context = st.checkbox(
            "Include latest Stock Scanner results in AI context",
            value=False,
            key="wp_ai_include_scanner_context",
            disabled=not capability_active("strategy.swing"),
            help="Sends a bounded summary of the latest daily historical scanner output to the selected AI provider.",
        ) and capability_active("strategy.swing")
        st.caption(
            f"{len(scanner_results)} stored scanner rows available. "
            "Only successful rows and selected technical fields are shared; "
            "failed rows and unrelated account data are excluded."
        )
    else:
        st.caption("Run Stock Scanner first if you want the AI Assistant to analyze scanner results.")

    intraday_results = st.session_state.get("wp_automated_intraday_results") or []
    include_intraday_context = False
    if intraday_results:
        include_intraday_context = st.checkbox(
            "Include latest automated intraday scan in AI context",
            value=False,
            key="wp_ai_include_intraday_context",
            disabled=not capability_active("strategy.intraday"),
            help="Shares a bounded summary of the existing 5m/15m/daily historical scanner output.",
        ) and capability_active("strategy.intraday")
        st.caption(
            f"{len(intraday_results)} stored intraday scan rows available. "
            "Stale data and timeframe conflicts remain explicitly visible."
        )

    history = st.session_state.setdefault("wp_ai_chat_history", [])
    for message in history:
        with st.chat_message(message["role"]):
            st.markdown(message["content"])

    question = st.chat_input(
        "Message WealthPilot... Ask anything.",
        disabled=not ai_available,
    )
    if question:
        history.append({"role": "user", "content": question})
        with st.chat_message("user"):
            st.markdown(question)
        try:
            budget = ProjectBudget(
                monthly_budget_inr=settings.project_monthly_budget_inr,
                category_budgets_inr={
                    "AI": settings.ai_monthly_budget_inr,
                    "MARKET_DATA": 1000,
                    "HOSTING": 500,
                    "MISC": 500,
                },
                db_path=PROJECT_BUDGET_DB_PATH,
            )
            service = AIResearchService(
                budget,
                provider=(
                    HybridProvider(
                        gemini=GeminiProvider(model=settings.gemini_model)
                    )
                    if use_gemini else OllamaProvider()
                ),
                enabled=True,
                max_output_tokens=900,
            )
            with st.chat_message("assistant"):
                response_area = st.empty()
                streamed_parts = []

                def show_token(token):
                    streamed_parts.append(token)
                    response_area.markdown("".join(streamed_parts) + " ▌")

                with st.spinner("AI assistant is thinking...", show_time=True):
                    recent_history = history[-9:]
                    conversation_context = "\n".join(
                        f'{item["role"].upper()}: {item["content"]}'
                        for item in recent_history
                    )
                    market_context = {
                        "user_question": question,
                        "conversation_history": conversation_context,
                    }
                    requested_horizon = market_research_horizon(question)
                    # Daily winner/loser questions need quote snapshots, not
                    # a generic LLM answer or the historical strategy scanner.
                    from ai_layer.market_leaderboard import (
                        is_daily_leaderboard_question,
                        fetch_nse_daily_leaderboard,
                        format_daily_leaderboard_answer,
                    )
                    leaderboard_data = None
                    if is_daily_leaderboard_question(question):
                        leaderboard_progress = st.empty()
                        try:
                            leaderboard_progress.caption(
                                "Connecting to Zerodha and preparing the NSE cash-equity quote batches..."
                            )
                            quote_progress = st.progress(0.0, text="Waiting for first quote batch...")

                            def update_leaderboard_progress(state):
                                total = max(int(state.get("total", 0)), 1)
                                completed = int(state.get("completed", 0))
                                batch = int(state.get("batch", 0))
                                batch_total = int(state.get("batch_total", 0))
                                quote_progress.progress(
                                    min(completed / total, 1.0),
                                    text=(
                                        f"Zerodha quote batch {batch}/{batch_total} · "
                                        f"{completed:,}/{total:,} symbols · "
                                        f"{state.get('quotes_received', 0):,} quotes received"
                                    ),
                                )
                                if state.get("batch_error"):
                                    leaderboard_progress.warning(
                                        f"Quote batch {batch} failed: {state['batch_error']}"
                                    )

                            leaderboard = fetch_nse_daily_leaderboard(
                                progress_callback=update_leaderboard_progress,
                            )
                            leaderboard_data = leaderboard
                            quote_progress.empty()
                            market_context["nse_daily_leaderboard"] = leaderboard
                            market_context["market_data_instructions"] = (
                                "The user asked for today's market winner/loser. Use only "
                                "nse_daily_leaderboard. Rank by supplied daily change_pct, "
                                "not by AI opinion. State market_date, as_of, source, "
                                "quoted_count/universe_count and coverage_complete. "
                                "For gainers/winners use only the supplied leaders list; for "
                                "losers/laggards use only the supplied laggards list. Never substitute "
                                "one list for the other. These lists contain regular listed equities "
                                "after exclusion of identified iNAV, ETF/fund, rights-entitlement and "
                                "NSE debt-series symbols. Do not introduce symbols from outside the data. "
                                "Do not name an item in anomalies_requiring_review as a normal winner or loser; "
                                "explain that it has an extreme move above anomaly_threshold_pct and needs "
                                "manual verification against corporate actions/security type. "
                                "If anomalies are present, mention them separately, not as verified leaders. "
                                "If coverage is partial, explicitly call the list provisional "
                                "and never claim a definitive market-wide winner. If no quotes "
                                "are available, state that the data could not be retrieved. "
                                "Do not infer missing prices, volumes, timestamps or symbols. "
                                "This is descriptive market data, not a recommendation or trade signal."
                            )
                            leaderboard_progress.caption(
                                f"NSE quote coverage: {leaderboard.get('quoted_count', 0):,}/"
                                f"{leaderboard.get('universe_count', 0):,} symbols · "
                                f"{leaderboard.get('status', 'UNKNOWN')}"
                            )
                        except Exception as market_data_error:
                            leaderboard_data = {
                                "status": "UNAVAILABLE",
                                "error": (
                                    f"{type(market_data_error).__name__}: "
                                    f"{str(market_data_error)[:240]}"
                                ),
                                "source": "Zerodha Kite quote snapshots",
                                "research_only": True,
                                "execution_authority": False,
                            }
                            market_context["nse_daily_leaderboard"] = leaderboard_data
                            market_context["market_data_instructions"] = (
                                "The user asked for today's market winner/loser, but "
                                "the live quote lookup failed. Report the supplied error "
                                "clearly. Do not guess a winner or substitute stale historical data."
                            )
                        finally:
                            leaderboard_progress.empty()
                    if requested_horizon == "FNO":
                        from scanner.fno_scanner import (
                            analyze_fno_opportunities, scan_zerodha_fno_universe,
                        )
                        fno_horizon = (
                            "INTRADAY"
                            if any(term in question.lower() for term in ("intraday", "day trade", "day trading"))
                            else "SWING"
                        )
                        scan_progress = st.progress(0.0, text="Preparing NSE F&O universe scan...")
                        progress_text = st.empty()

                        def update_fno_progress(state):
                            total = max(int(state.get("total", 0)), 1)
                            completed = int(state.get("completed", 0))
                            stage = state.get("stage", "UNDERLYINGS")
                            if stage == "OPTION_QUOTES":
                                scan_progress.progress(
                                    min(completed / total, 1.0),
                                    text=f"F&O option quotes: {completed:,}/{total:,} contracts",
                                )
                                progress_text.caption(
                                    f"Quote batch {state.get('batch', 0)}/{state.get('batch_total', 0)}"
                                    + (f" · {state['error']}" if state.get("error") else "")
                                )
                            elif stage in ("AI_CANDIDATE_REVIEW", "AI_CANDIDATE_SYNTHESIS"):
                                scan_progress.progress(
                                    min(completed / total, 1.0),
                                    text=(
                                        "F&O AI review batches: "
                                        f"{completed}/{total} · "
                                        f"{state.get('candidate_scope', 0):,}/"
                                        f"{state.get('candidate_total', 0):,} contracts"
                                    ) if stage == "AI_CANDIDATE_REVIEW" else "Synthesizing global F&O shortlist...",
                                )
                                progress_text.caption("Research-only AI review; budget-gated and non-executable.")
                            elif stage == "OPTION_HISTORY":
                                scan_progress.progress(
                                    min(completed / total, 1.0),
                                    text=f"F&O option premium history: {completed:,}/{total:,}",
                                )
                                progress_text.caption(f"Contract: {state.get('contract', '')}")
                            else:
                                scan_progress.progress(
                                    min(completed / total, 1.0),
                                    text=f"F&O {fno_horizon.lower()} underlyings: {completed:,}/{total:,} · {state.get('underlying', '')}",
                                )
                                progress_text.caption("Evaluating underlying trend and momentum.")

                        fno_scan = scan_zerodha_fno_universe(
                            horizon=fno_horizon,
                            progress_callback=update_fno_progress,
                        )
                        fno_ai_result = analyze_fno_opportunities(
                            fno_scan,
                            ai_service=service,
                            estimated_cost_inr=2.0 if use_gemini else 0.0,
                            progress_callback=update_fno_progress,
                        )
                        scan_progress.progress(1.0, text="F&O research scan completed.")
                        progress_text.empty()
                        st.session_state["wp_ai_automatic_fno_scan"] = fno_scan
                        fno_candidates = []
                        for item in (fno_scan.get("results") or []):
                            if item.get("status") not in ("RESEARCH_CANDIDATE", "DIRECTIONAL_SETUP"):
                                continue
                            fno_candidates.append({
                                "underlying": item.get("underlying"),
                                "direction": item.get("direction"),
                                "recommendation": item.get("recommendation"),
                                "contract_symbol": item.get("contract_symbol"),
                                "expiry": item.get("expiry"),
                                "strike": item.get("strike"),
                                "entry_premium": item.get("entry_premium"),
                                "stop_loss": item.get("premium_stop_loss"),
                                "target": item.get("premium_target"),
                                "spot_reference": item.get("spot"),
                                "score": item.get("confidence_score", item.get("score")),
                                "reason": item.get("reason"),
                                "status": item.get("status"),
                                "quote_timestamp": item.get("quote_timestamp"),
                                "premium_candle_timestamp": item.get("premium_candle_timestamp"),
                            })
                        market_context["automatic_fno_scan"] = {
                            "horizon": fno_horizon,
                            "underlyings_scanned": fno_scan.get("universe_count", 0),
                            "directional_setups": fno_scan.get("setup_count", 0),
                            "qualified_option_candidates": fno_scan.get("candidate_count", 0),
                            "ai_analysis_performed": fno_ai_result.get("ai_analysis_performed", False),
                            "ai_analysis_complete": fno_ai_result.get("ai_analysis_complete", False),
                            "ai_global_ranking_complete": fno_ai_result.get("ai_global_ranking_complete", False),
                            "ai_global_shortlist_complete": fno_ai_result.get("ai_global_shortlist_complete", False),
                            "ai_candidate_scope": fno_ai_result.get("ai_candidate_scope", 0),
                            "ai_candidate_total": fno_ai_result.get("ai_candidate_total", 0),
                            "ai_batches_completed": fno_ai_result.get("ai_batches_completed", 0),
                            "ai_batches_total": fno_ai_result.get("ai_batches_total", 0),
                            "ai_summary": fno_ai_result.get("ai_summary"),
                            "ai_batch_summaries": [
                                {
                                    "batch_number": item.get("batch_number"),
                                    "candidate_count": item.get("candidate_count"),
                                    "symbols": (item.get("symbols") or [])[:8],
                                    "summary": str(item.get("summary") or "")[:450],
                                }
                                for item in fno_ai_result.get("ai_batch_summaries", [])
                            ],
                            "ai_error": fno_ai_result.get("ai_error"),
                            "candidates": fno_candidates[:25],
                            "data_errors": (fno_scan.get("errors") or [])[:15],
                            "research_only": True,
                            "execution_authority": False,
                        }
                        market_context["candidate_selection_instructions"] = (
                            "The user requested NSE F&O research. Analyze automatic_fno_scan. "
                            "The ai_batch_summaries, when present, cover all qualified option contracts "
                            "in bounded batches. State ai_candidate_scope versus ai_candidate_total and "
                            "whether ai_analysis_complete and ai_global_shortlist_complete are true. "
                            "A DIRECTIONAL_SETUP without a qualified contract is not an option recommendation. "
                            "Distinguish underlying directional setups from qualified option contracts. "
                            "Rank qualified contracts using supplied score, liquidity, spread, expiry, "
                            "quote timestamp and premium candle timestamp. Never call a directional "
                            "underlying setup a qualified option recommendation if no contract passed. "
                            "Use only supplied entry premium, stop and target values; do not invent Greeks, "
                            "OI changes, catalysts, prices or expiry details. State clearly when no "
                            "qualified option candidate exists. Futures are research metadata only and "
                            "are not currently quote-validated or executable. Research only; never approve "
                            "or execute an order."
                        )
                        if fno_ai_result.get("ai_analysis_performed"):
                            st.caption(
                                f"F&O AI review: {fno_ai_result.get('ai_candidate_scope', 0)}/"
                                f"{fno_ai_result.get('ai_candidate_total', 0)} qualified contracts · "
                                f"{fno_ai_result.get('ai_batches_completed', 0)}/"
                                f"{fno_ai_result.get('ai_batches_total', 0)} batches · "
                                f"global shortlist complete: "
                                f"{bool(fno_ai_result.get('ai_global_shortlist_complete'))}"
                            )
                        st.caption(
                            f"F&O {fno_horizon.lower()} scan: {fno_scan.get('universe_count', 0)} underlyings · "
                            f"{fno_scan.get('setup_count', 0)} directional setups · "
                            f"{fno_scan.get('candidate_count', 0)} qualified option candidates · "
                            f"{len(fno_scan.get('errors') or [])} underlying errors"
                        )
                    elif requested_horizon:
                        from instruments.models import Market, AssetClass, InstrumentType
                        from scanner.full_market_scan import run_full_nse_horizon_scan

                        instruments = InstrumentStore().list_instruments(
                            market=Market.INDIA, exchange="NSE", segment="CASH",
                            asset_class=AssetClass.EQUITY,
                            instrument_type=InstrumentType.SPOT, active_only=True,
                        )
                        if not instruments:
                            raise ValueError(
                                "No active NSE cash-equity instruments are loaded. Refresh the Zerodha instrument catalogue first."
                            )

                        scan_progress = st.progress(0.0, text="Preparing full NSE universe scan...")
                        progress_text = st.empty()

                        def update_scan_progress(state):
                            total = max(int(state.get("total", 0)), 1)
                            completed = int(state.get("completed", 0))
                            stage = state.get("stage", "HISTORICAL_ANALYSIS")
                            if stage == "QUOTE_SCREEN":
                                batch = state.get("batch", 0)
                                batch_total = state.get("batch_total", 0)
                                scan_progress.progress(
                                    min(completed / total, 1.0),
                                    text=f"Quote screening: batch {batch}/{batch_total} · {completed:,}/{total:,} symbols",
                                )
                                progress_text.caption(
                                    f"Quote snapshots received: {state.get('quotes_received', 0):,}"
                                    + (f" · Batch issue: {state['batch_error']}" if state.get("batch_error") else "")
                                )
                            elif stage in ("AI_CANDIDATE_REVIEW", "AI_CANDIDATE_SYNTHESIS"):
                                scan_progress.progress(
                                    min(completed / total, 1.0),
                                    text=(
                                        "AI candidate review batches: "
                                        f"{completed}/{total} · "
                                        f"{state.get('candidate_scope', 0):,}/"
                                        f"{state.get('candidate_total', 0):,} candidates"
                                    ) if stage == "AI_CANDIDATE_REVIEW" else "Synthesizing global AI shortlist...",
                                )
                                progress_text.caption(
                                    "Research-only AI review. Budget reservations apply; "
                                    "partial coverage is reported if a batch cannot complete."
                                )
                            elif stage == "HISTORICAL_ANALYSIS_HEARTBEAT":
                                inflight = state.get("inflight") or []
                                longest = state.get("longest_request_seconds", 0)
                                scan_progress.progress(
                                    min(completed / total, 1.0),
                                    text=(
                                        f"{requested_horizon.title()} history: {completed:,}/{total:,} complete · "
                                        f"{len(inflight)} requests active"
                                    ),
                                )
                                active_text = ", ".join(
                                    f"{item['symbol']} ({item['elapsed_seconds']:.0f}s)"
                                    for item in sorted(
                                        inflight,
                                        key=lambda item: item.get("elapsed_seconds", 0),
                                        reverse=True,
                                    )[:4]
                                )
                                progress_text.caption(
                                    f"Longest active request: {longest:.0f}s"
                                    + (f" · In flight: {active_text}" if active_text else "")
                                )
                            elif stage == "HISTORICAL_ANALYSIS_START":
                                scan_progress.progress(
                                    0.0,
                                    text=(
                                        f"Starting parallel {requested_horizon.lower()} history fetch "
                                        f"with {state.get('workers', 4)} workers · {total:,} symbols"
                                    ),
                                )
                                progress_text.caption(
                                    "Worker pool initialized. Requests are paced globally; "
                                    "progress updates are rendered on the dashboard thread."
                                )
                            else:
                                scan_progress.progress(
                                    min(completed / total, 1.0),
                                    text=(
                                        f"{requested_horizon.title()} historical analysis: "
                                        f"{completed:,}/{total:,} · {state.get('symbol', '')}"
                                    ),
                                )
                                progress_text.caption(
                                    f"Historical candles fetched: {state.get('symbols_fetched', 0):,}"
                                    f" · Failed: {state.get('failed', 0):,}"
                                    f" · Workers: {state.get('workers', 4)}"
                                )

                        st.caption(
                            f"Running a full-universe {requested_horizon.lower()} scan "
                            f"across {len(instruments)} active NSE cash equities. "
                            "All registered strategies for this horizon will be evaluated."
                        )
                        automatic_scan = run_full_nse_horizon_scan(
                            instruments,
                            horizon=requested_horizon,
                            progress_callback=update_scan_progress,
                            chart_review_limit=3,
                            ai_service=service,
                            estimated_ai_cost_inr=2.0 if use_gemini else 0.0,
                        )
                        scan_progress.progress(1.0, text="NSE research scan completed.")
                        progress_text.empty()
                        automatic_scan_at = pd.Timestamp.now(
                            tz="Asia/Kolkata"
                        ).isoformat()
                        st.session_state["wp_ai_automatic_market_scan"] = automatic_scan
                        st.session_state["wp_ai_automatic_market_scan_at"] = automatic_scan_at

                        structured_candidates = []
                        for candidate in (automatic_scan.get("candidates") or [])[:20]:
                            signal = candidate.get("signal")
                            if signal is None:
                                continue
                            def signal_field(name, default=None):
                                return (
                                    signal.get(name, default)
                                    if isinstance(signal, dict)
                                    else getattr(signal, name, default)
                                )
                            structured_candidates.append({
                                "symbol": signal_field("symbol"),
                                "horizon": signal_field("strategy"),
                                "strategy_id": candidate.get("strategy_id"),
                                "strategy_name": candidate.get("strategy_name"),
                                "score": signal_field("score"),
                                "entry_reference": signal_field("entry_price"),
                                "stop_loss_reference": signal_field("stop_loss"),
                                "target_reference": signal_field("target_1"),
                                "as_of": signal_field("as_of"),
                                "data_source": signal_field("data_source"),
                                "rationale": list(signal_field("rationale", ()) or ()),
                                "risk_sizing_status": candidate.get("risk_sizing_status"),
                                "approval_eligible": False,
                            })

                        market_context["automatic_market_scan"] = {
                            "horizon": requested_horizon,
                            "scan_timestamp_ist": automatic_scan_at,
                            "data_source": automatic_scan.get("data_source"),
                            "symbols_requested": automatic_scan.get("universe_count", len(instruments)),
                            "symbols_fetched": automatic_scan.get("symbols_fetched", 0),
                            "strategies_evaluated": automatic_scan.get("strategies_evaluated", 0),
                            "strategies_available": automatic_scan.get("strategies_available", []),
                            "market_regime": automatic_scan.get("market_regime"),
                            "chart_reviews": [
                                {key: value for key, value in review.items() if key != "chart_png"}
                                for review in automatic_scan.get("chart_reviews", [])
                            ],
                            "candidate_count": automatic_scan.get("candidate_count", 0),
                            "ai_analysis_performed": automatic_scan.get("ai_analysis_performed", False),
                            "ai_analysis_complete": automatic_scan.get("ai_analysis_complete", False),
                            "ai_global_ranking_complete": automatic_scan.get("ai_global_ranking_complete", False),
                            "ai_global_shortlist_complete": automatic_scan.get("ai_global_shortlist_complete", False),
                            "ai_candidate_scope": automatic_scan.get("ai_candidate_scope", 0),
                            "ai_candidate_total": automatic_scan.get("ai_candidate_total", 0),
                            "ai_batches_completed": automatic_scan.get("ai_batches_completed", 0),
                            "ai_batches_total": automatic_scan.get("ai_batches_total", 0),
                            "ai_summary": automatic_scan.get("ai_summary"),
                            "ai_batch_summaries": [
                                {
                                    "batch_number": item.get("batch_number"),
                                    "candidate_count": item.get("candidate_count"),
                                    "symbols": (item.get("symbols") or [])[:8],
                                    "summary": str(item.get("summary") or "")[:450],
                                }
                                for item in automatic_scan.get("ai_batch_summaries", [])
                            ],
                            "ai_error": automatic_scan.get("ai_error"),
                            "candidates": structured_candidates,
                            "data_errors": (automatic_scan.get("fetch_errors") or [])[:10],
                            "research_only": True,
                            "execution_authority": False,
                        }
                        market_context["candidate_selection_instructions"] = (
                            "The user asked for stock candidates. Analyze the deterministic "
                            "candidates in automatic_market_scan. The ai_batch_summaries, when present, "
                            "represent AI reviews of the full candidate set in bounded batches. State "
                            "ai_candidate_scope versus ai_candidate_total, whether ai_analysis_complete "
                            "is true, and whether ai_global_ranking_complete or ai_global_shortlist_complete "
                            "is true. For multi-batch scans, the global synthesis ranks the strongest "
                            "deterministic shortlist; it does not pairwise-rank every candidate against "
                            "every other candidate. Distinguish batch reviews from the global shortlist; "
                            "do not claim complete AI coverage "
                            "when a batch failed. Rank the strongest setups using the supplied strategy "
                            "score, rationale, entry/stop/target references and candle timestamps. Start "
                            "with a clear ranked shortlist and name the best-supported candidate only if "
                            "evidence justifies one. Explain why other candidates rank lower. Include entry "
                            "reference, stop-loss, target, strategy and candle timestamp only when supplied. "
                            "These are historical candle references, not live prices or guaranteed fills. "
                            "Never invent prices, indicators, catalysts or news. If no candidate qualifies, "
                            "explicitly say NO QUALIFIED SETUP and explain why. State full active NSE "
                            "cash-equity catalogue coverage, universe size, fetched count, strategy "
                            "coverage and data errors. Compare strategy consensus and disagreements, and "
                            "use local chart/OHLCV structure, trend, volume and candle-quality evidence. "
                            "This is research only: never approve, size or execute a trade."
                        )
                        if automatic_scan.get("ai_analysis_performed"):
                            st.caption(
                                f"AI candidate review: {automatic_scan.get('ai_candidate_scope', 0)}/"
                                f"{automatic_scan.get('ai_candidate_total', 0)} candidates · "
                                f"{automatic_scan.get('ai_batches_completed', 0)}/"
                                f"{automatic_scan.get('ai_batches_total', 0)} batches · "
                                f"global shortlist complete: "
                                f"{bool(automatic_scan.get('ai_global_shortlist_complete'))} · "
                                f"{'estimated Gemini reservation ₹2 per AI call' if use_gemini else 'local Ollama · no API spend'}"
                            )
                        st.caption(
                            f"{requested_horizon.title()} scan: "
                            f"{automatic_scan.get('symbols_fetched', 0)}/"
                            f"{automatic_scan.get('universe_count', len(instruments))} symbols fetched · "
                            f"{automatic_scan.get('strategies_evaluated', 0)} strategy evaluations · "
                            f"{automatic_scan.get('candidate_count', 0)} candidates · "
                            f"{automatic_scan.get('chart_review_count', 0)} local chart reviews · {automatic_scan_at}"
                        )
                        for chart_review in automatic_scan.get("chart_reviews", []):
                            if chart_review.get("chart_png"):
                                with st.expander(
                                    f"Chart review · {chart_review['symbol']} · {chart_review['timeframe']}",
                                    expanded=False,
                                ):
                                    st.image(chart_review["chart_png"], use_container_width=True)
                                    st.json(chart_review.get("analysis", {}))
                                    st.caption(
                                        "Locally generated chart and deterministic OHLCV analysis. "
                                        "No external image/vision API was called."
                                    )
                    # Attach fresh, already-collected news to the exact scanned symbols.
                    # Feed headlines remain unverified evidence; they can add caution or
                    # context but never create a signal or execution authority.
                    news_symbols = set()
                    cash_scan_context = market_context.get("automatic_market_scan") or {}
                    for item in cash_scan_context.get("candidates", []):
                        if item.get("symbol"):
                            news_symbols.add(str(item["symbol"]).upper())
                    fno_scan_context = market_context.get("automatic_fno_scan") or {}
                    for item in fno_scan_context.get("candidates", []):
                        if item.get("underlying"):
                            news_symbols.add(str(item["underlying"]).upper())
                    if news_symbols:
                        try:
                            from news_intelligence.service import get_recent_events
                            news_events = get_recent_events(sorted(news_symbols), max_age_hours=72, limit=25)
                        except Exception as news_error:
                            news_events = []
                            market_context["news_intelligence_error"] = (
                                f"{type(news_error).__name__}: {str(news_error)[:160]}"
                            )
                        market_context["news_intelligence"] = {
                            "status": "AVAILABLE" if news_events else "NO_MATCHING_FRESH_EVENTS",
                            "symbols_checked": sorted(news_symbols),
                            "lookback_hours": 72,
                            "events": news_events,
                            "interpretation_rules": [
                                "Treat every event with verification_status UNVERIFIED_FEED as an unverified lead, not a confirmed fact.",
                                "Use only the supplied headline, summary, source domain, deterministic event_category and timestamps; never invent catalysts or claim a source verified the event.",
                                "Treat event_category as a deterministic routing label, not a verified fact or a measure of expected price impact.",
                                "Mixed or negative events must be surfaced and may weaken or disqualify a technical candidate; do not let positive headlines override technical or risk evidence.",
                                "Market reaction and priced-in status are NOT_ASSESSED unless explicit evidence is supplied.",
                                "News is contextual research only and cannot create a trade, approval, price, stop, target or execution instruction.",
                            ],
                            "research_only": True,
                            "execution_authority": False,
                        }
                        if news_events:
                            market_context["candidate_selection_instructions"] = (
                                market_context.get("candidate_selection_instructions", "")
                                + " Incorporate the attached news_intelligence as a cautious evidence overlay. "
                                "Explicitly flag relevant unverified or mixed/negative events and explain how they affect conviction; "
                                "do not treat feed headlines as confirmed catalysts or infer that the event is not priced in."
                            )
                    if include_scanner_context:
                        market_context["scanner_research"] = (
                            build_scanner_research_context(
                                scanner_results,
                                scanned_at=st.session_state.get("wp_scanner_scanned_at"),
                                max_candidates=20,
                            )
                        )
                    if include_intraday_context:
                        market_context["intraday_scanner_research"] = (
                            build_intraday_research_context(
                                intraday_results,
                                scanned_at=st.session_state.get("wp_automated_intraday_scanned_at"),
                                max_candidates=20,
                            )
                        )
                    if leaderboard_data is not None:
                        # Deterministic market-data response: do not let an LLM
                        # rewrite, truncate, or invent ranked quote rows.
                        answer = format_daily_leaderboard_answer(
                            leaderboard_data, question, limit=10,
                        )
                        response_area.markdown(answer)
                    else:
                        result = service.analyze(
                            "ANSWER_GENERAL_QUESTION", [], estimated_cost_inr=2.0 if use_gemini else 0.0,
                            market_context=market_context,
                            on_token=show_token,
                        )

                        brief = result.brief
                        answer = brief.summary
                        if brief.risks:
                            answer += "\n\n**Risks / cautions**\n" + "\n".join(
                                f"- {item}" for item in brief.risks
                            )
                        if brief.uncertainties:
                            answer += "\n\n**Uncertainties**\n" + "\n".join(
                                f"- {item}" for item in brief.uncertainties
                            )
                        response_area.markdown(answer)
            history.append({"role": "assistant", "content": answer})
        except Exception as exc:
            error_message = (
                "The AI assistant could not complete the response. Check the Gemini key, internet connection, or local Ollama service. Technical detail: "
                + str(exc)
            )
            history.append({"role": "assistant", "content": error_message})
            with st.chat_message("assistant"):
                st.error(error_message)
    st.caption(
        "Privacy: with Gemini consent, questions and recent chat context are sent to Google; otherwise they are sent only to local Ollama. "
        "Scanner research is included only when you enable the checkbox above. "
        "Broker orders, portfolio records and account credentials are never included."
    )


def render_strategy_catalog():
    render_strategy_lab()

def render_planned(title, subtitle, bullets):
    page_header(title, subtitle)
    st.info("This module is planned and is not yet connected to an execution engine.")
    for bullet in bullets:
        st.markdown(f"- {bullet}")



def render_risk_management():
    """Paper-only risk dashboard and persistent emergency entry halt."""
    page_header(
        "Risk Management",
        "Deterministic safeguards for the isolated Paper portfolio. "
        "This page never changes or reads Live trading positions.",
    )

    if selected_mode != "PAPER":
        st.error(
            "Risk controls on this page are Paper-only. Switch Portfolio view "
            "to PAPER to inspect or change Paper safety controls. No Paper "
            "data or controls are loaded while LIVE is selected."
        )
        return

    portfolio = get_paper_portfolio()
    if not portfolio["available"]:
        st.warning(portfolio["reason"])
        st.caption("Initialize the Paper ledger before using risk monitoring.")
        return

    account = portfolio["account"]
    positions = portfolio["positions"]
    daily = portfolio["daily_pnl"]
    safety = get_paper_kill_switch(PAPER_DB_PATH)
    aggregate = get_aggregate_open_risk(PAPER_DB_PATH)
    from paper_trading.derivative_ledger import (
        get_derivative_positions, initialize_derivative_ledger,
    )
    initialize_derivative_ledger(None, db_path=PAPER_DB_PATH)
    derivative_positions = get_derivative_positions(PAPER_DB_PATH)
    derivative_risk_total = 0.0
    derivative_unknown_risk = []
    derivative_risk_rows = []
    from datetime import datetime, timezone
    for position in derivative_positions:
        mark_paise = position.get("mark_price_paise")
        stop_paise = position.get("stop_price_paise")
        quantity = int(position.get("quantity") or 0)
        mark_is_fresh = False
        try:
            mark_at = datetime.fromisoformat(
                str(position.get("mark_updated_at")).replace("Z", "+00:00")
            )
            if mark_at.tzinfo is None:
                mark_at = mark_at.replace(tzinfo=timezone.utc)
            mark_age = (datetime.now(timezone.utc) - mark_at.astimezone(timezone.utc)).total_seconds()
            mark_is_fresh = -5 <= mark_age <= 10
        except (TypeError, ValueError):
            mark_is_fresh = False
        if mark_paise is None or stop_paise is None or quantity <= 0 or not mark_is_fresh:
            estimated_risk = None
            derivative_unknown_risk.append(position.get("symbol", "UNKNOWN"))
        else:
            estimated_risk = max(0, int(mark_paise) - int(stop_paise)) * quantity / 100
            derivative_risk_total += estimated_risk
        derivative_risk_rows.append({
            "Contract": position.get("symbol"),
            "Underlying": position.get("underlying"),
            "Type": position.get("instrument_kind"),
            "Lots": position.get("lots"),
            "Quantity": quantity,
            "Mark": mark_paise / 100 if mark_paise is not None else None,
            "Stop": stop_paise / 100 if stop_paise is not None else None,
            "Estimated stop risk": estimated_risk,
            "Mark updated": position.get("mark_updated_at"),
            "Risk status": "KNOWN" if estimated_risk is not None else "UNKNOWN",
        })

    deployed_cost = sum(
        float(position["average_price"]) * float(position["quantity"])
        for position in positions
    )
    available_cash = float(account["available_cash"])
    current_trading_day = pd.Timestamp.now(
        tz="Asia/Kolkata"
    ).date().isoformat()
    daily_is_current = bool(
        daily and daily["trading_day"] == current_trading_day
    )
    daily_pnl = None
    if daily_is_current:
        daily_pnl = (
            float(daily["realized_pnl"])
            + float(daily["daily_mark_to_market_pnl"])
        )

    st.subheader("Paper capital and exposure")
    a, b, c, d = st.columns(4)
    a.metric("Available paper cash", money(available_cash))
    b.metric("Deployed cost basis", money(deployed_cost))
    c.metric("Open positions", len(positions))
    d.metric(
        "Estimated open stop risk",
        money(aggregate["estimated_total_open_risk"]),
    )
    st.caption(
        f'Initial paper capital: {money(account["initial_capital"])} · '
        "Deployed capital is calculated at average purchase cost, not current market value."
    )
    combined_risk_incomplete = bool(
        derivative_unknown_risk or aggregate["positions_with_unknown_stop"]
    )
    combined_risk_col, fno_risk_col = st.columns(2)
    combined_risk_col.metric(
        "Estimated combined cash + F&O stop risk",
        "INCOMPLETE" if combined_risk_incomplete else money(
            aggregate["estimated_total_open_risk"] + derivative_risk_total
        ),
    )
    fno_risk_col.metric("F&O estimated open stop risk", money(derivative_risk_total))
    if combined_risk_incomplete:
        unknown_cash = [
            f'{item.get("exchange")}:{item.get("symbol")}'
            for item in aggregate["positions_with_unknown_stop"]
        ]
        unknown_fno = [str(symbol) for symbol in derivative_unknown_risk]
        st.warning(
            "Combined risk is incomplete. Positions with missing marks/stops: "
            + ", ".join(unknown_cash + unknown_fno)
            + ". Do not treat the combined risk estimate as complete."
        )

    st.subheader("Position-level risk")
    risk_by_key = {
        (item["symbol"], item["exchange"]): item["estimated_stop_risk"]
        for item in aggregate["positions_with_known_stop"]
    }
    position_rows = []
    for position in positions:
        key = (position["symbol"], position["exchange"])
        stop = position.get("stop_price")
        position_rows.append({
            "Symbol": position["symbol"],
            "Exchange": position["exchange"],
            "Quantity": position["quantity"],
            "Average cost": position["average_price"],
            "Saved stop-loss": stop,
            "Estimated stop risk": risk_by_key.get(key),
            "Risk status": "KNOWN" if stop is not None else "UNKNOWN",
        })
    display_table(position_rows)
    st.subheader("F&O position-level risk")
    if derivative_risk_rows:
        display_table(derivative_risk_rows)
    else:
        st.info("There are no open F&O Paper positions.")

    if aggregate["positions_with_unknown_stop"]:
        unknown = ", ".join(
            f'{item["exchange"]}:{item["symbol"]}'
            for item in aggregate["positions_with_unknown_stop"]
        )
        st.error(
            "Risk is incomplete. These positions have no saved stop-loss: "
            + unknown
        )
        st.caption(
            "New Paper entries are blocked while any existing position has "
            "an unknown stop. Configure a stop through the approved position "
            "management workflow before adding to positions."
        )
    elif positions:
        st.success("Every open Paper position has a saved stop-loss.")
    else:
        st.info("There are no open Paper positions.")

    st.caption(aggregate["warning"])

    st.divider()
    st.subheader("Paper trailing stop management")
    st.caption(
        "ATR-based stop proposals use completed Zerodha candles and a fresh quote. "
        "Preview does not change the ledger; applying re-fetches data and recalculates."
    )
    if positions:
        if st.button("Preview trailing-stop changes", key="wp_preview_trailing_stops"):
            st.session_state.pop("wp_confirm_apply_trailing_stops", None)
            st.session_state.pop("wp_trailing_stop_preview", None)
            try:
                from brokers.zerodha.client import get_authenticated_client

                client = get_authenticated_client()
                paper_positions = get_paper_positions(PAPER_DB_PATH)
                atr_result = build_paper_position_atrs(client, paper_positions)
                preview_result = update_paper_trailing_stops(
                    client,
                    atr_result["atr_by_instrument"],
                    db_path=PAPER_DB_PATH,
                    apply=False,
                )
                preview_result["skipped"].extend(atr_result["skipped"])
                st.session_state["wp_trailing_stop_preview"] = preview_result
                st.session_state["wp_trailing_stop_preview_at"] = pd.Timestamp.now(
                    tz="Asia/Kolkata"
                ).isoformat()
            except Exception as exc:
                st.session_state.pop("wp_trailing_stop_preview", None)
                st.error(f"Could not build a trailing-stop preview: {exc}")

        preview = st.session_state.get("wp_trailing_stop_preview")
        if preview:
            st.caption(
                "Preview generated at "
                + st.session_state.get("wp_trailing_stop_preview_at", "unknown time")
            )
            preview_rows = [
                {
                    "Instrument": item["instrument"],
                    "Previous stop": item["previous_stop"],
                    "Proposed stop": item["proposed_stop"],
                    "Market price": item["market_price"],
                    "Strategy": item["strategy"],
                    "Action": "Tighten stop",
                }
                for item in preview.get("preview", [])
            ]
            preview_rows.extend([
                {
                    "Instrument": item["instrument"],
                    "Previous stop": item.get("stop_price"),
                    "Proposed stop": None,
                    "Market price": None,
                    "Strategy": "",
                    "Action": item["reason"],
                }
                for item in preview.get("unchanged", [])
            ])
            preview_rows.extend([
                {
                    "Instrument": item["instrument"],
                    "Previous stop": None,
                    "Proposed stop": None,
                    "Market price": None,
                    "Strategy": "",
                    "Action": "Skipped: " + item["reason"],
                }
                for item in preview.get("skipped", [])
            ])
            if preview_rows:
                display_table(preview_rows)
            else:
                st.info("No trailing-stop changes are currently proposed.")
            if preview.get("preview"):
                confirm_apply = st.checkbox(
                    "I reviewed the proposed Paper stop changes and want to apply them.",
                    key="wp_confirm_apply_trailing_stops",
                )
                if st.button(
                    "Confirm and apply trailing stops",
                    type="primary",
                    disabled=not confirm_apply,
                    key="wp_apply_trailing_stops",
                ):
                    try:
                        from brokers.zerodha.client import get_authenticated_client

                        client = get_authenticated_client()
                        paper_positions = get_paper_positions(PAPER_DB_PATH)
                        atr_result = build_paper_position_atrs(client, paper_positions)
                        applied_result = update_paper_trailing_stops(
                            client,
                            atr_result["atr_by_instrument"],
                            db_path=PAPER_DB_PATH,
                            apply=True,
                        )
                        applied_result["skipped"].extend(atr_result["skipped"])
                        st.session_state.pop("wp_trailing_stop_preview", None)
                        st.session_state.pop("wp_confirm_apply_trailing_stops", None)
                        st.success(
                            f"Paper stops updated: {len(applied_result['updated'])}. "
                            "No broker orders were placed."
                        )
                        if applied_result["updated"]:
                            display_table(applied_result["updated"])
                        if applied_result["unchanged"] or applied_result["skipped"]:
                            st.info(
                                f"Unchanged: {len(applied_result['unchanged'])} · "
                                f"Skipped: {len(applied_result['skipped'])}"
                            )
                        st.rerun()
                    except Exception as exc:
                        st.error(f"Could not apply Paper trailing stops: {exc}")
    else:
        st.info("Open a Paper position to use trailing-stop management.")

    st.divider()
    st.subheader("Paper stop-management audit log")
    st.caption(
        "Calculation decisions, skipped updates, stop modifications and automatic "
        "Paper exits. This is an append-only record from the Paper ledger."
    )
    try:
        audit_events = get_paper_risk_audit(limit=500, db_path=PAPER_DB_PATH)
        if audit_events:
            audit_rows = []
            for event in audit_events:
                audit_rows.append({
                    "Time (UTC)": event["created_at"],
                    "Event": event["event_type"],
                    "Instrument": f'{event["exchange"]}:{event["symbol"]}',
                    "Strategy": event["strategy"],
                    "Market price": event["market_price"],
                    "Previous stop": event["previous_stop"],
                    "Proposed stop": event["proposed_stop"],
                    "Quantity": event["executed_quantity"],
                    "Realised P&L": event["realized_pnl"],
                    "Reason": event["reason"],
                })
            display_table(audit_rows)
        else:
            st.info("No Paper stop-management audit events have been recorded yet.")
    except Exception as exc:
        st.error(f"Could not load Paper risk audit log: {exc}")

    st.subheader("Daily loss control")
    daily_limit = available_cash * float(settings.max_daily_loss)
    left, right = st.columns(2)
    left.metric(
        "Configured daily loss threshold",
        money(daily_limit),
        help=(
            "Displayed estimate: current available Paper cash multiplied by "
            "the configured max_daily_loss fraction. The risk engine checks "
            "the limit again at each new entry."
        ),
    )
    if daily_pnl is None:
        right.metric("Today's Paper P&L", "Unavailable")
        if daily:
            st.caption(
                f'Latest recorded P&L is for {daily["trading_day"]}; '
                "it is not shown as today's result."
            )
        st.warning(
            "No valid daily P&L baseline is recorded for the current IST "
            "trading date. Daily loss usage and remaining budget cannot be verified."
        )
    else:
        remaining_budget = max(0.0, daily_limit + daily_pnl)
        right.metric(
            "Today's Paper P&L",
            money(daily_pnl),
            delta=f'{daily["baseline_type"] or "UNKNOWN"} baseline',
        )
        st.metric("Estimated remaining daily loss budget", money(remaining_budget))
        st.caption(
            f'Trading day: {daily["trading_day"]} · '
            f'Last updated: {daily["updated_at"]} · '
            f'Baseline: {daily["baseline_at"] or "Unavailable"}'
        )
        if daily_pnl <= -daily_limit:
            st.error("The displayed daily loss threshold has been reached.")
        elif daily_pnl < 0:
            st.warning("The Paper portfolio is currently in a daily loss.")
    st.caption(
        "The displayed daily threshold is an estimate based on current cash; "
        "the central risk engine performs the authoritative check before each entry."
    )

    st.divider()
    st.subheader("Emergency kill switch")
    if safety["entries_halted"]:
        st.error("EMERGENCY HALT ACTIVE — new Paper BUY entries are blocked.")
        st.write(f'Reason: {safety["reason"] or "No reason supplied"}')
        st.caption(f'Last updated: {safety["updated_at"] or "Timestamp unavailable"}')
        st.warning(
            "Resume only after reviewing open positions, stop-loss coverage, "
            "daily P&L and the reason for the halt."
        )
        confirm_resume = st.checkbox(
            "I have reviewed the Paper portfolio and explicitly want to resume new entries.",
            key=f'wp_confirm_resume_paper_entries_{safety["updated_at"] or "initial"}',
        )
        if st.button(
            "Confirm and resume Paper entries",
            type="primary",
            disabled=not confirm_resume,
            key="wp_resume_paper_entries",
        ):
            try:
                set_paper_kill_switch(False, db_path=PAPER_DB_PATH)
                st.success("Paper entry halt has been cleared.")
                st.rerun()
            except Exception as exc:
                st.error(f"Could not resume Paper entries: {exc}")
    else:
        st.success("Emergency halt is OFF. Paper BUY entries may proceed only after all risk checks pass.")
        halt_reason = st.text_input(
            "Reason for emergency halt (optional)",
            max_chars=250,
            key="wp_paper_halt_reason",
        )
        if st.button(
            "Activate emergency halt",
            type="primary",
            key="wp_halt_paper_entries",
        ):
            try:
                set_paper_kill_switch(
                    True,
                    reason=halt_reason,
                    db_path=PAPER_DB_PATH,
                )
                st.success("Emergency halt activated. New Paper BUY entries are blocked.")
                st.rerun()
            except Exception as exc:
                st.error(f"Could not activate emergency halt: {exc}")

    st.caption(
        "The kill switch blocks new Paper BUY entries. It does not liquidate "
        "positions or submit SELL orders. It has no effect on Live trading."
    )


def render_fno_scanner():
    page_header("Futures & Options Scanner",
                "Full NSE stock-F&O universe · Zerodha Kite data · technical research only")
    st.warning("Research only. Options paper entries require explicit approval and fresh quote/risk checks. No broker orders are submitted; futures and live trading remain locked.")
    from config.capabilities import require_capabilities, CapabilityError
    try:
        require_capabilities(("market.india", "exchange.nse", "segment.nse_cash",
                              "segment.nfo_options", "strategy.options"))
    except CapabilityError as exc:
        st.error(f"F&O research is unavailable: {exc}")
        st.info("Check the F&O capability switches in Settings.")
        return
    controls = st.columns([1, 2, 2])
    horizon = controls[0].selectbox("Time horizon", ["INTRADAY", "SWING"], key="wp_fno_horizon")
    controls[1].caption("Intraday: 5-minute candles · Swing: daily candles")
    controls[2].caption("Universe: active stock F&O underlyings")
    if st.button("Run F&O scan and prepare eligible proposals", type="primary", key="wp_run_fno_scan"):
        progress = st.progress(0.0, text="Preparing F&O scan...")
        status = st.empty()
        try:
            from datetime import datetime
            from zoneinfo import ZoneInfo
            from scanner.fno_scanner import scan_zerodha_fno_universe
            from paper_trading.derivative_ledger import (
                DEFAULT_DB_PATH as DERIVATIVE_DB_PATH,
                get_derivative_daily_risk,
            )
            from scanner.fno_proposal_pipeline import create_option_proposals_from_scan

            def update_progress(item):
                total = max(int(item.get("total", 1)), 1)
                completed = int(item.get("completed", 0))
                progress.progress(
                    min(completed / total, 1.0),
                    text=f"Scanning {item.get('underlying', '')} ({completed}/{total})",
                )

            with st.spinner("Fetching Zerodha candles and option quotes..."):
                result = scan_zerodha_fno_universe(
                    horizon=horizon,
                    progress_callback=update_progress,
                )
            st.session_state["wp_fno_scan_result"] = result

            # Proposal creation is deliberately routed through the same
            # persisted daily-risk, quote-age, cash-sizing, position-limit,
            # kill-switch and reservation pipeline used by the service layer.
            now = datetime.now(ZoneInfo("Asia/Kolkata"))
            trading_day = now.date().isoformat()
            daily_risk = get_derivative_daily_risk(
                trading_day, DERIVATIVE_DB_PATH,
            )
            if daily_risk is None:
                st.session_state["wp_fno_proposal_result"] = None
                status.warning(
                    "Research scan completed, but no current persisted F&O daily-risk "
                    "snapshot exists. Proposal creation is blocked until the daily "
                    "opening-equity baseline and fresh position marks are recorded."
                )
            else:
                proposal_result = create_option_proposals_from_scan(
                    result,
                    now=now,
                    daily_risk=daily_risk,
                    derivative_db_path=DERIVATIVE_DB_PATH,
                )
                st.session_state["wp_fno_proposal_result"] = proposal_result
                status.success(
                    f"Scanned {result['universe_count']} underlyings · "
                    f"{result['setup_count']} directional setups · "
                    f"{result['candidate_count']} option candidates · "
                    f"{proposal_result['created_count']} approval proposals created/reused"
                )
            progress.progress(1.0, text="F&O scan completed")
        except Exception as exc:
            progress.empty()
            status.error(f"F&O scan or proposal preparation failed: {exc}")
            st.caption(
                "Confirm Zerodha login, refresh the NFO catalogue, and verify "
                "F&O research and Paper risk readiness."
            )
    result = st.session_state.get("wp_fno_scan_result")
    if not result:
        st.info("Refresh the NFO instrument master from Markets & Opportunities, then run the scan. Results appear here after the first successful scan.")
        return
    st.caption(f"Last scan horizon: {result['horizon']} · Source: {result['data_source']} · Confidence is a rule-based confluence score, not a probability.")
    m1, m2, m3, m4 = st.columns(4)
    m1.metric("Underlyings", result["universe_count"])
    m2.metric("Directional setups", result["setup_count"])
    m3.metric("Option candidates", result["candidate_count"])
    m4.metric("Data errors", len(result["errors"]))
    futures_rows, option_rows = [], []
    for item in result["results"]:
        future = item.get("future_contract")
        futures_rows.append({
            "Underlying": item["underlying"], "Direction": item["direction"],
            "Score": item["score"], "Spot": item["spot"],
            "Underlying stop": item["underlying_stop"], "Underlying target": item["underlying_target"],
            "Future contract": (future.provider_symbol or future.symbol) if future else "Unavailable",
            "Future expiry": future.expiry.isoformat() if future and future.expiry else "—",
            "Future entry": item.get("future_entry"), "Future stop": item.get("future_stop_loss"),
            "Future target": item.get("future_target"), "Future quote": item.get("future_quote_status", "Not checked"),
            "Lot size": future.lot_size if future else None, "Reason": item["reason"], "Status": item["status"],
        })
        if item["status"] == "RESEARCH_CANDIDATE":
            option_rows.append({
                "Underlying": item["underlying"], "Recommendation": item["recommendation"],
                "Contract": item["contract_symbol"], "Expiry": item["expiry"], "Strike": item["strike"],
                "Entry premium": item["entry_premium"], "Stop-loss": item["premium_stop_loss"],
                "Target": item["premium_target"], "R:R": item["risk_reward"],
                "Spread %": item["spread_pct"], "Volume": item["volume"],
                "OI": item["open_interest"], "Score": item["confidence_score"],
            })
    tab_futures, tab_options, tab_all = st.tabs(["Futures setups", "Options recommendations", "All underlying signals"])
    with tab_futures:
        st.caption("Directional futures research uses underlying chart levels, not futures-contract premium levels or execution instructions.")
        display_table(futures_rows)
    with tab_options:
        st.caption("Option candidates require live quotes, non-zero volume/OI, usable bid/ask depth and a maximum 3% quoted spread. Premium levels use option ATR.")
        if option_rows:
            display_table(option_rows)
            st.caption(
                "Qualified option candidates are passed through deterministic Paper risk sizing. "
                "Proposal creation requires a fresh quote, a current persisted daily-risk "
                "snapshot, available reserved cash and a free position slot. Execution "
                "always fetches a separate fresh quote after explicit approval."
            )
            proposal_result = st.session_state.get("wp_fno_proposal_result")
            if proposal_result is not None:
                st.metric("Approval proposals created or reused", proposal_result["created_count"])
                if proposal_result["created"]:
                    display_table([{
                        "Proposal": item["proposal_id"][:12],
                        "State": item["state"],
                        "Reused": item.get("reused", False),
                    } for item in proposal_result["created"]])
                if proposal_result["skipped"]:
                    with st.expander(
                        f"Candidates blocked by risk/data checks ({len(proposal_result['skipped'])})"
                    ):
                        display_table(proposal_result["skipped"])
            elif st.session_state.get("wp_fno_scan_result") is result:
                st.info(
                    "This scan has not created proposals. Run the scan again after "
                    "the F&O daily-risk snapshot is ready."
                )
        else:
            st.info("No option contract passed all current signal, quote, liquidity and history checks.")
    with tab_all:
        display_table([{
            "Underlying": x["underlying"], "Direction": x["direction"], "Score": x["score"],
            "Spot": x["spot"], "RSI": x["rsi14"], "EMA20": x["ema20"], "EMA50": x["ema50"],
            "Candle time": x["candle_timestamp"], "Reason": x["reason"], "Status": x["status"],
        } for x in result["results"]])
    if result["errors"]:
        with st.expander(f"Underlying data errors ({len(result['errors'])})"):
            display_table(result["errors"])

def render_news_intelligence():
    page_header(
        "News Intelligence",
        "NSE/BSE company disclosures plus SEBI/RBI regulatory events, exact issuer mapping and cautious catalyst research. Research only.",
    )
    from news_intelligence.service import (
        collect_once, list_recent_events, load_configured_symbol_aliases,
    )

    if st.button("Collect configured news feeds now", key="wp_news_collect_once"):
        try:
            result = collect_once(symbol_aliases=load_configured_symbol_aliases())
            if result["status"] == "COMPLETED":
                st.success(
                    f"Collection completed · {result['items_fetched']} fetched · "
                    f"{result['articles_with_symbol_matches']} mapped · "
                    f"{result['feeds_failed']} feed failures"
                )
            elif result["status"] == "NOT_CONFIGURED":
                st.warning("No feeds configured. Set WEALTHPILOT_NEWS_FEEDS first.")
            else:
                st.warning(
                    f"Collection status: {result['status']} · "
                    f"{result['feeds_failed']} feed failures"
                )
                for error in result.get("errors", []):
                    st.caption(f"{error['feed']}: {error['error']}")
        except Exception as exc:
            st.error(f"News collection failed: {type(exc).__name__}: {exc}")

    try:
        events = list_recent_events(max_age_hours=24 * 7, limit=200)
    except Exception as exc:
        st.error(f"News database could not be read: {type(exc).__name__}: {exc}")
        return

    mapped = sum(bool(item.get("symbols")) for item in events)
    high = sum(item.get("impact") == "HIGH" for item in events)
    unverified = sum(item.get("verification_status") == "UNVERIFIED_FEED" for item in events)
    a, b, c, d = st.columns(4)
    a.metric("Events · last 7 days", len(events))
    b.metric("Issuer-mapped events", mapped)
    c.metric("Unverified feed items", unverified)
    d.metric("High-impact flags", high)

    st.warning(
        "Feed articles remain UNVERIFIED_FEED until independently reviewed. "
        "Categories and impact are deterministic research labels, not fact-checks or trade instructions."
    )
    if not events:
        st.info("No timestamped events are available in the last seven days. Configure feeds and run a one-shot collection.")
        return

    categories = ["ALL"] + sorted({str(item.get("event_category") or "GENERAL") for item in events})
    sources = ["ALL"] + sorted({str(item.get("source_domain") or "") for item in events})
    symbols = ["ALL"] + sorted({
        str(symbol).upper()
        for item in events for symbol in (item.get("symbols") or [])
    })
    left, middle, right = st.columns(3)
    category_filter = left.selectbox("Event category", categories, key="wp_news_category_filter")
    source_filter = middle.selectbox("Publisher", sources, key="wp_news_source_filter")
    symbol_filter = right.selectbox("NSE stock", symbols, key="wp_news_symbol_filter")
    filtered = [
        item for item in events
        if (category_filter == "ALL" or item.get("event_category") == category_filter)
        and (source_filter == "ALL" or item.get("source_domain") == source_filter)
        and (symbol_filter == "ALL" or symbol_filter in (item.get("symbols") or []))
    ]
    rows = [{
        "Published (UTC)": item.get("published_at", ""),
        "Publisher": item.get("source_domain", ""),
        "Category": item.get("event_category", "GENERAL"),
        "Headline": item.get("title", ""),
        "NSE symbols": ", ".join(item.get("symbols") or []) or "Unmapped",
        "Sentiment": item.get("sentiment", "NEUTRAL"),
        "Impact": item.get("impact", "LOW"),
        "Verification": item.get("verification_status", "UNVERIFIED_FEED"),
        "Article": item.get("url", ""),
    } for item in filtered]
    st.caption(f"Showing {len(filtered)} of {len(events)} recent events.")
    display_table(rows, height=520)

    if mapped == 0:
        st.info(
            "No event is currently linked to an NSE company. Refresh the NSE cash "
            "instrument master in Markets & Opportunities so the Zerodha issuer-name "
            "field can populate exact company aliases."
        )
    st.caption(
        "Only exact company-name aliases from the refreshed Zerodha NSE cash master "
        "and explicitly configured aliases are used. No fuzzy company-to-ticker inference is performed."
    )


def render_settings():
    page_header(
        "Settings",
        "Application configuration and integration status.",
    )

    st.subheader("WealthPilot monthly operating budget")
    st.caption(
        "One shared cap covers AI, market data, hosting and miscellaneous "
        "project expenses. Category limits are sub-limits, not extra budgets."
    )
    try:
        budget = ProjectBudget(
            monthly_budget_inr=settings.project_monthly_budget_inr,
            category_budgets_inr={
                "AI": settings.ai_monthly_budget_inr,
                "MARKET_DATA": 1000,
                "HOSTING": 500,
                "MISC": 500,
            },
            db_path=PROJECT_BUDGET_DB_PATH,
        )
        budget_state = budget.snapshot()
        budget_cols = st.columns(4)
        budget_cols[0].metric(
            "Monthly project cap", money(budget_state["monthly_budget_inr"])
        )
        budget_cols[1].metric("Recorded expenses", money(budget_state["spent_inr"]))
        budget_cols[2].metric("Reserved", money(budget_state["reserved_inr"]))
        budget_cols[3].metric("Remaining", money(budget_state["remaining_inr"]))
        st.markdown("**Category budgets**")
        category_items = list(budget_state["categories"].items())
        category_columns = st.columns(2)
        for index, (category, values) in enumerate(category_items):
            with category_columns[index % 2]:
                with st.container(border=True):
                    category_label = (
                        "AI" if category == "AI"
                        else category.replace("_", " ").title()
                    )
                    st.markdown(f"**{category_label}**")
                    st.caption(f"Monthly limit: {money(values['monthly_budget_inr'])}")
                    st.write(
                        f"Spent: {money(values['spent_inr'])}  ·  "
                        f"Reserved: {money(values['reserved_inr'])}"
                    )
                    st.metric("Remaining", money(values["remaining_inr"]))

        with st.expander("Record a project expense"):
            with st.form("wp_record_project_expense", clear_on_submit=True):
                expense_category = st.selectbox(
                    "Expense category",
                    ["AI", "MARKET_DATA", "HOSTING", "MISC"],
                )
                expense_amount = st.number_input(
                    "Amount (₹)", min_value=0.01, step=10.0, format="%.2f"
                )
                expense_description = st.text_input(
                    "Description", max_chars=120,
                    placeholder="e.g. monthly hosting charge",
                )
                expense_submitted = st.form_submit_button("Record expense")
            if expense_submitted:
                if not expense_description.strip():
                    st.warning(
                        "Please enter a short description before recording this expense."
                    )
                else:
                    try:
                        budget.record_expense(
                            expense_category, expense_amount, expense_description
                        )
                        st.success("Expense recorded in the shared project budget.")
                        st.rerun()
                    except (ValueError, ProjectBudgetExceededError) as exc:
                        st.error(str(exc))
    except Exception as exc:
        st.error(f"Project budget could not be loaded: {exc}")

    st.subheader("Market, strategy and feature controls")
    st.caption(
        "Enable or disable capabilities independently. A control is available "
        "only after its implementation and safety requirements reach the required readiness."
    )
    capabilities = list_capabilities()
    capability_groups = {}
    for capability in capabilities:
        capability_groups.setdefault(capability["group"], []).append(capability)

    with st.form("wp_capability_preferences"):
        pending_capabilities = {}
        for group_name, group_items in capability_groups.items():
            with st.expander(group_name, expanded=group_name in ("Markets", "Strategies", "Trading")):
                for capability in group_items:
                    left, right = st.columns([2, 3])
                    pending_capabilities[capability["id"]] = left.checkbox(
                        capability["name"],
                        value=capability["enabled"],
                        key=f'wp_capability_{capability["id"]}',
                        disabled=not capability["ready"],
                        help=(
                            capability["blocked_reason"]
                            or f'Readiness: {capability["readiness"]}'
                        ),
                    )
                    if capability["effective_enabled"]:
                        right.caption(
                            f'Ready: {capability["readiness"]} · Active'
                        )
                    elif capability["enabled"] and capability["effective_blocked_reason"]:
                        right.warning(
                            "Preference enabled but currently blocked · "
                            + capability["effective_blocked_reason"]
                        )
                    elif not capability["ready"]:
                        right.warning(
                            f'Unavailable · {capability["blocked_reason"]}'
                        )
                    else:
                        right.caption(
                            f'Ready: {capability["readiness"]} · Disabled by user'
                        )
                    if capability["dependencies"]:
                        dependency_names = ", ".join(
                            item["name"] for item in capability["dependencies"]
                        )
                        right.caption(f"Depends on: {dependency_names}")
        save_capabilities = st.form_submit_button(
            "Save capability settings", type="primary"
        )

    if save_capabilities:
        changed = []
        rejected = []
        for capability_id, enabled in pending_capabilities.items():
            current = next(
                item for item in capabilities if item["id"] == capability_id
            )
            if enabled == current["enabled"]:
                continue
            try:
                set_capability_enabled(capability_id, enabled)
                changed.append(current["name"])
            except (ValueError, RuntimeError, KeyError) as exc:
                rejected.append(f"{current['name']}: {exc}")
        if changed:
            st.success("Updated: " + ", ".join(changed))
        if rejected:
            st.error("Some settings were not changed: " + "; ".join(rejected))
        if not changed and not rejected:
            st.info("No capability settings changed.")
        st.rerun()

    st.info("Options paper trading is available through the dedicated approval workflow. Futures and live trading remain unavailable pending separate margin, risk, execution and validation requirements.")

    st.subheader("Trading safety")
    a, b, c, d = st.columns(4)
    a.metric("Portfolio mode", settings.trading_mode)
    b.metric("Operating mode", get_operating_mode(default=settings.operating_mode))
    c.metric(
        "Live trading",
        "Enabled" if settings.live_trading_enabled else "Disabled",
    )
    d.metric(
        "Order approval",
        "Required" if settings.require_order_approval else "Not required",
    )
    st.caption("Live trading is disabled in the current application configuration.")
    st.subheader("Runtime configuration audit")
    st.caption("Recent changes to entry operating mode. Capability preferences are audited separately.")
    try:
        mode_audit = get_runtime_settings_audit(limit=25)
        if mode_audit:
            display_table(pd.DataFrame(mode_audit))
        else:
            st.caption("No operating-mode changes recorded yet.")
    except Exception as exc:
        st.warning(f"Runtime configuration audit is unavailable: {exc}")


    st.subheader("Data providers")
    st.write("Market data: Zerodha Kite Connect (historical candles + quote snapshots); no Yahoo fallback")
    st.write("Broker account data: Zerodha Kite Connect snapshots")
    st.write(f"SQLite database: {DEFAULT_DB_PATH}")
    snapshots, health, error = read_local_account_state()
    if error:
        st.warning(error)
    else:
        st.write("Sync worker:", (health or {}).get("status", "NO DATA"))
        st.write("Snapshot datasets:", ", ".join(sorted(snapshots)) or "None")


def render_market_workspace():
    st.title("Market")
    market_tab, strategy_tab, options_tab = st.tabs(
        ["Market & Charts", "Strategies", "Options"]
    )
    with market_tab:
        render_markets()
    with strategy_tab:
        render_scanner()
    with options_tab:
        render_fno_scanner()


def render_ai_workspace():
    st.title("AI Analyst")
    render_ai_assistant()


def render_news_workspace():
    st.title("News & Events")
    render_news_intelligence()


def render_trading_workspace():
    st.title("Trading")
    portfolio_tab, orders_tab, approvals_tab, options_tab, manual_tab, risk_tab = st.tabs(
        ["Portfolio", "Orders & Trades", "Cash Approvals", "F&O Approvals", "Manual Trade", "Risk"]
    )
    with portfolio_tab:
        render_portfolio()
    with orders_tab:
        render_orders()
    with approvals_tab:
        render_trade_approval_inbox()
    with options_tab:
        render_fno_approval_inbox()
    with manual_tab:
        render_manual_paper_ticket()
    with risk_tab:
        render_risk_management()


routes = {
    "Market": render_market_workspace,
    "AI Analyst": render_ai_workspace,
    "News & Events": render_news_workspace,
    "Trading": render_trading_workspace,
    "Settings": render_settings,
}

routes[selected_page]()
