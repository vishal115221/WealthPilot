from datetime import date, datetime, timezone, timedelta

import pytest

from config.capabilities import CapabilityNotReadyError, require_capabilities as real_require_capabilities
from paper_trading.derivative_execution import execute_derivative_paper_order
from paper_trading.derivative_ledger import get_derivative_account, initialize_derivative_ledger, get_derivative_positions
from paper_trading.instrument_models import PaperInstrument


NOW = datetime(2026, 11, 23, 10, 0, tzinfo=timezone.utc)


@pytest.fixture(autouse=True)
def allow_engine_unit_tests(monkeypatch):
    # Isolate accounting tests from the intentionally PLANNED F&O capabilities.
    monkeypatch.setattr(
        "paper_trading.derivative_execution.require_capabilities",
        lambda *args, **kwargs: None,
    )
    # Accounting tests exercise direct manual paper fills in isolation.
    # Tests for SEMI_AUTOMATED explicitly override this boundary below.
    monkeypatch.setattr(
        "paper_trading.derivative_execution.get_operating_mode",
        lambda **kwargs: "MANUAL",
    )


def future():
    return PaperInstrument(
        "NIFTY26DEC", "NFO", "FUTURE", "FUTURES",
        lot_size=65, underlying="NIFTY", expiry=date(2026, 12, 31),
    )


def option():
    return PaperInstrument(
        "NIFTY26DEC25000CE", "NFO", "OPTION", "OPTIONS",
        lot_size=65, underlying="NIFTY", expiry=date(2026, 12, 31),
        strike=25000, option_right="CALL",
    )


def quote(bid="99.95", ask="100.00", timestamp=None):
    return {
        "bid": bid, "ask": ask,
        "timestamp": (timestamp or NOW).isoformat(),
    }


def setup_db(tmp_path, capital=500000):
    db = tmp_path / "derivative_execution.db"
    initialize_derivative_ledger(capital, db)
    return db


def test_long_option_buy_debits_premium_and_sell_realizes_net_pnl(tmp_path):
    db = setup_db(tmp_path)
    buy = execute_derivative_paper_order(
        option(), side="BUY", lots=1, quote=quote(), now=NOW, stop_price=90,
        fee_rate=0.001, db_path=db, strategy_version="opt-v1",
    )
    after_buy = get_derivative_account(db)
    assert buy["fill_source"] == "ASK"
    assert after_buy["available_cash"] == 493500.0 - 6.5
    assert get_derivative_positions(db)[0]["target_price_paise"] is None
    sell_quote = quote(bid="110.00", ask="110.05")
    sell = execute_derivative_paper_order(
        option(), side="SELL", lots=1, quote=sell_quote, now=NOW,
        fee_rate=0.001, db_path=db, strategy_version="opt-v1",
    )
    assert sell["fill_source"] == "BID"
    assert sell["realized_pnl"] > 0
    assert get_derivative_positions(db) == []


def test_long_option_target_is_persisted_and_migrates_existing_ledger(tmp_path):
    import sqlite3

    db = setup_db(tmp_path)
    with sqlite3.connect(db) as connection:
        connection.execute(
            "ALTER TABLE paper_derivative_positions DROP COLUMN target_price_paise"
        )
    execute_derivative_paper_order(
        option(), side="BUY", lots=1, quote=quote(), now=NOW,
        stop_price=90, target_price=120, fee_rate=0, db_path=db,
    )
    position = get_derivative_positions(db)[0]
    assert position["stop_price_paise"] == 9000
    assert position["target_price_paise"] == 12000


