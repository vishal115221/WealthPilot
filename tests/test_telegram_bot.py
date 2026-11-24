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


def test_telegram_execution_rejects_unknown_proposal_type_without_adapter_call(monkeypatch):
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



def test_decision_callback_can_be_retried_until_decision_is_persisted(isolated_state_db):
    token = bot._store_callback("cash", "proposal-retry", "APPROVE")

    first = bot._claim_callback(f"a:{token}", consume=False)
    second = bot._claim_callback(f"a:{token}", consume=False)

    assert first["token"] == second["token"] == token
    with bot._connect() as conn:
        consumed = conn.execute(
            "SELECT consumed_at FROM telegram_callbacks WHERE token=?", (token,)
        ).fetchone()[0]
    assert consumed is None

    bot._consume_callback(token)
    with pytest.raises(bot.BotError, match="already used"):
        bot._claim_callback(f"a:{token}", consume=False)


def test_decision_callback_consume_is_atomic_and_one_time(isolated_state_db):
    token = bot._store_callback("derivative", "proposal-retry-2", "REJECT")

    bot._consume_callback(token)

    with pytest.raises(bot.BotError, match="already processed"):
        bot._consume_callback(token)


@pytest.mark.parametrize(
    ("proposal_type", "decision", "state"),
    [("cash", "APPROVE", "APPROVED"), ("derivative", "REJECT", "REJECTED")],
)
def test_telegram_decision_retry_accepts_only_same_persisted_decision(
    isolated_state_db, monkeypatch, proposal_type, decision, state
):
    if proposal_type == "cash":
        monkeypatch.setattr(
            bot, "decide_trade_proposal",
            lambda *args, **kwargs: (_ for _ in ()).throw(RuntimeError("already decided")),
        )
        monkeypatch.setattr(
            bot, "list_trade_proposals",
            lambda **kwargs: [{"proposal_id": "p" * 64, "state": state}],
        )
    else:
        monkeypatch.setattr(
            bot, "decide_derivative_trade_proposal",
            lambda *args, **kwargs: (_ for _ in ()).throw(RuntimeError("already decided")),
        )
        monkeypatch.setattr(
            bot, "list_derivative_trade_proposals",
            lambda **kwargs: [{"proposal_id": "p" * 64, "state": state}],
        )

    result = bot._record_telegram_decision(proposal_type, "p" * 64, decision)
    assert result["state"] == state
    assert result["idempotent"] is True


def test_telegram_decision_retry_does_not_accept_opposite_persisted_decision(
    isolated_state_db, monkeypatch
):
    monkeypatch.setattr(
        bot, "decide_trade_proposal",
        lambda *args, **kwargs: (_ for _ in ()).throw(RuntimeError("already decided")),
    )
    monkeypatch.setattr(
        bot, "list_trade_proposals",
        lambda **kwargs: [{"proposal_id": "p" * 64, "state": "REJECTED"}],
    )

    with pytest.raises(RuntimeError, match="already decided"):
        bot._record_telegram_decision("cash", "p" * 64, "APPROVE")



def test_notification_delivery_claim_blocks_concurrent_duplicate_and_marks_done(
    isolated_state_db, monkeypatch
):
    now = [1_000_000]
    monkeypatch.setattr(bot.time, "time", lambda: now[0])

    assert bot._claim_notification("cash:123") is True
    assert bot._claim_notification("cash:123") is False

    bot._mark_notification_delivered("cash:123")
    now[0] += 10_000
    assert bot._claim_notification("cash:123") is False


def test_notification_delivery_claim_can_be_recovered_after_lease_expiry(
    isolated_state_db, monkeypatch
):
    now = [1_000_000]
    monkeypatch.setattr(bot.time, "time", lambda: now[0])

    assert bot._claim_notification("derivative:proposal-1", lease_seconds=60) is True
    now[0] += 59
    assert bot._claim_notification("derivative:proposal-1", lease_seconds=60) is False
    now[0] += 1
    assert bot._claim_notification("derivative:proposal-1", lease_seconds=60) is True


def test_notification_delivery_claims_are_independent(isolated_state_db):
    assert bot._claim_notification("cash:1") is True
    assert bot._claim_notification("cash:2") is True
    assert bot._claim_notification("derivative:1") is True
