"""Gemini-primary, Ollama-fallback provider for the existing AI gateway."""
from ai_layer.gemini_provider import GeminiProvider, GeminiProviderError
from ai_layer.ollama_provider import OllamaProvider
from ai_layer.service import ProviderResult


class HybridProvider:
    """Try Gemini first; fall back to local Ollama without changing gateway policy."""

    def __init__(self, gemini=None, ollama=None):
        self.gemini = gemini or GeminiProvider()
        self.ollama = ollama or OllamaProvider()

    def generate(self, task, context, max_output_tokens):
        try:
            return self.gemini.generate(task, context, max_output_tokens)
        except GeminiProviderError:
            return self.ollama.generate(task, context, max_output_tokens)
