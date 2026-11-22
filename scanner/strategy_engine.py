"""Extensible deterministic research strategy library for NSE cash OHLCV.

The engine evaluates named rules against caller-supplied Zerodha candles. It
never fetches data, sizes positions, approves proposals, or places orders.
"""
from __future__ import annotations

from dataclasses import dataclass
import pandas as pd


@dataclass(frozen=True)
class StrategyDefinition:
    strategy_id: str
    display_name: str
    market_segment: str
    horizon: str
    required_columns: tuple[str, ...]
    description: str


_DEFINITIONS = (
    StrategyDefinition("swing.trend_following", "Trend following", "NSE_CASH", "SWING", (), "Moving-average trend alignment with positive MACD."),
    StrategyDefinition("swing.ma_crossover", "Moving-average crossover", "NSE_CASH", "SWING", (), "EMA20 crosses above or below SMA50."),
    StrategyDefinition("swing.breakout", "20-bar breakout", "NSE_CASH", "SWING", (), "Close breaks the previous 20-bar range with volume confirmation."),
    StrategyDefinition("swing.pullback", "Trend pullback", "NSE_CASH", "SWING", (), "Pullback toward EMA20 within an established trend."),
    StrategyDefinition("swing.rsi_momentum", "RSI momentum", "NSE_CASH", "SWING", (), "RSI momentum confirmed by MACD direction."),
    StrategyDefinition("swing.macd_momentum", "MACD momentum", "NSE_CASH", "SWING", (), "MACD line and histogram momentum alignment."),
    StrategyDefinition("swing.mean_reversion", "Bollinger mean reversion", "NSE_CASH", "SWING", (), "Extreme Bollinger position with RSI confirmation."),
    StrategyDefinition("swing.relative_strength", "Relative strength", "NSE_CASH", "SWING", ("RelativeStrength",), "Validated benchmark-relative strength comparison."),
    StrategyDefinition("intraday.vwap_breakout", "VWAP breakout", "NSE_CASH", "INTRADAY", ("VWAP",), "Price crosses session VWAP with volume confirmation."),
    StrategyDefinition("intraday.opening_range_breakout", "Opening-range breakout", "NSE_CASH", "INTRADAY", ("OpeningRangeHigh", "OpeningRangeLow"), "Price breaks the precomputed session opening range."),
    StrategyDefinition("intraday.volume_breakout", "Volume breakout", "NSE_CASH", "INTRADAY", (), "Price breaks prior 20-bar range with elevated relative volume."),
    StrategyDefinition("intraday.prior_day_levels", "Prior-day high/low", "NSE_CASH", "INTRADAY", ("PriorDayHigh", "PriorDayLow"), "Price breaks prior-day high or low."),
)
STRATEGY_LIBRARY = {item.strategy_id: item for item in _DEFINITIONS}


def list_strategies(horizon: str | None = None) -> list[dict]:
    """List supported rules; listing does not imply execution readiness."""
    normalized = horizon.upper() if isinstance(horizon, str) else None
    return [{
        "strategy_id": item.strategy_id, "name": item.display_name,
        "market_segment": item.market_segment, "horizon": item.horizon,
        "required_columns": list(item.required_columns),
        "description": item.description, "research_only": True,
        "execution_ready": False,
    } for item in _DEFINITIONS if normalized is None or item.horizon == normalized]


