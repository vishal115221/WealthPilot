import json
from unittest.mock import patch

from ai_layer.ollama_provider import OllamaProvider, OllamaProviderError


class FakeStreamResponse:
    def __init__(self, events):
        self.lines = [json.dumps(event).encode("utf-8") + b"\\n" for event in events]

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def readline(self):
        return self.lines.pop(0) if self.lines else b""


def test_ollama_provider_streams_tokens_and_returns_research_only_payload():
    events = [
        {"message": {"content": "A scanner "}, "done": False},
        {"message": {"content": "filters stocks."}, "done": False},
        {"message": {"content": ""}, "done": True},
    ]
    received = []
    with patch("ai_layer.ollama_provider.urlopen",
               return_value=FakeStreamResponse(events)):
        result = OllamaProvider().generate_stream(
            "ANSWER_GENERAL_QUESTION",
            {"market_context": {"user_question": "What is a scanner?"}},
            600, on_token=received.append,
        )
    assert received == ["A scanner ", "filters stocks."]
    assert result.payload["summary"] == "A scanner filters stocks."
    assert result.payload["action"] == "RESEARCH_ONLY"
    assert result.actual_cost_inr == 0.0


def test_ollama_provider_rejects_empty_stream():
    with patch("ai_layer.ollama_provider.urlopen",
               return_value=FakeStreamResponse([{"message": {}, "done": True}])):
        try:
            OllamaProvider().generate_stream(
                "ANSWER_GENERAL_QUESTION", {"market_context": {}}, 300
            )
        except OllamaProviderError as exc:
            assert "without returning an answer" in str(exc)
        else:
            raise AssertionError("Expected OllamaProviderError")


def test_ollama_provider_fails_when_service_is_unavailable():
    with patch("ai_layer.ollama_provider.urlopen", side_effect=OSError("offline")):
        try:
            OllamaProvider().generate(
                "ANSWER_GENERAL_QUESTION", {"market_context": {}}, 300
            )
        except OllamaProviderError:
            pass
        else:
            raise AssertionError("Expected OllamaProviderError")
