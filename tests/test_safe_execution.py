
from datetime import datetime
from zoneinfo import ZoneInfo

import pytest

from paper_trading.ledger import initialize_ledger, get_account, _connect
from paper_trading.execution import get_paper_positions
from paper_trading.daily_pnl_tracker import capture_opening_baseline
from paper_trading.safe_execution import execute_approved_paper_order
from config.capabilities import set_capability_enabled, CapabilityDisabledError


IST = ZoneInfo("Asia/Kolkata")


@pytest.fixture(autouse=True)
def manual_runtime_mode(monkeypatch):
    import paper_trading.safe_execution as safe_execution

    monkeypatch.setattr(
        safe_execution, "get_operating_mode", lambda **kwargs: "MANUAL"
    )

TEST_BASELINE_TIME = datetime(
    2026, 11, 13, 9, 15, 30, tzinfo=IST
)

TEST_NOW = datetime(
    2026, 11, 13, 9, 16, 30, tzinfo=IST
)


class FakeKiteClient:
    """Fake read-only quote client for isolated tests."""

    def quote(self, instruments):
        return {
            instrument: {
                "last_price": 100,
                "timestamp": "2026-11-13 09:16:20",
            }
            for instrument in instruments
        }


@pytest.fixture
def paper_db(tmp_path):
    db_path = tmp_path / "safe_execution.db"

    initialize_ledger(50_000, db_path=db_path)

    # Capture today's opening baseline before attempting trades.
    capture_opening_baseline(
        FakeKiteClient(),
        now=TEST_BASELINE_TIME,
        db_path=db_path,
    )

    return db_path


def execute_order(
    db_path,
    symbol="INFY",
    quantity=10,
    entry_price=100,
    stop_price=95,
    capability_db_path=None,
    strategy="UNATTRIBUTED",
    quote_client=None,
):
    """Common helper using the fake quote client."""

    return execute_approved_paper_order(
        symbol=symbol,
        exchange="NSE",
        quantity=quantity,
        entry_price=entry_price,
        stop_price=stop_price,
        quote_client=quote_client or FakeKiteClient(),
        fee_rate=0,
        db_path=db_path,
        now=TEST_NOW,
        capability_db_path=capability_db_path,
        strategy=strategy,
        explicit_user_action=True,
    )


def test_approved_order_executes(paper_db):
    result = execute_order(
        paper_db,
        quantity=50,
    )

    assert result["status"] == "FILLED"
    assert result["quantity"] == 50
    assert result["risk_check"]["approved"] is True
    assert result["daily_pnl_snapshot"]["daily_pnl"] == 0

    account = get_account(paper_db)
    assert account["available_cash"] == 45_000


def test_excessive_quantity_is_rejected(paper_db):
    with pytest.raises(ValueError, match="exceeds risk limit"):
        execute_order(
            paper_db,
            quantity=51,
        )

    assert get_account(paper_db)["available_cash"] == 50_000
    assert get_paper_positions(paper_db) == []


def test_daily_loss_limit_rejects_order(paper_db):
    # Artificially set opening equity ₹500 above current equity.
    # This simulates the account reaching its 1% daily loss limit.
    with _connect(paper_db) as connection:
        connection.execute("""
            UPDATE paper_daily_pnl
            SET opening_equity_paise = 5050000
            WHERE trading_day = '2026-11-13'
        """)

    with pytest.raises(ValueError, match="daily loss limit"):
        execute_order(
            paper_db,
            quantity=10,
        )

    assert get_paper_positions(paper_db) == []
    assert get_account(paper_db)["available_cash"] == 50_000


def test_fourth_open_position_is_rejected(paper_db):
    for symbol in ("INFY", "TCS", "RELIANCE"):
        execute_order(
            paper_db,
            symbol=symbol,
            quantity=1,
        )

    with pytest.raises(ValueError, match="Maximum concurrent"):
        execute_order(
            paper_db,
            symbol="HDFCBANK",
            quantity=1,
        )

    assert len(get_paper_positions(paper_db)) == 3


def test_adding_to_existing_position_is_allowed(paper_db):
    for symbol in ("INFY", "TCS", "RELIANCE"):
        execute_order(
            paper_db,
            symbol=symbol,
            quantity=10,
        )

    result = execute_order(
        paper_db,
        symbol="INFY",
        quantity=5,
    )

    assert result["status"] == "FILLED"
    assert len(get_paper_positions(paper_db)) == 3


