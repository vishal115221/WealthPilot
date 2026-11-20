"""Gemini Flash-Lite adapter for WealthPilot's research-only AI gateway."""
import json
import os
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from ai_layer.service import ProviderResult
from ai_layer.ollama_provider import SYSTEM_PROMPT


class GeminiProviderError(RuntimeError):
    """Raised when Gemini is unavailable or returns an invalid response."""


class GeminiProvider:
    """Call Gemini's text generation API without exposing credentials in logs."""

    def __init__(self, api_key=None, model=None, timeout=30):
        self.api_key = (
            api_key if api_key is not None
            else os.getenv("GEMINI_API_KEY", "").strip()
        )
        self.model = model or os.getenv("GEMINI_MODEL", "gemini-3.5-flash-lite")
        self.timeout = timeout

    def generate(self, task, context, max_output_tokens):
        if not self.api_key:
            raise GeminiProviderError(
                "GEMINI_API_KEY is not configured; switching to local fallback."
            )

        market_context = context.get("market_context", {})
        question = str(market_context.get("user_question", "")).strip()
        if not question:
            question = "Please explain the supplied WealthPilot research context."
        history = str(market_context.get("conversation_history", ""))[:5000]
        safe_context = {
            key: value for key, value in market_context.items()
            if key not in {"user_question", "conversation_history"}
        }
        prompt = (
            "Answer the user's message naturally and directly. Match their "
            "language and tone. Do not invent live prices, news, portfolio "
            "values or scanner results. If current data is not supplied, say "
            "so plainly. WealthPilot AI is research-only: never provide an "
            "order instruction, approve a trade, change risk limits or enable "
            "live trading.\n\n"
            f"Task: {task}\nUser message: {question[:2500]}\n"
            f"Conversation history:\n{history}\n"
            "Read-only WealthPilot context:\n"
            + json.dumps(safe_context, ensure_ascii=False, default=str)[:5000]
        )
        body = json.dumps({
            "systemInstruction": {"parts": [{"text": SYSTEM_PROMPT}]},
            "contents": [{"role": "user", "parts": [{"text": prompt}]}],
            "generationConfig": {
                "maxOutputTokens": max_output_tokens,
                "temperature": 0.4,
                "responseMimeType": "text/plain",
            },
        }).encode("utf-8")
        request = Request(
            f"https://generativelanguage.googleapis.com/v1beta/models/"
            f"{self.model}:generateContent",
            data=body,
            headers={
                "Content-Type": "application/json",
                "x-goog-api-key": self.api_key,
            },
            method="POST",
        )
        try:
            with urlopen(request, timeout=self.timeout) as response:
                data = json.loads(response.read().decode("utf-8"))
        except HTTPError as exc:
            # Do not include request headers or the API key in exception text.
            raise GeminiProviderError(
                f"Gemini request failed with HTTP {exc.code}; local fallback will be tried."
            ) from exc
        except (URLError, TimeoutError, OSError, ValueError) as exc:
            raise GeminiProviderError(
                "Gemini is unavailable or returned invalid data; local fallback will be tried."
            ) from exc

        try:
            parts = data["candidates"][0]["content"]["parts"]
            summary = "".join(
                part.get("text", "") for part in parts
                if isinstance(part, dict)
            ).strip()
        except (KeyError, IndexError, TypeError):
            summary = ""
        if not summary:
            raise GeminiProviderError(
                "Gemini returned no answer; local fallback will be tried."
            )

        # This adapter is intended for Google's free-tier project only.
        # Do not attach billing to the AI Studio project unless cost accounting
        # is implemented and reviewed separately.
        return ProviderResult(
            payload={
                "summary": summary,
                "evidence_refs": [],
                "risks": [],
                "uncertainties": [],
                "action": "RESEARCH_ONLY",
            },
            actual_cost_inr=0.0,
        )
