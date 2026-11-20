from io import BytesIO

import pandas as pd
import pytest
from PIL import Image

from ai_layer.market_analyst.chart_generator import generate_candlestick_chart


def _frame(count=35):
    index = pd.date_range("2026-01-01", periods=count, freq="D")
    close = [100 + i * 0.5 for i in range(count)]
    return pd.DataFrame({
        "Open": [value - 0.3 for value in close],
        "High": [value + 1.0 for value in close],
        "Low": [value - 1.0 for value in close],
        "Close": close,
        "Volume": [1000 + i * 10 for i in range(count)],
    }, index=index)


def test_generates_valid_png_from_ohlcv():
    png = generate_candlestick_chart(_frame(), symbol="RELIANCE", timeframe="1D")
    image = Image.open(BytesIO(png))
    assert image.format == "PNG"
    assert image.size == (1400, 900)


def test_respects_requested_dimensions_and_candle_limit():
    png = generate_candlestick_chart(
        _frame(100), max_candles=40, width=1000, height=700
    )
    image = Image.open(BytesIO(png))
    assert image.size == (1000, 700)


def test_rejects_invalid_input_and_dimensions():
    with pytest.raises(TypeError):
        generate_candlestick_chart([])
    with pytest.raises(ValueError):
        generate_candlestick_chart(_frame(), width=500)
    with pytest.raises(ValueError):
        generate_candlestick_chart(_frame(), height=500)
    with pytest.raises(ValueError):
        generate_candlestick_chart(pd.DataFrame())
