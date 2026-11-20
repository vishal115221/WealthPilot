import base64
import json
from io import BytesIO

import pytest
from PIL import Image

from ai_layer.market_analyst.vision_analyzer import (
    GeminiVisionAnalyzer,
    GeminiVisionError,
)


def _png():
    image = Image.new("RGB", (32, 24), "white")
    output = BytesIO()
    image.save(output, format="PNG")
    return output.getvalue()


class _Response:
    def __init__(self, payload):
        self.payload = json.dumps(payload).encode()

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def read(self):
        return self.payload


def test_builds_multimodal_request_and_returns_research_only(monkeypatch):
    captured = {}

    def fake_urlopen(request, timeout):
        captured["body"] = json.loads(request.data)
        captured["headers"] = request.headers
        captured["timeout"] = timeout
        return _Response({
            "candidates": [{
                "content": {"parts": [{"text": "Visible consolidation; no confirmed breakout."}]}
            }]
        })

    monkeypatch.setattr(
        "ai_layer.market_analyst.vision_analyzer.urlopen", fake_urlopen
    )
    analyzer = GeminiVisionAnalyzer(api_key="test-secret", model="test-vision")
    result = analyzer.analyze_chart(
        _png(),
        {"symbol": "TEST", "timeframe": "1D", "research_only": True},
    )

    parts = captured["body"]["contents"][0]["parts"]
    assert parts[0]["inline_data"]["mime_type"] == "image/png"
    assert base64.b64decode(parts[0]["inline_data"]["data"])
    assert "TEST" in parts[1]["text"]
    assert "test-secret" not in str(captured["body"])
    assert result["research_only"] is True
    assert result["execution_authority"] is False
    assert result["risk_override_authority"] is False
    assert result["billing_status"].startswith("NOT_METERED")


def test_requires_api_key_and_valid_inputs():
    analyzer = GeminiVisionAnalyzer(api_key="")
    with pytest.raises(GeminiVisionError):
        analyzer.analyze_chart(_png(), {})
    analyzer = GeminiVisionAnalyzer(api_key="test")
    with pytest.raises(TypeError):
        analyzer.analyze_chart("not-bytes", {})
    with pytest.raises(TypeError):
        analyzer.analyze_chart(_png(), [])
    with pytest.raises(ValueError):
        analyzer.analyze_chart(b"not-an-image", {})


def test_rejects_oversized_images_and_context():
    analyzer = GeminiVisionAnalyzer(api_key="test", max_image_bytes=10)
    with pytest.raises(ValueError):
        analyzer.analyze_chart(_png(), {})
    analyzer = GeminiVisionAnalyzer(api_key="test")
    with pytest.raises(ValueError):
        analyzer.analyze_chart(_png(), {"large": "x" * 17000})


def test_handles_provider_error_without_exposing_credentials(monkeypatch):
    from urllib.error import HTTPError

    def fail(*args, **kwargs):
        raise HTTPError("https://example.invalid", 429, "rate limited", {}, None)

    monkeypatch.setattr(
        "ai_layer.market_analyst.vision_analyzer.urlopen", fail
    )
    analyzer = GeminiVisionAnalyzer(api_key="top-secret")
    with pytest.raises(GeminiVisionError) as error:
        analyzer.analyze_chart(_png(), {})
    assert "top-secret" not in str(error.value)