def test_uninitialized_account_is_rejected(tmp_path):
    db_path = tmp_path / "empty.db"

    with pytest.raises(RuntimeError, match="not initialized"):
        execute_order(
            db_path,
            quantity=1,
        )


def test_missing_opening_baseline_rejects_order(tmp_path):
    db_path = tmp_path / "no_baseline.db"
    initialize_ledger(50_000, db_path=db_path)

    with pytest.raises(RuntimeError, match="baseline is unavailable"):
        execute_order(
            db_path,
            quantity=1,
        )

    assert get_paper_positions(db_path) == []


def test_daily_pnl_cannot_be_overridden_by_caller(paper_db):
    with pytest.raises(TypeError, match="daily_pnl"):
        execute_approved_paper_order(
            explicit_user_action=True,
            symbol="INFY",
            exchange="NSE",
            quantity=1,
            entry_price=100,
            stop_price=95,
            quote_client=FakeKiteClient(),
            daily_pnl=0,
            db_path=paper_db,
            now=TEST_NOW,
        )

    assert get_paper_positions(paper_db) == []


class StaleQuoteClient:
    def quote(self, instruments):
        return {
            instrument: {
                "last_price": 100,
                "timestamp": "2026-11-13 09:00:00",
            }
            for instrument in instruments
        }


class MissingQuoteClient:
    def quote(self, instruments):
        return {}


def test_entry_price_deviation_from_fresh_quote_is_rejected(paper_db):
    with pytest.raises(ValueError, match="deviates from the fresh market quote"):
        execute_approved_paper_order(
            explicit_user_action=True,
            symbol="INFY",
            exchange="NSE",
            quantity=10,
            entry_price=102,
            stop_price=95,
            quote_client=FakeKiteClient(),
            fee_rate=0,
            db_path=paper_db,
            now=TEST_NOW,
        )

    assert get_paper_positions(paper_db) == []
    assert get_account(paper_db)["available_cash"] == 50_000


def test_stale_order_quote_is_rejected(paper_db):
    with pytest.raises(RuntimeError, match="Stale quote"):
        execute_approved_paper_order(
            explicit_user_action=True,
            symbol="INFY",
            exchange="NSE",
            quantity=10,
            entry_price=100,
            stop_price=95,
            quote_client=StaleQuoteClient(),
            fee_rate=0,
            db_path=paper_db,
            now=TEST_NOW,
        )

    assert get_paper_positions(paper_db) == []


def test_missing_order_quote_is_rejected(paper_db):
    with pytest.raises(RuntimeError, match="Quote missing"):
        execute_approved_paper_order(
            explicit_user_action=True,
            symbol="INFY",
            exchange="NSE",
            quantity=10,
            entry_price=100,
            stop_price=95,
            quote_client=MissingQuoteClient(),
            fee_rate=0,
            db_path=paper_db,
            now=TEST_NOW,
        )

    assert get_paper_positions(paper_db) == []


def test_entry_quote_tolerance_cannot_exceed_five_percent(paper_db):
    with pytest.raises(ValueError, match="between 0% and 5%"):
        execute_approved_paper_order(
            explicit_user_action=True,
            symbol="INFY",
            exchange="NSE",
            quantity=10,
            entry_price=100,
            stop_price=95,
            quote_client=FakeKiteClient(),
            fee_rate=0,
            db_path=paper_db,
            now=TEST_NOW,
            max_entry_deviation_fraction=0.10,
        )

    assert get_paper_positions(paper_db) == []



def test_safe_execution_persists_position_stop_loss(paper_db):
    result = execute_order(paper_db, quantity=10)
    position = get_paper_positions(paper_db)[0]

    assert result["stop_price"] == 95
    assert position["stop_price"] == 95


def test_emergency_kill_switch_blocks_new_safe_buy(paper_db):
    from paper_trading.ledger import set_paper_kill_switch

    set_paper_kill_switch(True, "Emergency pause", paper_db)

    with pytest.raises(RuntimeError, match="emergency kill switch"):
        execute_order(paper_db, quantity=1)

    assert get_paper_positions(paper_db) == []
    assert get_account(paper_db)["available_cash"] == 50_000


def test_legacy_position_without_stop_blocks_add_until_configured(paper_db):
    from paper_trading.execution import _execute_paper_order
    from paper_trading.ledger import set_position_stop_loss

    _execute_paper_order(
        "INFY", "NSE", "BUY", 2, 100,
        fee_rate=0, db_path=paper_db,
    )

    with pytest.raises(RuntimeError, match="no saved stop-loss"):
        execute_order(paper_db, quantity=1)

    set_position_stop_loss("INFY", "NSE", 95, paper_db)
    result = execute_order(paper_db, quantity=1)
    assert result["status"] == "FILLED"



