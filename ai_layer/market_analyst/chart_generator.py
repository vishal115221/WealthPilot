"""Render deterministic candlestick chart PNGs from validated OHLCV data.

Pillow is already a project dependency, so chart rendering needs no browser,
external service, or additional plotting package. The returned PNG can later
be passed to a vision-capable AI provider.
"""
from __future__ import annotations

from io import BytesIO
from math import isfinite

import pandas as pd
from PIL import Image, ImageDraw, ImageFont

from ai_layer.market_analyst.candle_analyzer import _prepare_frame


BACKGROUND = "#101824"
PANEL = "#1b2939"
GRID = "#304155"
TEXT = "#edf3fa"
MUTED = "#aab9ca"
BULL = "#45d6a0"
BEAR = "#ff6b78"
SMA20_COLOR = "#f5c96a"
SMA50_COLOR = "#8eb8ff"
LEVEL_COLOR = "#c49bff"


def _font(size: int):
    try:
        return ImageFont.truetype("DejaVuSans.ttf", size)
    except OSError:
        return ImageFont.load_default()


def _finite_values(series):
    return [float(value) if pd.notna(value) and isfinite(float(value)) else None
            for value in series]


def generate_candlestick_chart(
    frame: pd.DataFrame,
    *,
    symbol: str = "UNKNOWN",
    timeframe: str = "UNSPECIFIED",
    max_candles: int = 80,
    width: int = 1400,
    height: int = 900,
) -> bytes:
    """Return a PNG with candles, SMA overlays, volume and recent range levels."""
    if isinstance(width, bool) or not isinstance(width, int) or not 800 <= width <= 2400:
        raise ValueError("width must be an integer from 800 to 2400.")
    if isinstance(height, bool) or not isinstance(height, int) or not 600 <= height <= 1600:
        raise ValueError("height must be an integer from 600 to 1600.")

    data = _prepare_frame(frame, max_candles)
    if "Volume" not in data.columns:
        data["Volume"] = 0.0

    data["SMA20"] = data["Close"].rolling(20, min_periods=1).mean()
    data["SMA50"] = data["Close"].rolling(50, min_periods=1).mean()
    prior_high = data["High"].shift(1).rolling(20, min_periods=1).max().iloc[-1]
    prior_low = data["Low"].shift(1).rolling(20, min_periods=1).min().iloc[-1]

    left, right = 105, width - 45
    top, price_bottom = 105, int(height * 0.70)
    volume_top, bottom = price_bottom + 55, height - 95
    chart_width = right - left
    price_height = price_bottom - top
    count = len(data)
    slot = chart_width / count
    candle_width = max(3, min(18, slot * 0.58))

    lows = data["Low"].astype(float)
    highs = data["High"].astype(float)
    price_min, price_max = float(lows.min()), float(highs.max())
    padding = max((price_max - price_min) * 0.08, abs(price_max) * 0.002, 0.01)
    price_min -= padding
    price_max += padding

    def y_price(value):
        return int(price_bottom - (float(value) - price_min) / (price_max - price_min) * price_height)

    image = Image.new("RGB", (width, height), BACKGROUND)
    draw = ImageDraw.Draw(image)
    title_font, label_font, small_font = _font(30), _font(17), _font(13)
    draw.text((left, 30), f"{str(symbol).upper()}  |  {str(timeframe).upper()}  |  Candlestick research chart",
              fill=TEXT, font=title_font)
    draw.text((left, 73), "OHLCV source data • chart only • latest candle may still be forming",
              fill=MUTED, font=small_font)

    # Price panel and horizontal grid.
    draw.rounded_rectangle((left, top, right, price_bottom), radius=10, fill=PANEL, outline=GRID)
    for step in range(6):
        value = price_min + (price_max - price_min) * step / 5
        y = y_price(value)
        draw.line((left, y, right, y), fill=GRID, width=1)
        draw.text((12, y - 9), f"{value:,.2f}", fill=MUTED, font=small_font)

    # Prior range levels use only bars before the latest bar.
    for value, label in ((prior_high, "Prior 20-bar high"), (prior_low, "Prior 20-bar low")):
        if pd.notna(value) and price_min <= float(value) <= price_max:
            y = y_price(value)
            draw.line((left, y, right, y), fill=LEVEL_COLOR, width=2)
            draw.text((right - 180, y - 19), label, fill=LEVEL_COLOR, font=small_font)

    # Moving-average overlays.
    for column, color in (("SMA20", SMA20_COLOR), ("SMA50", SMA50_COLOR)):
        points = []
        for index, value in enumerate(_finite_values(data[column])):
            if value is not None:
                points.append((int(left + (index + 0.5) * slot), y_price(value)))
        if len(points) > 1:
            draw.line(points, fill=color, width=3)

    # Candles.
    for index, (_, row) in enumerate(data.iterrows()):
        center = int(left + (index + 0.5) * slot)
        open_y, close_y = y_price(row["Open"]), y_price(row["Close"])
        high_y, low_y = y_price(row["High"]), y_price(row["Low"])
        color = BULL if row["Close"] >= row["Open"] else BEAR
        draw.line((center, high_y, center, low_y), fill=color, width=2)
        body_top, body_bottom = min(open_y, close_y), max(open_y, close_y)
        if body_bottom - body_top < 2:
            body_bottom = body_top + 2
        draw.rectangle(
            (int(center - candle_width / 2), body_top,
             int(center + candle_width / 2), body_bottom),
            fill=color, outline=color,
        )

    # Volume panel.
    draw.rounded_rectangle((left, volume_top, right, bottom), radius=10, fill=PANEL, outline=GRID)
    draw.text((left + 10, volume_top + 8), "VOLUME", fill=MUTED, font=small_font)
    volumes = _finite_values(data["Volume"])
    max_volume = max((value for value in volumes if value is not None), default=0.0) or 1.0
    volume_height = bottom - volume_top - 35
    for index, (_, row) in enumerate(data.iterrows()):
        center = int(left + (index + 0.5) * slot)
        volume = volumes[index] or 0.0
        bar_height = int(volume / max_volume * volume_height)
        color = BULL if row["Close"] >= row["Open"] else BEAR
        draw.rectangle(
            (int(center - candle_width / 2), bottom - bar_height,
             int(center + candle_width / 2), bottom - 1),
            fill=color,
        )

    # Sparse date labels keep the image legible at a glance.
    label_count = min(6, count)
    for index in sorted(set(round(i * (count - 1) / max(label_count - 1, 1))
                            for i in range(label_count))):
        stamp = pd.Timestamp(data.index[index]).strftime("%d %b")
        x = int(left + (index + 0.5) * slot)
        draw.text((x - 22, bottom + 18), stamp, fill=MUTED, font=small_font)

    legend_y = height - 35
    draw.text((left, legend_y), "SMA 20", fill=SMA20_COLOR, font=small_font)
    draw.text((left + 90, legend_y), "SMA 50", fill=SMA50_COLOR, font=small_font)
    draw.text((left + 180, legend_y), "Prior range levels", fill=LEVEL_COLOR, font=small_font)

    output = BytesIO()
    image.save(output, format="PNG", optimize=True)
    return output.getvalue()
