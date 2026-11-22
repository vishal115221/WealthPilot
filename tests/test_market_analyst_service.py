from dataclasses import dataclass

import pandas as pd
import pytest

from config.capabilities import set_capability_enabled, CapabilityDisabledError

from ai_layer.market_analyst.service import MarketAnalyst


def _frame(count=30):
    index = pd.date_range("2026-01-01", periods=count, freq="D")
    close = [100 + i * 0.5 for i in range(count)]
    return pd.DataFrame({
        "Open": [value - 0.2 for value in close],
        "High": [value + 1 for value in close],
        "Low": [value - 1 for value in close],
        "Close": close,
        "Volume": [1000 + i * 10 for i in range(count)],
    }, index=index)


@dataclass
class _ProviderResult:
    payload: dict


class _VisionProvider:
    def __init__(self, result=None, error=None):
        self.result = result or _ProviderResult({
            "summary": "Possible consolidation; wait for confirmation.",
            "action": "RESEARCH_ONLY",
        })
        self.error = error
        self.calls = []

    def generate_chart_analysis(self, **kwargs):
        self.calls.append(kwargs)
        if self.error:
            raise self.error
        return self.result


def test_local_analysis_and_chart_work_without_vision_provider():
    result = MarketAnalyst().analyze(
        _frame(), symbol="RELIANCE", timeframe="1D"
    )
    assert result.analysis["symbol"] == "RELIANCE"
    assert result.chart_png.startswith(b"\x89PNG")
    assert result.visual_analysis is None
    assert result.visual_status == "NOT_REQUESTED"
    assert result.research_only is True
    assert result.execution_authority is False


def test_requested_vision_without_provider_keeps_local_result():
    result = MarketAnalyst().analyze(
        _frame(), symbol="ABC", timeframe="15M", use_vision=True
    )
    assert result.chart_png.startswith(b"\x89PNG")
    assert result.visual_status == "VISION_PROVIDER_NOT_CONFIGURED"
    assert result.visual_analysis is None


def test_vision_receives_same_structured_analysis_and_generated_chart():
    provider = _VisionProvider()
    result = MarketAnalyst(provider).analyze(
        _frame(), symbol="ABC", timeframe="1H",
        use_vision=True, question="Explain the price action."
    )
    assert result.visual_status == "COMPLETED"
    assert result.visual_analysis.startswith("Possible consolidation")
    sent = provider.calls[0]
    assert sent["research_context"] == result.analysis
    assert sent["image_bytes"] == result.chart_png
    assert sent["research_context"]["execution_authority"] is False


def test_vision_failure_does_not_discard_local_research():
    provider = _VisionProvider(error=TimeoutError("private provider detail"))
    result = MarketAnalyst(provider).analyze(
        _frame(), symbol="ABC", timeframe="1D", use_vision=True
    )
    assert result.visual_status == "FAILED: TimeoutError"
    assert result.analysis["candle_count"] == 30
    assert result.chart_png.startswith(b"\x89PNG")


def test_rejects_provider_output_that_is_not_research_only():
    provider = _VisionProvider(result=_ProviderResult({
        "summary": "Execute this trade",
        "action": "PLACE_ORDER",
    }))
    result = MarketAnalyst(provider).analyze(
        _frame(), symbol="ABC", timeframe="1D", use_vision=True
    )
    assert result.visual_status == "FAILED: ValueError"
    assert result.visual_analysis is None



def test_disabled_ai_capability_blocks_visual_provider_call(tmp_path):
    capability_db = tmp_path / "capabilities.db"
    set_capability_enabled("ai.assistant", False, db_path=capability_db)
    provider = _VisionProvider()
    analyst = MarketAnalyst(provider, capability_db_path=capability_db)

    with pytest.raises(CapabilityDisabledError, match="disabled"):
        analyst.analyze(
            _frame(), symbol="ABC", timeframe="1D", use_vision=True
        )

    assert provider.calls == []
