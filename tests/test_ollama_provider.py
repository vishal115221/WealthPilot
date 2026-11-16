import json
from unittest.mock import patch

from ai_layer.ollama_provider import OllamaProvider, OllamaProviderError


class FakeStreamResponse:
    def __init__(self, events):
        self.lines = [json.dumps(event).encode("utf-8") + b"\n" for event in events]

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
    assert "".join(received) == "A scanner filters stocks."
    assert all(received), "Streaming callbacks should not emit empty chunks."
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


def test_ollama_provider_uses_natural_conversation_prompt_and_context():
    events = [
        {"message": {"content": "Hey! Main badhiya hoon 😄"}, "done": False},
        {"message": {"content": " Tum batao?"}, "done": True},
    ]
    with patch("ai_layer.ollama_provider.urlopen",
               return_value=FakeStreamResponse(events)) as mocked:
        result = OllamaProvider().generate(
            "ANSWER_GENERAL_QUESTION",
            {"market_context": {
                "user_question": "hello kya haal hai",
                "conversation_history": "Earlier chat context",
            }},
            600,
        )

    request = mocked.call_args.args[0]
    body = json.loads(request.data.decode("utf-8"))
    system_prompt = body["messages"][0]["content"].lower()
    user_prompt = body["messages"][1]["content"].lower()
    assert "talk naturally" in system_prompt
    assert "greet back warmly" in system_prompt
    assert "match the user's language" in system_prompt
    assert "hello kya haal hai" in user_prompt
    assert "earlier chat context" in user_prompt
    assert body["think"] is False
    assert "Hey! Main badhiya hoon" in result.payload["summary"]


def test_ollama_provider_keeps_market_data_limitations_relevant_not_generic():
    events = [
        {"message": {"content": "I don't have a live quote for that stock."},
         "done": True},
    ]
    with patch("ai_layer.ollama_provider.urlopen",
               return_value=FakeStreamResponse(events)) as mocked:
        OllamaProvider().generate(
            "ANSWER_GENERAL_QUESTION",
            {"market_context": {
                "user_question": "How is the stock doing right now?"
            }},
            600,
        )
    body = json.loads(mocked.call_args.args[0].data.decode("utf-8"))
    system_prompt = body["messages"][0]["content"].lower()
    assert "do not turn it into a market disclaimer" in system_prompt
    assert "never invent current prices" in system_prompt
