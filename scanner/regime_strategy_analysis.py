"""Look-ahead-safe strategy performance diagnostics by market regime.

Regimes are classified using completed candles available on each trade's
signal date. This is descriptive trade-ledger analysis, not a portfolio
simulation or a strategy-selection rule.
"""
from config.capabilities import require_capability
from __future__ import annotations

import math
import pandas as pd

from scanner.market_regime import classify_market_regime


def _regime_by_date(frame: pd.DataFrame, signal_dates, *, minimum_history: int,
                    volatility_lookback: int) -> dict:
    if not isinstance(frame, pd.DataFrame) or frame.empty:
        raise ValueError("Regime price history must be a non-empty DataFrame.")
    data = frame.sort_index()
    dates = sorted({pd.Timestamp(value) for value in signal_dates})
    result = {}
    for signal_date in dates:
        available = data.loc[data.index <= signal_date]
        if available.empty:
            result[signal_date] = "NO_TRADE"
            continue
        label = classify_market_regime(
            available,
            minimum_history=minimum_history,
            volatility_lookback=volatility_lookback,
        )
        result[signal_date] = label["regime"]
    return result


def _summarise(group: pd.DataFrame) -> dict:
    returns = pd.to_numeric(group["net_return_pct"], errors="coerce").dropna()
    winners = returns[returns > 0]
    losers = returns[returns < 0]
    gross_loss = abs(float(losers.sum()))
    return {
        "trades": int(len(returns)),
        "win_rate_pct": round(float((returns > 0).mean() * 100), 2) if len(returns) else None,
        "expectancy_per_trade_pct": round(float(returns.mean()), 4) if len(returns) else None,
        "profit_factor": round(float(winners.sum()) / gross_loss, 4) if gross_loss > 0 else (
            None if len(winners) == 0 else "INF"
        ),
        "average_holding_sessions": (
            round(float(pd.to_numeric(group["holding_sessions"], errors="coerce").mean()), 2)
            if "holding_sessions" in group and len(group) else None
        ),
        "stop_loss_count": int((group["exit_reason"] == "STOP_LOSS").sum())
            if "exit_reason" in group else 0,
        "target_2_count": int((group["exit_reason"] == "TARGET_2").sum())
            if "exit_reason" in group else 0,
        "time_exit_count": int((group["exit_reason"] == "TIME_EXIT").sum())
            if "exit_reason" in group else 0,
    }


def analyse_strategy_performance_by_regime(
    *,
    market_history: pd.DataFrame,
    strategy_trades: dict[str, pd.DataFrame],
    minimum_history: int = 60,
    volatility_lookback: int = 100,
    minimum_trades_for_interpretation: int = 20,
) -> dict:
    """Attach NIFTY/market regime as-of signal date and summarise each strategy.

    strategy_trades maps strategy names to trade DataFrames. Each DataFrame
    must contain signal_date, net_return_pct and exit_reason. Classification
    require_capability("research.backtesting")
    never sees candles later than the signal date.
    """
    if not isinstance(strategy_trades, dict) or not strategy_trades:
        raise ValueError("strategy_trades must contain at least one strategy.")
    if not isinstance(minimum_trades_for_interpretation, int) or minimum_trades_for_interpretation < 1:
        raise ValueError("minimum_trades_for_interpretation must be positive.")

    required = {"signal_date", "net_return_pct", "exit_reason"}
    all_dates = []
    for name, trades in strategy_trades.items():
        if not isinstance(trades, pd.DataFrame):
            raise TypeError(f"{name} trades must be a DataFrame.")
        missing = required.difference(trades.columns)
        if missing:
            raise ValueError(f"{name} trades missing columns: {sorted(missing)}")
        all_dates.extend(trades["signal_date"].dropna().tolist())

    regime_lookup = _regime_by_date(
        market_history, all_dates, minimum_history=minimum_history,
        volatility_lookback=volatility_lookback,
    )
    details = []
    summaries = []
    for strategy, trades in strategy_trades.items():
        if trades.empty:
            continue
        frame = trades.copy()
        frame["signal_date"] = pd.to_datetime(frame["signal_date"])
        frame["market_regime"] = frame["signal_date"].map(
            lambda value: regime_lookup.get(pd.Timestamp(value), "NO_TRADE")
        )
        frame["strategy"] = strategy
        details.append(frame)
        for regime, group in frame.groupby("market_regime", sort=True):
            summaries.append({
                "strategy": strategy,
                "market_regime": regime,
                **_summarise(group),
                "sample_status": (
                    "MINIMUM_SAMPLE_MET" if len(group) >= minimum_trades_for_interpretation
                    else "INSUFFICIENT_SAMPLE"
                ),
            })

    detail_frame = pd.concat(details, ignore_index=True) if details else pd.DataFrame()
    summary_frame = pd.DataFrame(summaries)
    return {
        "trade_details": detail_frame,
        "summary": summary_frame,
        "minimum_trades_for_interpretation": minimum_trades_for_interpretation,
        "classification_method": (
            "NIFTY/market regime is classified from completed daily candles through each "
            "trade signal date only; no future candles are used."
        ),
        "interpretation": (
            "Per-trade descriptive diagnostics only. Regime groups may have small samples, "
            "overlapping trades, and unequal exposure. Do not infer portfolio returns or "
            "automatically select a strategy from these summaries."
        ),
        "research_only": True,
        "strategy_switching_approved": False,
        "live_trading_approved": False,
    }