def test_disabled_paper_capability_blocks_order_before_quote_or_ledger_change(paper_db, tmp_path):
    capability_db = tmp_path / "capabilities.db"
    set_capability_enabled("trading.paper", False, db_path=capability_db)

    with pytest.raises(CapabilityDisabledError, match="disabled"):
        execute_order(paper_db, quantity=1, capability_db_path=capability_db)

    assert get_paper_positions(paper_db) == []
    assert get_account(paper_db)["available_cash"] == 50_000



def test_disabled_intraday_strategy_blocks_safe_buy_before_quote_request(
    paper_db, tmp_path
):
    capability_db = tmp_path / "capabilities.db"
    set_capability_enabled("strategy.intraday", False, db_path=capability_db)

    class CountingQuoteClient(FakeKiteClient):
        def __init__(self):
            self.calls = 0

        def quote(self, instruments):
            self.calls += 1
            return super().quote(instruments)

    quote_client = CountingQuoteClient()
    with pytest.raises(CapabilityDisabledError, match="disabled"):
        execute_order(
            paper_db,
            quantity=10,
            capability_db_path=capability_db,
            strategy="INTRADAY",
            quote_client=quote_client,
        )

    assert quote_client.calls == 0
    assert get_paper_positions(paper_db) == []
    assert get_account(paper_db)["available_cash"] == 50_000

def test_cash_entry_requires_explicit_user_action(paper_db):
    from trading_modes.operating_policy import OperatingModeError

    with pytest.raises(OperatingModeError, match="explicit user action"):
        execute_approved_paper_order(
            symbol="INFY",
            exchange="NSE",
            quantity=1,
            entry_price=100,
            stop_price=95,
            quote_client=FakeKiteClient(),
            fee_rate=0,
            db_path=paper_db,
            now=TEST_NOW,
        )

    assert get_paper_positions(paper_db) == []
    assert get_account(paper_db)["available_cash"] == 50_000


@pytest.mark.parametrize("mode", ["SEMI_AUTOMATED", "FULLY_AUTOMATED"])
def test_non_manual_modes_block_manual_cash_entry_even_after_confirmation(
    paper_db, monkeypatch, mode
):
    from types import SimpleNamespace
    import paper_trading.safe_execution as safe_execution

    monkeypatch.setattr(
        safe_execution, "settings",
        SimpleNamespace(operating_mode=mode),
    )
    monkeypatch.setattr(
        safe_execution, "get_operating_mode", lambda **kwargs: mode
    )

    class CountingQuoteClient(FakeKiteClient):
        def __init__(self):
            self.calls = 0

        def quote(self, instruments):
            self.calls += 1
            return super().quote(instruments)

    quote_client = CountingQuoteClient()
    with pytest.raises(RuntimeError, match=mode):
        safe_execution.execute_approved_paper_order(
            symbol="INFY",
            exchange="NSE",
            quantity=1,
            entry_price=100,
            stop_price=95,
            quote_client=quote_client,
            fee_rate=0,
            db_path=paper_db,
            now=TEST_NOW,
            explicit_user_action=True,
        )

    assert quote_client.calls == 0
    assert get_paper_positions(paper_db) == []
    assert get_account(paper_db)["available_cash"] == 50_000
def test_cash_entry_counts_open_derivative_positions_in_shared_limit(paper_db):
    from datetime import date
    from paper_trading.derivative_ledger import (
        initialize_derivative_ledger,
        record_derivative_position,
    )
    from paper_trading.instrument_models import PaperInstrument

    initialize_derivative_ledger(db_path=paper_db)
    for index in range(3):
        instrument = PaperInstrument(
            f"NIFTY26DEC{25000 + index * 100}CE", "NFO", "OPTION", "OPTIONS",
            lot_size=65, underlying="NIFTY", expiry=date(2026, 12, 31),
            strike=25000 + index * 100, option_right="CALL",
        )
        record_derivative_position(
            instrument, lots=1, average_price=10, db_path=paper_db,
        )

    with pytest.raises(ValueError, match="Maximum concurrent positions"):
        execute_order(paper_db, symbol="INFY", quantity=1)

    assert get_account(paper_db)["available_cash"] == 50_000
