import json
from unittest.mock import patch

from ai_layer.gemini_provider import GeminiProvider, GeminiProviderError


class FakeResponse:
    def __init__(self, payload):
        self.payload = json.dumps(payload).encode("utf-8")

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def read(self):
        return self.payload


def test_gemini_provider_posts_to_flash_lite_and_returns_research_only():
    response = {"candidates": [{"content": {"parts": [{"text": "A concise answer."}]}}]}
    with patch("ai_layer.gemini_provider.urlopen", return_value=FakeResponse(response)) as mocked:
        result = GeminiProvider(api_key="test-secret").generate(
            "ANSWER_GENERAL_QUESTION",
            {"market_context": {"user_question": "Explain a moving average."}},
            300,
        )
    request = mocked.call_args.args[0]
    assert request.full_url.endswith("/gemini-3.5-flash-lite:generateContent")
    assert request.get_header("X-goog-api-key") == "test-secret"
    body = json.loads(request.data.decode("utf-8"))
    assert "Explain a moving average." in body["contents"][0]["parts"][0]["text"]
    assert result.payload["summary"] == "A concise answer."
    assert result.payload["action"] == "RESEARCH_ONLY"
    assert result.actual_cost_inr == 0.0


def test_gemini_provider_requires_api_key_without_network_call():
    with patch("ai_layer.gemini_provider.urlopen") as mocked:
        try:
            GeminiProvider(api_key="").generate(
                "ANSWER_GENERAL_QUESTION", {"market_context": {}}, 300
            )
        except GeminiProviderError as exc:
            assert "GEMINI_API_KEY" in str(exc)
        else:
            raise AssertionError("Expected missing-key error")
    mocked.assert_not_called()


def test_gemini_provider_rejects_empty_response():
    with patch("ai_layer.gemini_provider.urlopen", return_value=FakeResponse({})):
        try:
            GeminiProvider(api_key="test-secret").generate(
                "ANSWER_GENERAL_QUESTION", {"market_context": {}}, 300
            )
        except GeminiProviderError as exc:
            assert "no answer" in str(exc)
        else:
            raise AssertionError("Expected empty-response error")
