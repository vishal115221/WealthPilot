import json
from unittest.mock import patch

from ai_layer.ollama_provider import OllamaProvider, OllamaProviderError


class FakeResponse:
    def __init__(self, payload):
        self.payload = payload

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def read(self):
        return json.dumps(self.payload).encode("utf-8")


def test_ollama_provider_returns_research_only_json():
    response = FakeResponse({"message": {"content": json.dumps({
        "summary": "A moving-average crossover is not sufficient alone.",
        "evidence_refs": [], "risks": ["False signals are possible."],
        "uncertainties": [], "action": "RESEARCH_ONLY",
    })}})
    with patch("ai_layer.ollama_provider.urlopen", return_value=response):
        result = OllamaProvider().generate(
            "ANSWER_GENERAL_QUESTION",
            {"market_context": {"user_question": "Explain a scanner."}},
            300,
        )
    assert result.payload["action"] == "RESEARCH_ONLY"
    assert result.actual_cost_inr == 0.0


def test_ollama_provider_fails_closed_when_service_is_unavailable():
    with patch("ai_layer.ollama_provider.urlopen", side_effect=OSError("offline")):
        try:
            OllamaProvider().generate(
                "ANSWER_GENERAL_QUESTION", {"market_context": {}}, 300
            )
        except OllamaProviderError:
            pass
        else:
            raise AssertionError("Expected OllamaProviderError")
