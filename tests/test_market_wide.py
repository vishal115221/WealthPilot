from types import SimpleNamespace

import pytest

import scanner.market_wide as market_wide_module
from config.capabilities import set_capability_enabled, require_capability as real_require_capability, CapabilityDisabledError

from scanner.market_wide import (
    QUOTE_BATCH_SIZE,
    run_market_wide_intraday_scan,
    screen_nse_cash_universe,
)


def _instrument(symbol, *, active=True, segment="CASH", instrument_type="SPOT", asset_class="EQUITY"):
    return SimpleNamespace(
        symbol=symbol, exchange="NSE", segment=segment, active=active,
        instrument_type=SimpleNamespace(value=instrument_type),
        asset_class=SimpleNamespace(value=asset_class),
        provider_token=f"token-{symbol}",
    )


class FakeQuotes:
    def __init__(self, quotes):
        self.quotes = quotes
        self.calls = []

    def get_quote(self, symbols, *, exchange):
        self.calls.append((list(symbols), exchange))
        return {
            f"{exchange}:{symbol}": quote
            for symbol, quote in self.quotes.items()
            if symbol in symbols
        }


def _quote(price, close, volume):
    return {
        "last_price": price,
        "volume": volume,
        "ohlc": {"close": close},
        "timestamp": "2026-11-20 15:25:00",
    }


def test_market_wide_screen_uses_only_active_nse_cash_equities_and_ranks_turnover():
    instruments = [
        _instrument("RELIANCE"),
        _instrument("TCS"),
        _instrument("INACTIVE", active=False),
        _instrument("NIFTY", segment="INDEX"),
        _instrument("FUT", instrument_type="FUTURE"),
    ]
    provider = FakeQuotes({
        "RELIANCE": _quote(1000, 990, 100_000),
        "TCS": _quote(3000, 2990, 10_000),
    })

    result = screen_nse_cash_universe(instruments, quote_provider=provider)

    assert result["universe_count"] == 2
    assert result["quotes_valid_count"] == 2
    assert result["shortlist"][0]["symbol"] == "RELIANCE"
    assert result["quote_source"] == "Zerodha Kite quote snapshots"
    assert result["research_only"] is True
    assert provider.calls == [(["RELIANCE", "TCS"], "NSE")]


def test_market_wide_screen_batches_large_universe():
    instruments = [_instrument(f"S{i}") for i in range(QUOTE_BATCH_SIZE + 3)]
    provider = FakeQuotes({
        item.symbol: _quote(100, 99, 1000) for item in instruments
    })

    result = screen_nse_cash_universe(instruments, quote_provider=provider)

    assert len(provider.calls) == 2
    assert len(provider.calls[0][0]) == QUOTE_BATCH_SIZE
    assert len(provider.calls[1][0]) == 3
    assert result["quotes_valid_count"] == QUOTE_BATCH_SIZE + 3


def test_market_wide_screen_rejects_empty_universe_and_bad_candidate_limit():
    provider = FakeQuotes({})
    with pytest.raises(ValueError, match="No active NSE"):
        screen_nse_cash_universe([], quote_provider=provider)
    with pytest.raises(ValueError, match="between 1 and"):
        screen_nse_cash_universe([_instrument("A")], quote_provider=provider, max_candidates=26)


def test_market_wide_scan_deep_analyses_only_quote_shortlist(monkeypatch):
    instruments = [_instrument("RELIANCE"), _instrument("TCS")]
    provider = FakeQuotes({
        "RELIANCE": _quote(1000, 990, 100_000),
        "TCS": _quote(3000, 2990, 10_000),
    })
    calls = []

    def fake_scan(symbols):
        calls.append(symbols)
        return [{
            "symbol": "RELIANCE.NS", "rank_score": 8, "overall": "BULLISH_ALIGNMENT",
        }]

    monkeypatch.setattr("scanner.market_wide.scan_intraday_universe", fake_scan)
    result = run_market_wide_intraday_scan(
        instruments, quote_provider=provider, max_candidates=1
    )

    assert calls == [["RELIANCE"]]
    assert result["status"] == "COMPLETED"
    assert result["analysis_results"][0]["quote_last_price"] == 1000
    assert result["analysis_results"][0]["data_source"] == "Zerodha Kite quotes + historical candles"



def test_disabled_intraday_blocks_market_wide_scan_before_provider_use(tmp_path, monkeypatch):
    capability_db = tmp_path / "capabilities.db"
    set_capability_enabled("strategy.intraday", False, db_path=capability_db)
    provider = FakeQuotes({})
    monkeypatch.setattr(
        market_wide_module, "require_capability",
        lambda capability_id: real_require_capability(
            capability_id, db_path=capability_db
        ),
    )

    with pytest.raises(CapabilityDisabledError, match="disabled"):
        run_market_wide_intraday_scan(
            [_instrument("RELIANCE")], quote_provider=provider
        )

    assert provider.calls == []
