"""Local Ollama adapter for the provider-neutral WealthPilot AI gateway."""
import json
import os
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from ai_layer.service import ProviderResult


class OllamaProviderError(RuntimeError):
    """Raised when the local Ollama service cannot complete a request."""


class OllamaProvider:
    """Call a locally running Ollama chat model; no cloud data transfer."""

    def __init__(self, model=None, base_url=None, timeout=90):
        self.model = model or os.getenv("OLLAMA_MODEL", "qwen3:4b")
        self.base_url = (base_url or os.getenv(
            "OLLAMA_BASE_URL", "http://127.0.0.1:11434"
        )).rstrip("/")
        self.timeout = timeout

    def generate(self, task, context, max_output_tokens):
        market_context = context.get("market_context", {})
        question = str(market_context.get("user_question", "")).strip()
        if not question:
            question = "Explain the requested WealthPilot research topic."
        # Keep the first chat version deliberately simple: no replayed chat
        # history, which can confuse small local models and inflate prompts.
        prompt = (
            "Answer this user question clearly and helpfully: "
            + question[:2500]
            + "\\n\\nReturn one valid JSON object with exactly these fields: "
            + '{"summary":"your complete answer here",'
            + '"evidence_refs":[],"risks":[],"uncertainties":[],'
            + '"action":"RESEARCH_ONLY"}. '
            + "The summary field is required and must contain a useful, non-empty "
            + "answer. Use arrays of strings for the other three fields. "
            + "Do not include markdown fences or any text outside the JSON object. "
            + "Do not claim access to current prices, news, portfolio data or scanner "
            + "results unless supplied. Never provide order execution instructions."
        )
        body = json.dumps({
            "model": self.model,
            "messages": [
                {
                    "role": "system",
                    "content": (
                        "You are WealthPilot's educational research assistant. "
                        "You cannot place or approve orders, change risk limits, "
                        "or enable live trading. Follow the user's requested JSON "
                        "schema exactly. Always provide a non-empty summary."
                    ),
                },
                {"role": "user", "content": prompt},
            ],
            "stream": False,
            "think": False,
            "format": "json",
            "options": {"num_predict": max(800, max_output_tokens)},
        }).encode("utf-8")
        request = Request(
            f"{self.base_url}/api/chat", data=body,
            headers={"Content-Type": "application/json"}, method="POST",
        )
        try:
            with urlopen(request, timeout=self.timeout) as response:
                result = json.loads(response.read().decode("utf-8"))
        except (HTTPError, URLError, TimeoutError, OSError, ValueError) as exc:
            raise OllamaProviderError(
                "Could not get a response from local Ollama. Check that Ollama "
                "is running and the configured model is installed."
            ) from exc
        try:
            content = result["message"]["content"]
            payload = json.loads(content)
        except (KeyError, TypeError, ValueError) as exc:
            raise OllamaProviderError(
                "Ollama returned an invalid JSON response."
            ) from exc
        if not isinstance(payload, dict) or not isinstance(
            payload.get("summary"), str
        ) or not payload["summary"].strip():
            raise OllamaProviderError(
                "Ollama returned JSON without a usable summary. Please try again."
            )
        # Ollama runs locally; there is no provider invoice. Hardware/electricity
        # costs are not included in the AI API budget.
        return ProviderResult(payload=payload, actual_cost_inr=0.0)
