from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from data.zerodha_trailing_atr import build_paper_position_atrs
from instruments import AssetClass, Instrument, InstrumentStore, InstrumentType, Market


IST = ZoneInfo("Asia/Kolkata")


class FakeKite:
    def __init__(self, candles):
        self.candles = candles
        self.request = None

    def historical_data(self, **kwargs):
        self.request = kwargs
        return self.candles


def instrument_store(path):
    store = InstrumentStore(path)
    store.save(Instrument(
        instrument_id="IN-NSE-EQ-INFY",
        symbol="INFY",
        market=Market.INDIA,
        exchange="NSE",
        segment="CASH",
        asset_class=AssetClass.EQUITY,
        instrument_type=InstrumentType.SPOT,
        currency="INR",
        timezone="Asia/Kolkata",
        tick_size="0.05",
        provider_symbol="INFY",
        provider_token="408065",
    ))
    return store


def daily_candles():
    rows = []
    start = datetime(2026, 10, 1, 15, 30, tzinfo=IST)
    for index in range(30):
        close = 100 + index
        rows.append({
            "date": start + timedelta(days=index),
            "open": close - 1,
            "high": close + 2,
            "low": close - 2,
            "close": close,
            "volume": 10000,
        })
    # A forming candle for the current date must be excluded.
    rows.append({
        "date": datetime(2026, 11, 14, 9, 15, tzinfo=IST),
        "open": 130, "high": 135, "low": 129, "close": 134,
        "volume": 5000,
    })
    return rows


def test_swing_atr_uses_completed_zerodha_daily_candles_only(tmp_path):
    store = instrument_store(tmp_path / "instruments.db")
    client = FakeKite(daily_candles())
    result = build_paper_position_atrs(
        client,
        [{"symbol": "INFY", "exchange": "NSE", "strategy": "SWING"}],
        instrument_store=store,
        now=datetime(2026, 11, 14, 10, 0, tzinfo=IST),
    )

    assert client.request["interval"] == "day"
    assert client.request["instrument_token"] == 408065
    assert result["atr_by_instrument"]["NSE:INFY"] > 0
    assert result["skipped"] == []


def test_missing_or_ambiguous_instrument_token_is_skipped(tmp_path):
    store = InstrumentStore(tmp_path / "empty.db")
    result = build_paper_position_atrs(
        FakeKite([]),
        [{"symbol": "INFY", "exchange": "NSE", "strategy": "SWING"}],
        instrument_store=store,
        now=datetime(2026, 11, 14, 10, 0, tzinfo=IST),
    )

    assert result["atr_by_instrument"] == {}
    assert result["skipped"][0]["reason"] == "INSTRUMENT_TOKEN_MISSING_OR_AMBIGUOUS"
