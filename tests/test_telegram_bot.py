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