def test_long_option_target_must_exceed_fill_and_stop_must_be_below_fill(tmp_path):
    db = setup_db(tmp_path)

    # A target equal to the simulated ASK fill is invalid.
    with pytest.raises(ValueError, match="above the simulated entry fill"):
        execute_derivative_paper_order(
            option(), side="BUY", lots=1, quote=quote(), now=NOW,
            stop_price=90, target_price=100, fee_rate=0, db_path=db,
        )

    # A protective stop at/above entry is independently invalid.
    with pytest.raises(ValueError, match="Protective stop must be below the simulated long entry fill"):
        execute_derivative_paper_order(
            option(), side="BUY", lots=1, quote=quote(), now=NOW,
            stop_price=105, target_price=110, fee_rate=0, db_path=db,
        )

    # With a valid long position, stop < entry < target; therefore the
    # target<=stop condition is mathematically unreachable. The production
    # check remains as defensive validation.


def test_future_buy_reserves_margin_and_sell_releases_margin_plus_pnl(tmp_path):
    db = setup_db(tmp_path)
    buy = execute_derivative_paper_order(
        future(), side="BUY", lots=1, quote=quote("24999.95", "25000.00"),
        now=NOW, stop_price=24950, futures_margin_per_lot=50000, fee_rate=0, db_path=db,
        strategy_version="fut-v1",
    )
    account = get_derivative_account(db)
    assert account["available_cash"] == 450000
    assert account["reserved_margin"] == 50000
    sell = execute_derivative_paper_order(
        future(), side="SELL", lots=1,
        quote=quote("25100.00", "25100.05"), now=NOW,
        fee_rate=0, db_path=db, strategy_version="fut-v1",
    )
    account = get_derivative_account(db)
    assert sell["realized_pnl"] == 6500
    assert account["available_cash"] == 506500
    assert account["reserved_margin"] == 0
    assert account["realized_pnl"] == 6500


def test_future_buy_requires_explicit_margin_estimate(tmp_path):
    db = setup_db(tmp_path)
    with pytest.raises(ValueError, match="explicit estimated margin"):
        execute_derivative_paper_order(
            future(), side="BUY", lots=1, quote=quote("24999.95", "25000"),
            now=NOW, db_path=db,
        )
    assert get_derivative_account(db)["available_cash"] == 500000


def test_insufficient_funds_roll_back_without_order(tmp_path):
    db = setup_db(tmp_path, capital=1000)
    with pytest.raises(ValueError, match="Insufficient shared Paper cash"):
        execute_derivative_paper_order(
            option(), side="BUY", lots=1, quote=quote(), now=NOW, stop_price=90,
            fee_rate=0, db_path=db,
        )
    assert get_derivative_account(db)["available_cash"] == 1000
    assert get_derivative_positions(db) == []


def test_short_option_and_short_future_are_rejected(tmp_path):
    db = setup_db(tmp_path)
    with pytest.raises(ValueError, match="No open long"):
        execute_derivative_paper_order(
            option(), side="SELL", lots=1, quote=quote(), now=NOW, db_path=db,
        )
    with pytest.raises(ValueError, match="No open long"):
        execute_derivative_paper_order(
            future(), side="SELL", lots=1,
            quote=quote("24999.95", "25000"), now=NOW,
            db_path=db,
        )


def test_stale_quote_rejected_before_account_mutation(tmp_path):
    db = setup_db(tmp_path)
    stale = quote(timestamp=NOW - timedelta(seconds=30))
    with pytest.raises(ValueError, match="stale"):
        execute_derivative_paper_order(
            option(), side="BUY", lots=1, quote=stale, now=NOW, db_path=db,
        )
    assert get_derivative_account(db)["available_cash"] == 500000


def test_wide_spread_and_invalid_quote_rejected(tmp_path):
    db = setup_db(tmp_path)
    with pytest.raises(ValueError, match="spread"):
        execute_derivative_paper_order(
            option(), side="BUY", lots=1, quote=quote("95", "105"),
            now=NOW, db_path=db,
        )
    with pytest.raises(ValueError, match="ask cannot be below bid"):
        execute_derivative_paper_order(
            option(), side="BUY", lots=1, quote=quote("101", "100"),
            now=NOW, db_path=db,
        )