def _prepare(frame: pd.DataFrame, required_columns: tuple[str, ...]) -> pd.DataFrame:
    if not isinstance(frame, pd.DataFrame) or frame.empty:
        raise ValueError("Price history must be a non-empty DataFrame.")
    required = {"Open", "High", "Low", "Close", "Volume", *required_columns}
    missing = sorted(required.difference(frame.columns))
    if missing:
        raise ValueError("Missing required candle columns: " + ", ".join(missing))
    if len(frame) < 55:
        raise ValueError("At least 55 candles are required for stable indicators.")
    data = frame.copy()
    for column in required:
        data[column] = pd.to_numeric(data[column], errors="coerce")
    if data[["Open", "High", "Low", "Close", "Volume"]].isna().any().any():
        raise ValueError("OHLCV candles contain missing or non-numeric values.")
    if (data[["Open", "High", "Low", "Close"]] <= 0).any().any():
        raise ValueError("OHLC prices must be positive.")
    if (data["Volume"] < 0).any():
        raise ValueError("Volume cannot be negative.")
    if not data.index.is_monotonic_increasing or data.index.has_duplicates:
        raise ValueError("Candle index must be strictly increasing and unique.")
    close, high, low = data["Close"], data["High"], data["Low"]
    data["EMA20"] = close.ewm(span=20, adjust=False).mean()
    data["SMA20"] = close.rolling(20).mean()
    data["SMA50"] = close.rolling(50).mean()
    delta = close.diff()
    gain = delta.clip(lower=0).ewm(alpha=1 / 14, adjust=False, min_periods=14).mean()
    loss = (-delta.clip(upper=0)).ewm(alpha=1 / 14, adjust=False, min_periods=14).mean()
    rs = gain / loss.replace(0, float("nan"))
    data["RSI14"] = 100 - (100 / (1 + rs))
    data.loc[(loss == 0) & (gain > 0), "RSI14"] = 100
    data.loc[(loss == 0) & (gain == 0), "RSI14"] = 50
    ema12 = close.ewm(span=12, adjust=False).mean()
    ema26 = close.ewm(span=26, adjust=False).mean()
    data["MACD"] = ema12 - ema26
    data["MACDSignal"] = data["MACD"].ewm(span=9, adjust=False).mean()
    data["MACDHist"] = data["MACD"] - data["MACDSignal"]
    previous_close = close.shift(1)
    true_range = pd.concat(
        [high - low, (high - previous_close).abs(), (low - previous_close).abs()],
        axis=1,
    ).max(axis=1)
    data["ATR14"] = true_range.ewm(alpha=1 / 14, adjust=False, min_periods=14).mean()
    data["Prior20High"] = high.shift(1).rolling(20).max()
    data["Prior20Low"] = low.shift(1).rolling(20).min()
    data["VolumeAverage20"] = data["Volume"].shift(1).rolling(20).mean()
    data["RelativeVolume"] = data["Volume"] / data["VolumeAverage20"].replace(0, float("nan"))
    middle = close.rolling(20).mean()
    deviation = close.rolling(20).std(ddof=0)
    data["BollingerUpper"] = middle + 2 * deviation
    data["BollingerLower"] = middle - 2 * deviation
    return data


