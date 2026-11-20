import base64
import json
from unittest.mock import patch

import pytest

from ai_layer.gemini_vision_provider import (
    GeminiVisionProvider,
    GeminiVisionProviderError,
)


CONTEXT = {
    "context_type": "OHLCV_CANDLE_RESEARCH",
    "research_only": True,
    "execution_authority": False,
    "risk_override_authority": False,
    "latest_candle": {"close": 123.4, "patterns": ["DOJI"]},
}


def test_requires_explicit_vision_model_before_network():
    provider = GeminiVisionProvider(api_key="test-key", model="")
    with pytest.raises(GeminiVisionProviderError, match="GEMINI_VISION_MODEL"):
        provider.generate_chart_analysis(
            image_bytes=b"png", mime_type="image/png", symbol="ABC",
            timeframe="1D", research_context=CONTEXT,
        )


def test_rejects_non_research_context_and_oversized_image():
    provider = GeminiVisionProvider(api_key="key", model="vision-model", max_image_bytes=3)
    bad_context = dict(CONTEXT, execution_authority=True)
    with pytest.raises(ValueError):
        provider.generate_chart_analysis(
            image_bytes=b"png", mime_type="image/png", symbol="ABC",
            timeframe="1D", research_context=bad_context,
        )
    with pytest.raises(ValueError, match="5 MB"):
        provider.generate_chart_analysis(
            image_bytes=b"large", mime_type="image/png", symbol="ABC",
            timeframe="1D", research_context=CONTEXT,
        )


def test_sends_chart_as_inline_image_and_returns_research_only_result():
    provider = GeminiVisionProvider(api_key="secret", model="verified-vision-model")
    response = {
        "candidates": [{
            "content": {"parts": [{"text": "The chart shows a possible consolidation."}]}
        }]
    }

    class FakeResponse:
        def __enter__(self):
            return self
        def __exit__(self, *args):
            return False
        def read(self):
            return json.dumps(response).encode()

    captured = {}
    def fake_urlopen(request, timeout):
        captured["body"] = json.loads(request.data.decode())
        captured["headers"] = dict(request.header_items())
        return FakeResponse()

    with patch("ai_layer.gemini_vision_provider.urlopen", side_effect=fake_urlopen):
        result = provider.generate_chart_analysis(
            image_bytes=b"chart-png",
            mime_type="image/png",
            symbol="RELIANCE",
            timeframe="1D",
            research_context=CONTEXT,
        )

    parts = captured["body"]["contents"][0]["parts"]
    image_part = next(part for part in parts if "inline_data" in part)
    assert image_part["inline_data"]["mime_type"] == "image/png"
    assert base64.b64decode(image_part["inline_data"]["data"]) == b"chart-png"
    assert any(key.lower() == "x-goog-api-key" for key in captured["headers"])
    assert result.payload["action"] == "RESEARCH_ONLY"
    assert result.payload["summary"].startswith("The chart")
    assert result.actual_cost_inr == 0.0


def test_rejects_invalid_image_and_context():
    provider = GeminiVisionProvider(api_key="key", model="vision-model")
    with pytest.raises(ValueError):
        provider.generate_chart_analysis(
            image_bytes=b"image", mime_type="image/gif", symbol="ABC",
            timeframe="1D", research_context=CONTEXT,
        )
    with pytest.raises(TypeError):
        provider.generate_chart_analysis(
            image_bytes=b"image", mime_type="image/png", symbol="ABC",
            timeframe="1D", research_context=[],
        )