def test_fractional_lots_and_expired_contract_rejected(tmp_path):
    db = setup_db(tmp_path)
    with pytest.raises(ValueError, match="positive integer"):
        execute_derivative_paper_order(
            option(), side="BUY", lots=1.5, quote=quote(), now=NOW, db_path=db,
        )
    expired = PaperInstrument(
        "NIFTY26NOV", "NFO", "FUTURE", "FUTURES",
        lot_size=65, underlying="NIFTY", expiry=date(2026, 11, 20),
    )
    with pytest.raises(ValueError, match="Expired"):
        execute_derivative_paper_order(
            expired, side="BUY", lots=1,
            quote=quote("24999.95", "25000"), now=NOW, db_path=db,
            futures_margin_per_lot=50000,
        )

def test_nfo_expiry_uses_ist_calendar_date_not_utc_date(tmp_path):
    from datetime import datetime, timezone

    db = setup_db(tmp_path)
    # 19:00 UTC on Nov 23 is 00:30 IST on Nov 24. A Nov 23
    # expiry is already past according to the NSE/NFO exchange calendar.
    exchange_expired = PaperInstrument(
        "NIFTY26NOV23000CE", "NFO", "OPTION", "OPTIONS",
        lot_size=65, underlying="NIFTY", expiry=date(2026, 11, 23),
        strike=23000, option_right="CALL",
    )
    boundary_now = datetime(2026, 11, 23, 19, 0, tzinfo=timezone.utc)
    boundary_quote = {
        "bid": "99.95", "ask": "100.00",
        "timestamp": boundary_now.isoformat(),
    }
    with pytest.raises(ValueError, match="Expired derivative contracts"):
        execute_derivative_paper_order(
            exchange_expired, side="BUY", lots=1,
            quote=boundary_quote, now=boundary_now,
            stop_price=90, fee_rate=0, db_path=db,
        )
    assert get_derivative_account(db)["available_cash"] == 500000
    assert get_derivative_positions(db) == []


def test_orders_and_trades_are_audited(tmp_path):
    db = setup_db(tmp_path)
    execute_derivative_paper_order(
        option(), side="BUY", lots=1, quote=quote(), now=NOW, stop_price=90,
        fee_rate=0, db_path=db,
    )
    import sqlite3
    with sqlite3.connect(db) as connection:
        orders = connection.execute("SELECT COUNT(*) FROM paper_derivative_orders").fetchone()[0]
        trades = connection.execute("SELECT COUNT(*) FROM paper_derivative_trades").fetchone()[0]
    assert orders == trades == 1



def test_options_paper_capability_is_ready_while_futures_remain_locked(tmp_path, monkeypatch):
    from paper_trading import derivative_execution
    db = setup_db(tmp_path)
    capability_db = tmp_path / "capabilities.db"
    monkeypatch.setattr(
        derivative_execution, "require_capabilities", real_require_capabilities
    )

    result = execute_derivative_paper_order(
        option(), side="BUY", lots=1, quote=quote(), now=NOW, stop_price=90,
        fee_rate=0, db_path=db, capability_db_path=capability_db,
    )
    assert result["status"] == "FILLED"
    assert get_derivative_account(db)["available_cash"] == 493500
    assert len(get_derivative_positions(db)) == 1

    future_db = tmp_path / "futures.db"
    initialize_derivative_ledger(500000, future_db)
    with pytest.raises(CapabilityNotReadyError, match="PAPER_READY"):
        execute_derivative_paper_order(
            future(), side="BUY", lots=1,
            quote=quote("24999.95", "25000.00"), now=NOW,
            stop_price=24950, futures_margin_per_lot=50000,
            db_path=future_db, capability_db_path=capability_db,
        )
    assert get_derivative_account(future_db)["available_cash"] == 500000
    assert get_derivative_positions(future_db) == []


