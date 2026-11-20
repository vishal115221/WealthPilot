from ai_layer.hybrid_provider import HybridProvider
from ai_layer.gemini_provider import GeminiProviderError
from ai_layer.service import ProviderResult


class FakeGemini:
    def __init__(self, result=None, error=None):
        self.result, self.error, self.calls = result, error, 0

    def generate(self, *args):
        self.calls += 1
        if self.error:
            raise self.error
        return self.result


class FakeOllama:
    def __init__(self):
        self.calls = 0

    def generate(self, *args):
        self.calls += 1
        return ProviderResult(
            {"summary": "Local fallback", "evidence_refs": [],
             "risks": [], "uncertainties": [], "action": "RESEARCH_ONLY"},
            0.0,
        )


def test_hybrid_uses_gemini_when_available():
    expected = ProviderResult(
        {"summary": "Gemini answer", "evidence_refs": [],
         "risks": [], "uncertainties": [], "action": "RESEARCH_ONLY"},
        0.0,
    )
    gemini, ollama = FakeGemini(result=expected), FakeOllama()
    result = HybridProvider(gemini, ollama).generate(
        "ANSWER_GENERAL_QUESTION", {"market_context": {}}, 300
    )
    assert result is expected
    assert gemini.calls == 1
    assert ollama.calls == 0


def test_hybrid_falls_back_to_ollama_when_gemini_fails():
    gemini = FakeGemini(error=GeminiProviderError("offline"))
    ollama = FakeOllama()
    result = HybridProvider(gemini, ollama).generate(
        "ANSWER_GENERAL_QUESTION", {"market_context": {}}, 300
    )
    assert result.payload["summary"] == "Local fallback"
    assert gemini.calls == 1
    assert ollama.calls == 1
