"""Optional Gemini vision adapter for research-only chart interpretation.

This adapter is intentionally separate from AIResearchService until actual
provider usage and billing can be accounted for. It never has broker access.
"""
import base64
import json
import os
from io import BytesIO
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from PIL import Image


class GeminiVisionError(RuntimeError):
    """Raised when chart-image analysis cannot be completed safely."""


VISION_SYSTEM_PROMPT = (
    "You are WealthPilot's visual chart research analyst. Interpret only the "
    "chart image and the supplied structured OHLCV evidence. Distinguish "
    "visible observations from hypotheses. Do not invent prices, candles, "
    "volume, indicators, timestamps, or patterns. If the chart is unclear, "
    "say so. A chart pattern is not a prediction. Identify bullish, bearish, "
    "and neutral interpretations where supported, conflicting evidence, "
    "important uncertainty, and what would invalidate each hypothesis. "
    "Never provide an order instruction, approve a trade, change risk limits, "
    "or enable live trading. This is research only."
)


class GeminiVisionAnalyzer:
    """Send one bounded chart PNG/JPEG and matching structured evidence to Gemini."""

    def __init__(self, api_key=None, model=None, timeout=45, max_image_bytes=4_000_000):
        self.api_key = (
            api_key if api_key is not None
            else os.getenv("GEMINI_API_KEY", "").strip()
        )
        self.model = model or os.getenv("GEMINI_VISION_MODEL") or os.getenv(
            "GEMINI_MODEL", "gemini-3.5-flash-lite"
        )
        self.timeout = timeout
        self.max_image_bytes = max_image_bytes

    def analyze_chart(self, image_bytes, structured_context, question=None):
        if not self.api_key:
            raise GeminiVisionError("GEMINI_API_KEY is not configured.")
        if not isinstance(image_bytes, (bytes, bytearray)) or not image_bytes:
            raise TypeError("image_bytes must contain a non-empty PNG or JPEG image.")
        if len(image_bytes) > self.max_image_bytes:
            raise ValueError("Chart image exceeds the configured 4 MB safety limit.")
        if not isinstance(structured_context, dict):
            raise TypeError("structured_context must be a dictionary.")
        try:
            with Image.open(BytesIO(image_bytes)) as image:
                image_format = image.format
                image.verify()
        except Exception as exc:
            raise ValueError("Chart image must be a valid PNG or JPEG.") from exc
        mime_type = {"PNG": "image/png", "JPEG": "image/jpeg"}.get(image_format)
        if mime_type is None:
            raise ValueError("Only PNG and JPEG chart images are supported.")

        context_json = json.dumps(
            structured_context, ensure_ascii=False, allow_nan=False, default=str
        )
        if len(context_json) > 16000:
            raise ValueError("Structured chart context exceeds the 16 KB limit.")

        prompt = (
            "Analyze the attached WealthPilot chart together with its matching "
            "structured OHLCV evidence. The structured evidence is authoritative "
            "for exact numeric values; use the image for visual shape and layout. "
            "Do not infer missing candles or claim live data.\n\n"
            f"Research question: {(question or 'Describe the chart structure and competing scenarios.')[:1200]}\n"
            f"Structured evidence:\n{context_json}"
        )
        body = json.dumps({
            "systemInstruction": {"parts": [{"text": VISION_SYSTEM_PROMPT}]},
            "contents": [{
                "role": "user",
                "parts": [
                    {
                        "inline_data": {
                            "mime_type": mime_type,
                            "data": base64.b64encode(image_bytes).decode("ascii"),
                        }
                    },
                    {"text": prompt},
                ],
            }],
            "generationConfig": {
                "maxOutputTokens": 1200,
                "temperature": 0.2,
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
            raise GeminiVisionError(
                f"Gemini vision request failed with HTTP {exc.code}."
            ) from exc
        except (URLError, TimeoutError, OSError, ValueError) as exc:
            raise GeminiVisionError(
                "Gemini vision is unavailable or returned invalid data."
            ) from exc

        try:
            parts = data["candidates"][0]["content"]["parts"]
            summary = "".join(
                part.get("text", "") for part in parts if isinstance(part, dict)
            ).strip()
        except (KeyError, IndexError, TypeError):
            summary = ""
        if not summary:
            raise GeminiVisionError("Gemini returned no chart-analysis text.")

        # Deliberately return no billing estimate. Do not wire this adapter into
        # the budget-gated service until provider usage/cost settlement is added.
        return {
            "summary": summary,
            "model": self.model,
            "image_mime_type": mime_type,
            "research_only": True,
            "execution_authority": False,
            "risk_override_authority": False,
            "billing_status": "NOT_METERED_DO_NOT_USE_WITH_BILLING_ENABLED",
        }
