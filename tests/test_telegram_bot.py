import time

import pytest

from trading_modes import telegram_bot as bot


@pytest.fixture
def isolated_state_db(tmp_path, monkeypatch):
    monkeypatch.setattr(bot, "STATE_DB", tmp_path / "telegram-state.db")


def test_callback_claim_is_one_time(isolated_state_db):
    token = bot._store_callback("cash", "proposal-1", "APPROVE")

    row = bot._claim_callback(f"a:{token}")

    assert row["proposal_id"] == "proposal-1"
    with pytest.raises(bot.BotError, match="already used"):
        bot._claim_callback(f"a:{token}")


def test_wrong_button_action_does_not_consume_callback(isolated_state_db):
    token = bot._store_callback("cash", "proposal-2", "APPROVE")

    with pytest.raises(bot.BotError, match="does not match"):
        bot._claim_callback(f"r:{token}")

    row = bot._claim_callback(f"a:{token}")
    assert row["proposal_id"] == "proposal-2"


def test_expired_callback_is_consumed(isolated_state_db, monkeypatch):
    token = bot._store_callback("derivative", "proposal-3", "EXECUTE")
    with bot._connect() as conn:
        conn.execute(
            "UPDATE telegram_callbacks SET created_at=? WHERE token=?",
            (int(time.time()) - bot.CALLBACK_TTL_SECONDS - 1, token),
        )

    with pytest.raises(bot.BotError, match="expired"):
        bot._claim_callback(f"e:{token}")

    with pytest.raises(bot.BotError, match="already used"):
        bot._claim_callback(f"e:{token}")


@pytest.mark.parametrize("payload", ["", "x", "x:token", "a:", "z:token"])
def test_malformed_callback_is_rejected(isolated_state_db, payload):
    with pytest.raises(bot.BotError, match="Invalid approval button"):
        bot._claim_callback(payload)

@pytest.mark.parametrize(
    ("proposal_type", "expected_asset_class"),
    [("cash", "CASH"), ("derivative", "DERIVATIVE")],
)
def test_approved_telegram_proposal_routes_through_shared_paper_gateway(
    proposal_type, expected_asset_class, monkeypatch
):
    from data.providers import zerodha_provider
    from trading_modes import paper_proposal_adapter

    provider = object()
    monkeypatch.setattr(
        zerodha_provider,
        "ZerodhaMarketDataProvider",
        lambda: provider,
    )
    captured = {}

    def execute(self, request):
        captured["request"] = request
        return {"status": "FILLED", "order_id": 42}

    monkeypatch.setattr(paper_proposal_adapter.PaperProposalAdapter, "execute", execute)

    result = bot._execute_approved(proposal_type, "a" * 64)

    assert result == {"status": "FILLED", "order_id": 42}
    request = captured["request"]
    assert request.proposal_id == "a" * 64
    assert request.asset_class == expected_asset_class
    assert request.context["provider"] is provider
    assert request.context["now"].tzinfo is not None
    assert str(request.context["now"].tzinfo) == "Asia/Kolkata"


@pytest.mark.parametrize("proposal_type", ["cash", "derivative"])
def test_telegram_execution_rejects_unknown_proposal_type_without_adapter_call(
    proposal_type, monkeypatch
):
    from data.providers import zerodha_provider
    from trading_modes import paper_proposal_adapter

    called = []
    monkeypatch.setattr(
        zerodha_provider, "ZerodhaMarketDataProvider", lambda: object()
    )
    monkeypatch.setattr(
        paper_proposal_adapter.PaperProposalAdapter,
        "execute",
        lambda self, request: called.append(request),
    )

    with pytest.raises(RuntimeError, match="Unsupported proposal type"):
        bot._execute_approved("unsupported", "a" * 64)

    assert called == []

