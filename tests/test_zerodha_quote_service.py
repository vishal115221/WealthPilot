
from datetime import datetime
from zoneinfo import ZoneInfo

import pytest

from data.zerodha_quote_service import fetch_paper_position_quotes


IST = ZoneInfo("Asia/Kolkata")


class FakeKiteClient:
    def __init__(self, response):
        self.response = response
        self.requested_instruments = None

    def quote(self, instruments):
        self.requested_instruments = instruments
        return self.response


@pytest.fixture
def positions():
    return [
        {"symbol": "INFY", "exchange": "NSE"},
        {"symbol": "TCS", "exchange": "NSE"},
    ]


def test_fetches_quotes_in_one_batch(positions):
    now = datetime(2026, 11, 13, 10, 0, tzinfo=IST)
    response = {
        "NSE:INFY": {
            "last_price": 1500,
            "timestamp": "2026-11-13 09:59:30",
            "last_trade_time": "2026-11-13 09:59:25",
        },
        "NSE:TCS": {
            "last_price": 3000,
            "timestamp": "2026-11-13 09:59:30",
            "last_trade_time": "2026-11-13 09:59:25",
        },
    }
    client = FakeKiteClient(response)

    result = fetch_paper_position_quotes(
        client, positions, now=now
    )

    assert client.requested_instruments == ["NSE:INFY", "NSE:TCS"]
    assert result["NSE:INFY"]["last_price"] == 1500
    assert result["NSE:TCS"]["last_price"] == 3000


def test_missing_quote_is_rejected(positions):
    client = FakeKiteClient({})

    with pytest.raises(RuntimeError, match="Quote missing"):
        fetch_paper_position_quotes(
            client,
            positions,
            now=datetime(2026, 11, 13, 10, 0, tzinfo=IST),
        )


def test_stale_quote_is_rejected(positions):
    client = FakeKiteClient({
        "NSE:INFY": {
            "last_price": 1500,
            "timestamp": "2026-11-13 09:50:00",
        },
        "NSE:TCS": {
            "last_price": 3000,
            "timestamp": "2026-11-13 09:59:30",
        },
    })

    with pytest.raises(RuntimeError, match="Stale quote"):
        fetch_paper_position_quotes(
            client,
            positions,
            now=datetime(2026, 11, 13, 10, 0, tzinfo=IST),
        )


def test_invalid_price_is_rejected(positions):
    client = FakeKiteClient({
        "NSE:INFY": {
            "last_price": float("nan"),
            "timestamp": "2026-11-13 09:59:30",
        },
        "NSE:TCS": {
            "last_price": 3000,
            "timestamp": "2026-11-13 09:59:30",
        },
    })

    with pytest.raises(RuntimeError, match="Invalid price"):
        fetch_paper_position_quotes(
            client,
            positions,
            now=datetime(2026, 11, 13, 10, 0, tzinfo=IST),
        )

from datetime import datetime
from zoneinfo import ZoneInfo

import pytest

from data.zerodha_quote_service import fetch_paper_position_quotes


IST = ZoneInfo("Asia/Kolkata")


class FakeKiteClient:
    def __init__(self, response):
        self.response = response
        self.requested_instruments = None

    def quote(self, instruments):
        self.requested_instruments = instruments
        return self.response


@pytest.fixture
def positions():
    return [
        {"symbol": "INFY", "exchange": "NSE"},
        {"symbol": "TCS", "exchange": "NSE"},
    ]


def test_fetches_quotes_in_one_batch(positions):
    now = datetime(2026, 11, 13, 10, 0, tzinfo=IST)
    response = {
        "NSE:INFY": {
            "last_price": 1500,
            "timestamp": "2026-11-13 09:59:30",
            "last_trade_time": "2026-11-13 09:59:25",
        },
        "NSE:TCS": {
            "last_price": 3000,
            "timestamp": "2026-11-13 09:59:30",
            "last_trade_time": "2026-11-13 09:59:25",
        },
    }
    client = FakeKiteClient(response)

    result = fetch_paper_position_quotes(
        client, positions, now=now
    )

    assert client.requested_instruments == ["NSE:INFY", "NSE:TCS"]
    assert result["NSE:INFY"]["last_price"] == 1500
    assert result["NSE:TCS"]["last_price"] == 3000


def test_missing_quote_is_rejected(positions):
    client = FakeKiteClient({})

    with pytest.raises(RuntimeError, match="Quote missing"):
        fetch_paper_position_quotes(
            client,
            positions,
            now=datetime(2026, 11, 13, 10, 0, tzinfo=IST),
        )


def test_stale_quote_is_rejected(positions):
    client = FakeKiteClient({
        "NSE:INFY": {
            "last_price": 1500,
            "timestamp": "2026-11-13 09:50:00",
        },
        "NSE:TCS": {
            "last_price": 3000,
            "timestamp": "2026-11-13 09:59:30",
        },
    })

    with pytest.raises(RuntimeError, match="Stale quote"):
        fetch_paper_position_quotes(
            client,
            positions,
            now=datetime(2026, 11, 13, 10, 0, tzinfo=IST),
        )


def test_invalid_price_is_rejected(positions):
    client = FakeKiteClient({
        "NSE:INFY": {
            "last_price": float("nan"),
            "timestamp": "2026-11-13 09:59:30",
        },
        "NSE:TCS": {
            "last_price": 3000,
            "timestamp": "2026-11-13 09:59:30",
        },
    })

    with pytest.raises(RuntimeError, match="Invalid price"):
        fetch_paper_position_quotes(
            client,
            positions,
            now=datetime(2026, 11, 13, 10, 0, tzinfo=IST),
        )
