"""Orchestrate local OHLCV research and optional visual AI interpretation."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import pandas as pd

from ai_layer.market_analyst.candle_analyzer import analyze_ohlcv
from ai_layer.market_analyst.chart_generator import generate_candlestick_chart
from config.capabilities import require_capability


@dataclass(frozen=True)
class MarketAnalystResult:
    """Research artifacts for one symbol and timeframe."""

    analysis: dict
    chart_png: bytes
    visual_analysis: str | None
    visual_status: str
    research_only: bool = True
    execution_authority: bool = False
    risk_override_authority: bool = False


class MarketAnalyst:
    """Run deterministic analysis first; use Gemini vision only when requested."""

    def __init__(self, vision_provider=None, capability_db_path=None):
        self.vision_provider = vision_provider
        self.capability_db_path = capability_db_path

    def analyze(
        self,
        frame: pd.DataFrame,
        *,
        symbol: str,
        timeframe: str,
        use_vision: bool = False,
        question: str | None = None,
        max_candles: int = 250,
    ) -> MarketAnalystResult:
        analysis = analyze_ohlcv(
            frame,
            symbol=symbol,
            timeframe=timeframe,
            max_candles=max_candles,
        )
        chart = generate_candlestick_chart(
            frame,
            symbol=symbol,
            timeframe=timeframe,
            max_candles=min(max_candles, 80),
        )

        visual_text = None
        if use_vision:
            capability_kwargs = {} if self.capability_db_path is None else {"db_path": self.capability_db_path}
            require_capability("ai.assistant", **capability_kwargs)
        visual_status = "NOT_REQUESTED"
        if use_vision:
            if self.vision_provider is None:
                visual_status = "VISION_PROVIDER_NOT_CONFIGURED"
            else:
                try:
                    provider_result = self.vision_provider.generate_chart_analysis(
                        image_bytes=chart,
                        mime_type="image/png",
                        symbol=symbol,
                        timeframe=timeframe,
                        research_context=analysis,
                        question=question,
                    )
                    if not isinstance(getattr(provider_result, "payload", None), dict):
                        raise TypeError("Vision provider returned an invalid result.")
                    if provider_result.payload.get("action") != "RESEARCH_ONLY":
                        raise ValueError("Vision provider returned a non-research response.")
                    visual_text = provider_result.payload.get("summary")
                    if not isinstance(visual_text, str) or not visual_text.strip():
                        raise ValueError("Vision provider returned an empty analysis.")
                    visual_text = visual_text.strip()
                    visual_status = "COMPLETED"
                except Exception as exc:
                    # Keep local analysis usable, but expose a sanitized failure status.
                    visual_status = f"FAILED: {type(exc).__name__}"

        return MarketAnalystResult(
            analysis=analysis,
            chart_png=chart,
            visual_analysis=visual_text,
            visual_status=visual_status,
        )
