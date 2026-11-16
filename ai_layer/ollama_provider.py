"""Streaming local Ollama adapter for WealthPilot's research-only AI gateway."""
import json
import os
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from ai_layer.service import ProviderResult


class OllamaProviderError(RuntimeError):
    """Raised when the local Ollama service cannot complete a request."""


def _visible_chunks(text, state, final=False):
    """Strip Qwen reasoning blocks, including tags split across stream chunks."""
    output = []
    state["pending"] += text
    while state["pending"]:
        marker = "</think>" if state["in_think"] else "<think>"
        index = state["pending"].find(marker)
        if index >= 0:
            if not state["in_think"]:
                visible = state["pending"][:index]
                if visible:
                    output.append(visible)
                state["in_think"] = True
            state["pending"] = state["pending"][index + len(marker):]
            if state["in_think"] and marker == "</think>":
                state["in_think"] = False
            continue
        if final:
            if not state["in_think"]:
                output.append(state["pending"])
            state["pending"] = ""
            break
        keep = len(marker) - 1
        if len(state["pending"]) > keep:
            safe = state["pending"][:-keep] if keep else state["pending"]
            state["pending"] = state["pending"][-keep:] if keep else ""
            if not state["in_think"]:
                output.append(safe)
        break
    return "".join(output)


class OllamaProvider:
    """Stream responses from a locally running Ollama model."""

    def __init__(self, model=None, base_url=None, timeout=180):
        self.model = model or os.getenv("OLLAMA_MODEL", "qwen3:4b")
        self.base_url = (base_url or os.getenv(
            "OLLAMA_BASE_URL", "http://127.0.0.1:11434"
        )).rstrip("/")
        self.timeout = timeout

    def generate(self, task, context, max_output_tokens):
        return self.generate_stream(task, context, max_output_tokens)

    def generate_stream(self, task, context, max_output_tokens, on_token=None):
        question = str(
            context.get("market_context", {}).get("user_question", "")
        ).strip() or "Explain the requested WealthPilot research topic."
        prompt = (
            "You are WealthPilot's educational trading research assistant. "
            "Answer this question clearly, accurately and in plain text: "
            + question[:2500]
            + "\n\nDo not use JSON or markdown code fences. Explain important "
            "risks and uncertainty where relevant. Do not claim access to current "
            "prices, news, portfolio data or scanner results unless supplied. "
            "You cannot place or approve orders, change risk limits, enable live "
            "trading, or provide instructions to execute a trade."
        )
        body = json.dumps({
            "model": self.model,
            "messages": [
                {"role": "system", "content": (
                    "You are an educational research assistant. You have no "
                    "trading or account-control capabilities. Never invent "
                    "live market data or claim to have inspected unavailable data."
                )},
                {"role": "user", "content": prompt},
            ],
            "stream": True,
            "think": False,
            "options": {"num_predict": max(800, max_output_tokens)},
        }).encode("utf-8")
        request = Request(
            f"{self.base_url}/api/chat", data=body,
            headers={"Content-Type": "application/json"}, method="POST",
        )
        chunks = []
        filter_state = {"pending": "", "in_think": False}
        try:
            with urlopen(request, timeout=self.timeout) as response:
                while True:
                    line = response.readline()
                    if not line:
                        break
                    if not line.strip():
                        continue
                    event = json.loads(line.decode("utf-8"))
                    message = event.get("message") or {}
                    # Ollama may expose reasoning separately, or Qwen may emit
                    # <think>...</think> inline. Never forward either to the UI.
                    token = message.get("content", "")
                    if token:
                        visible = _visible_chunks(token, filter_state)
                        if visible:
                            chunks.append(visible)
                            if on_token is not None:
                                on_token(visible)
                    if event.get("done"):
                        break
        except (HTTPError, URLError, TimeoutError, OSError, ValueError) as exc:
            raise OllamaProviderError(
                "Could not stream a response from local Ollama. Check that "
                "Ollama is running and the configured model is installed."
            ) from exc

        remaining = _visible_chunks("", filter_state, final=True)
        if remaining:
            chunks.append(remaining)
            if on_token is not None:
                on_token(remaining)
        summary = "".join(chunks).strip()
        if not summary:
            raise OllamaProviderError(
                "Ollama completed without returning an answer. Please try again."
            )
        return ProviderResult(
            payload={
                "summary": summary, "evidence_refs": [], "risks": [],
                "uncertainties": [], "action": "RESEARCH_ONLY",
            },
            actual_cost_inr=0.0,
        )