def test_futures_entry_fee_is_debited_in_addition_to_reserved_margin(tmp_path):
    db = setup_db(tmp_path)
    execute_derivative_paper_order(
        future(), side="BUY", lots=1,
        quote=quote("24999.95", "25000.00"), now=NOW, stop_price=24950,
        futures_margin_per_lot=50000, fee_rate=0.001, db_path=db,
    )
    account = get_derivative_account(db)
    assert account["reserved_margin"] == 50000
    assert account["available_cash"] == 448375.0



def test_snapshot_only_position_cannot_be_closed_or_merged(tmp_path):
    from paper_trading.derivative_ledger import record_derivative_position
    db = setup_db(tmp_path)
    record_derivative_position(
        option(), lots=1, average_price=100, db_path=db
    )
    with pytest.raises(ValueError, match="Snapshot-only"):
        execute_derivative_paper_order(
            option(), side="SELL", lots=1, quote=quote(), now=NOW, db_path=db,
        )
    with pytest.raises(ValueError, match="Snapshot-only"):
        execute_derivative_paper_order(
            option(), side="BUY", lots=1, quote=quote(), now=NOW, stop_price=90, db_path=db,
        )



def test_derivative_kill_switch_blocks_buys_but_allows_risk_reducing_sell(tmp_path):
    from paper_trading.derivative_ledger import set_derivative_kill_switch
    db = setup_db(tmp_path)
    execute_derivative_paper_order(
        option(), side="BUY", lots=1, quote=quote(), now=NOW,
        stop_price=90, fee_rate=0, db_path=db,
    )
    set_derivative_kill_switch(True, "daily loss limit", db)
    with pytest.raises(ValueError, match="entries are halted"):
        execute_derivative_paper_order(
            option(), side="BUY", lots=1, quote=quote(), now=NOW,
            stop_price=90, fee_rate=0, db_path=db,
        )
    close = execute_derivative_paper_order(
        option(), side="SELL", lots=1,
        quote=quote("101.00", "101.05"), now=NOW,
        fee_rate=0, db_path=db,
    )
    assert close["status"] == "FILLED"
    assert get_derivative_positions(db) == []


def test_derivative_entry_requires_stop_and_enforces_risk_cap(tmp_path):
    db = setup_db(tmp_path)
    with pytest.raises(ValueError, match="protective stop"):
        execute_derivative_paper_order(
            option(), side="BUY", lots=1, quote=quote(), now=NOW, db_path=db,
        )
    with pytest.raises(ValueError, match="risk limit"):
        execute_derivative_paper_order(
            option(), side="BUY", lots=1, quote=quote(), now=NOW,
            stop_price=1, fee_rate=0, db_path=db,
        )
    assert get_derivative_account(db)["available_cash"] == 500000
    assert get_derivative_positions(db) == []


def test_derivative_concurrent_position_cap_is_enforced(tmp_path):
    from paper_trading.derivative_ledger import configure_derivative_risk_limits
    db = setup_db(tmp_path)
    configure_derivative_risk_limits(max_open_positions=1, db_path=db)
    execute_derivative_paper_order(
        option(), side="BUY", lots=1, quote=quote(), now=NOW,
        stop_price=90, fee_rate=0, db_path=db,
    )
    second = PaperInstrument(
        "NIFTY26DEC25000PE", "NFO", "OPTION", "OPTIONS",
        lot_size=65, underlying="NIFTY", expiry=date(2026, 12, 31),
        strike=25000, option_right="PUT",
    )
    with pytest.raises(ValueError, match="Maximum concurrent"):
        execute_derivative_paper_order(
            second, side="BUY", lots=1, quote=quote(), now=NOW,
            stop_price=90, fee_rate=0, db_path=db,
        )



def test_manual_entry_is_blocked_when_runtime_mode_is_semi_automated(tmp_path, monkeypatch):
    from paper_trading import derivative_execution
    from trading_modes.operating_policy import OperatingModeError

    db = setup_db(tmp_path)
    monkeypatch.setattr(
        derivative_execution, "get_operating_mode",
        lambda **kwargs: "SEMI_AUTOMATED",
    )
    with pytest.raises(OperatingModeError, match="SEMI_AUTOMATED"):
        execute_derivative_paper_order(
            option(), side="BUY", lots=1, quote=quote(), now=NOW,
            stop_price=90, fee_rate=0, db_path=db,
        )
    assert get_derivative_account(db)["available_cash"] == 500000
    assert get_derivative_positions(db) == []