def evaluate_strategy(strategy_id: str, frame: pd.DataFrame, *, symbol: str, data_source: str) -> dict:
    """Evaluate one rule and return a research-only candidate with reference levels."""
    if strategy_id not in STRATEGY_LIBRARY:
        raise KeyError(f"Unknown strategy_id: {strategy_id}")
    if not isinstance(symbol, str) or not symbol.strip():
        raise ValueError("symbol is required.")
    if not isinstance(data_source, str) or "zerodha" not in data_source.lower():
        raise ValueError("Only explicitly identified Zerodha candle data is supported.")
    definition = STRATEGY_LIBRARY[strategy_id]
    data = _prepare(frame, definition.required_columns)
    row, previous = data.iloc[-1], data.iloc[-2]
    close, atr = float(row["Close"]), float(row["ATR14"])
    if pd.isna(atr) or atr <= 0:
        raise ValueError("ATR is unavailable; no candidate can be evaluated.")
    direction, score, reasons = "NO_TRADE", 0, []
    volume_ok = pd.notna(row["RelativeVolume"]) and float(row["RelativeVolume"]) >= 1.2
    family = strategy_id

    if family == "swing.trend_following":
        if close > row["SMA20"] > row["SMA50"] and row["MACDHist"] > 0:
            direction, score, reasons = "LONG", 82, ["Close > SMA20 > SMA50", "MACD histogram positive"]
        elif close < row["SMA20"] < row["SMA50"] and row["MACDHist"] < 0:
            direction, score, reasons = "SHORT", 82, ["Close < SMA20 < SMA50", "MACD histogram negative"]
    elif family == "swing.ma_crossover":
        if previous["EMA20"] <= previous["SMA50"] and row["EMA20"] > row["SMA50"]:
            direction, score, reasons = "LONG", 85, ["EMA20 crossed above SMA50"]
        elif previous["EMA20"] >= previous["SMA50"] and row["EMA20"] < row["SMA50"]:
            direction, score, reasons = "SHORT", 85, ["EMA20 crossed below SMA50"]
    elif family in {"swing.breakout", "intraday.volume_breakout"}:
        if close > row["Prior20High"] and volume_ok:
            direction, score, reasons = "LONG", 88, ["Close broke prior 20-bar high", "Relative volume >= 1.2"]
        elif close < row["Prior20Low"] and volume_ok:
            direction, score, reasons = "SHORT", 88, ["Close broke prior 20-bar low", "Relative volume >= 1.2"]
    elif family == "swing.pullback":
        if row["SMA20"] > row["SMA50"] and abs(close - row["EMA20"]) <= atr and 40 <= row["RSI14"] <= 60:
            direction, score, reasons = "LONG", 76, ["Uptrend intact", "Price within 1 ATR of EMA20", "RSI in pullback range"]
        elif row["SMA20"] < row["SMA50"] and abs(close - row["EMA20"]) <= atr and 40 <= row["RSI14"] <= 60:
            direction, score, reasons = "SHORT", 76, ["Downtrend intact", "Price within 1 ATR of EMA20", "RSI in pullback range"]
    elif family == "swing.rsi_momentum":
        if 55 <= row["RSI14"] <= 70 and row["MACDHist"] > 0:
            direction, score, reasons = "LONG", 78, ["RSI between 55 and 70", "MACD histogram positive"]
        elif 30 <= row["RSI14"] <= 45 and row["MACDHist"] < 0:
            direction, score, reasons = "SHORT", 78, ["RSI between 30 and 45", "MACD histogram negative"]
    elif family == "swing.macd_momentum":
        if row["MACD"] > row["MACDSignal"] and row["MACDHist"] > previous["MACDHist"]:
            direction, score, reasons = "LONG", 77, ["MACD above signal", "Histogram rising"]
        elif row["MACD"] < row["MACDSignal"] and row["MACDHist"] < previous["MACDHist"]:
            direction, score, reasons = "SHORT", 77, ["MACD below signal", "Histogram falling"]
    elif family == "swing.mean_reversion":
        if close < row["BollingerLower"] and row["RSI14"] < 35:
            direction, score, reasons = "LONG", 74, ["Close below lower Bollinger band", "RSI below 35"]
        elif close > row["BollingerUpper"] and row["RSI14"] > 65:
            direction, score, reasons = "SHORT", 74, ["Close above upper Bollinger band", "RSI above 65"]
    elif family == "swing.relative_strength":
        strength = float(row["RelativeStrength"])
        if strength > 0 and close > row["SMA20"]:
            direction, score, reasons = "LONG", 75, ["Benchmark-relative strength positive", "Price above SMA20"]
        elif strength < 0 and close < row["SMA20"]:
            direction, score, reasons = "SHORT", 75, ["Benchmark-relative strength negative", "Price below SMA20"]
    elif family == "intraday.vwap_breakout":
        if previous["Close"] <= previous["VWAP"] and close > row["VWAP"] and volume_ok:
            direction, score, reasons = "LONG", 86, ["Price crossed above session VWAP", "Relative volume >= 1.2"]
        elif previous["Close"] >= previous["VWAP"] and close < row["VWAP"] and volume_ok:
            direction, score, reasons = "SHORT", 86, ["Price crossed below session VWAP", "Relative volume >= 1.2"]
    elif family == "intraday.opening_range_breakout":
        if close > row["OpeningRangeHigh"] and volume_ok:
            direction, score, reasons = "LONG", 87, ["Close above opening-range high", "Relative volume >= 1.2"]
        elif close < row["OpeningRangeLow"] and volume_ok:
            direction, score, reasons = "SHORT", 87, ["Close below opening-range low", "Relative volume >= 1.2"]
    elif family == "intraday.prior_day_levels":
        if close > row["PriorDayHigh"] and volume_ok:
            direction, score, reasons = "LONG", 84, ["Close above prior-day high", "Relative volume >= 1.2"]
        elif close < row["PriorDayLow"] and volume_ok:
            direction, score, reasons = "SHORT", 84, ["Close below prior-day low", "Relative volume >= 1.2"]

    if direction == "NO_TRADE":
        reasons = ["No qualifying rule conditions on the latest completed candle."]
    risk_distance = 1.5 * atr
    stop = close - risk_distance if direction == "LONG" else close + risk_distance if direction == "SHORT" else None
    target = close + 2 * risk_distance if direction == "LONG" else close - 2 * risk_distance if direction == "SHORT" else None
    timestamp = data.index[-1]
    return {
        "symbol": symbol.strip().upper(), "strategy_id": strategy_id,
        "strategy_name": definition.display_name, "market_segment": definition.market_segment,
        "horizon": definition.horizon, "direction": direction, "score": score,
        "entry_reference": round(close, 4) if direction != "NO_TRADE" else None,
        "stop_loss_reference": round(float(stop), 4) if stop is not None else None,
        "target_reference": round(float(target), 4) if target is not None else None,
        "atr14": round(atr, 6),
        "relative_volume": round(float(row["RelativeVolume"]), 4) if pd.notna(row["RelativeVolume"]) else None,
        "as_of": timestamp.isoformat() if hasattr(timestamp, "isoformat") else str(timestamp),
        "data_source": data_source, "rationale": reasons, "research_only": True,
        "execution_authority": False, "risk_sizing_status": "NOT_CALCULATED",
        "requires_central_risk_review": direction != "NO_TRADE",
    }


