from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import pandas as pd
import pytest

from scanner.intraday import add_intraday_indicators, classify_intraday_setup


IST = ZoneInfo("Asia/Kolkata")


def make_candles(count=80):
    dates = [datetime(2026, 11, 13, 9, 15, tzinfo=IST) + timedelta(minutes=5 * i)
             for i in range(count)]
    close = [100 + i * 0.15 for i in range(count)]
    return pd.DataFrame({
        "Open": [value - 0.05 for value in close],
        "High": [value + 0.2 for value in close],
        "Low": [value - 0.2 for value in close],
        "Close": close,
        "Volume": [1000 + i * 10 for i in range(count)],
    }, index=pd.DatetimeIndex(dates, name="Date"))


def test_intraday_indicators_include_vwap_rsi_macd_atr_and_relative_volume():
    result = add_intraday_indicators(make_candles())
    for column in [
        "VWAP", "RSI_14", "MACD", "MACD_SIGNAL", "MACD_HIST",
        "ATR_14", "RELATIVE_VOLUME", "PRIOR_20_HIGH", "PRIOR_20_LOW",
    ]:
        assert column in result.columns
    assert result["VWAP"].notna().all()
    assert result.iloc[-1]["RSI_14"] > 50
    assert result.iloc[-1]["ATR_14"] > 0


def test_vwap_resets_for_new_trading_session():
    frame = make_candles(10)
    next_session = make_candles(10)
    next_session.index = next_session.index + timedelta(days=1)
    combined = pd.concat([frame, next_session])
    result = add_intraday_indicators(combined)
    first_next_session = result.iloc[10]
    typical = (
        combined.iloc[10]["High"] + combined.iloc[10]["Low"]
        + combined.iloc[10]["Close"]
    ) / 3
    assert first_next_session["VWAP"] == pytest.approx(typical)


def test_intraday_signal_is_explainable_and_has_risk_disclaimer():
    result = classify_intraday_setup(make_candles())
    assert result["signal"] in {
        "BULLISH_SETUP", "BEARISH_SETUP", "NO_CLEAR_SETUP"
    }
    assert "above_vwap" in result["checks"] or "below_vwap" in result["checks"]
    assert "Research signal only" in result["warning"]


def test_rejects_invalid_candle_data():
    frame = make_candles()
    frame.iloc[-1, frame.columns.get_loc("High")] = 1
    with pytest.raises(ValueError, match="High"):
        add_intraday_indicators(frame)


def test_requires_sufficient_history_for_setup():
    with pytest.raises(ValueError, match="Not enough intraday candles"):
        classify_intraday_setup(make_candles(10))



def test_intraday_vwap_session_reset_uses_ist_calendar_date():
    first = make_candles(2)
    # 2026-11-13 09:15 IST is 2026-11-13 03:45 UTC; session must group by IST.
    result = add_intraday_indicators(first)
    assert str(result.index.tz) == "UTC"
    expected = (
        first.iloc[0]["High"] + first.iloc[0]["Low"] + first.iloc[0]["Close"]
    ) / 3
    assert result.iloc[0]["VWAP"] == pytest.approx(expected)



def test_intraday_provider_timestamps_are_utc_but_display_can_use_ist():
    frame = make_candles(5)
    result = add_intraday_indicators(frame)
    assert str(result.index.tz) == "UTC"
    display_index = result.index.tz_convert("Asia/Kolkata")
    assert display_index[0].hour == 9
    assert display_index[0].minute == 15