def test_risk_reducing_sell_is_not_blocked_by_semi_automated_mode(tmp_path, monkeypatch):
    from paper_trading import derivative_execution

    db = setup_db(tmp_path)
    execute_derivative_paper_order(
        option(), side="BUY", lots=1, quote=quote(), now=NOW,
        stop_price=90, fee_rate=0, db_path=db,
    )
    monkeypatch.setattr(
        derivative_execution, "get_operating_mode",
        lambda **kwargs: "SEMI_AUTOMATED",
    )
    result = execute_derivative_paper_order(
        option(), side="SELL", lots=1, quote=quote("101.00", "101.05"),
        now=NOW, fee_rate=0, db_path=db,
    )
    assert result["status"] == "FILLED"
    assert get_derivative_positions(db) == []


def test_caller_cannot_claim_approval_path_without_trusted_workflow(tmp_path, monkeypatch):
    from paper_trading import derivative_execution
    from trading_modes.operating_policy import EntryPath, OperatingModeError

    db = setup_db(tmp_path)
    monkeypatch.setattr(
        derivative_execution, "get_operating_mode",
        lambda **kwargs: "SEMI_AUTOMATED",
    )
    with pytest.raises(OperatingModeError, match="trusted approval"):
        execute_derivative_paper_order(
            option(), side="BUY", lots=1, quote=quote(), now=NOW,
            stop_price=90, fee_rate=0, db_path=db,
            entry_path=EntryPath.APPROVAL,
        )
    assert get_derivative_account(db)["available_cash"] == 500000
    assert get_derivative_positions(db) == []


def test_derivative_kill_switch_is_rechecked_inside_fill_transaction(tmp_path, monkeypatch):
    from paper_trading import derivative_execution
    from paper_trading.derivative_ledger import (
        get_derivative_kill_switch as real_get_kill_switch,
        set_derivative_kill_switch,
    )

    db = setup_db(tmp_path)
    # Simulate the risk worker enabling the halt after the optimistic
    # pre-transaction read but before the execution transaction begins.
    def flip_after_initial_read(path):
        snapshot = real_get_kill_switch(path)
        set_derivative_kill_switch(True, "concurrent portfolio risk halt", path)
        return snapshot

    monkeypatch.setattr(
        derivative_execution, "get_derivative_kill_switch",
        flip_after_initial_read,
    )
    with pytest.raises(ValueError, match="concurrent portfolio risk halt"):
        execute_derivative_paper_order(
            option(), side="BUY", lots=1, quote=quote(), now=NOW,
            stop_price=90, fee_rate=0, db_path=db,
        )

    assert get_derivative_account(db)["available_cash"] == 500000
    assert get_derivative_positions(db) == []
def test_derivative_entry_counts_open_cash_positions_in_shared_limit(tmp_path):
    import sqlite3

    db = setup_db(tmp_path)
    with sqlite3.connect(db) as connection:
        for index, symbol in enumerate(("INFY", "TCS", "RELIANCE")):
            connection.execute(
                """INSERT INTO paper_positions
                   (symbol, exchange, quantity, average_price_paise,
                    stop_price_paise, strategy)
                   VALUES (?, 'NSE', 1, 10000, 9000, 'SWING')""",
                (symbol,),
            )

    with pytest.raises(ValueError, match="Maximum concurrent derivative positions"):
        execute_derivative_paper_order(
            option(), side="BUY", lots=1, quote=quote(), now=NOW,
            stop_price=90, fee_rate=0, db_path=db,
        )
    assert get_derivative_account(db)["available_cash"] == 500000
    assert get_derivative_positions(db) == []