def evaluate_enabled_strategies(frame: pd.DataFrame, *, symbol: str, data_source: str,
                                horizon: str, enabled_strategy_ids: list[str] | tuple[str, ...] | None = None,
                                preference_db_path=None, capability_db_path=None) -> list[dict]:
    """Evaluate selected rules for one supplied candle frame."""
    selected_horizon = horizon.strip().upper() if isinstance(horizon, str) else ""
    if selected_horizon not in {"SWING", "INTRADAY"}:
        raise ValueError("horizon must be SWING or INTRADAY.")
    if enabled_strategy_ids is None:
        from scanner.strategy_preferences import enabled_strategy_ids as load_enabled_strategy_ids
        kwargs = {}
        if preference_db_path is not None:
            kwargs["db_path"] = preference_db_path
        if capability_db_path is not None:
            kwargs["capability_db_path"] = capability_db_path
        selected = load_enabled_strategy_ids(selected_horizon, **kwargs)
    else:
        selected = tuple(enabled_strategy_ids)
    results = []
    for strategy_id in selected:
        definition = STRATEGY_LIBRARY.get(strategy_id)
        if definition is None:
            raise KeyError(f"Unknown strategy_id: {strategy_id}")
        if definition.horizon != selected_horizon:
            continue
        try:
            results.append(evaluate_strategy(
                strategy_id, frame, symbol=symbol, data_source=data_source
            ))
        except ValueError as exc:
            # A missing strategy-specific input must not suppress other rules
            # that can be evaluated from the same candle set.
            results.append({
                "symbol": symbol.strip().upper(),
                "strategy_id": strategy_id,
                "strategy_name": definition.display_name,
                "horizon": definition.horizon,
                "direction": "NO_TRADE",
                "score": 0,
                "evaluation_status": "DATA_UNAVAILABLE",
                "error": str(exc),
                "research_only": True,
                "execution_authority": False,
            })
    return sorted(results, key=lambda item: (item["score"], item["strategy_id"]), reverse=True)
