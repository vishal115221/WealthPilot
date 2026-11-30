from datetime import datetime
from zoneinfo import ZoneInfo

import pytest

from ai_layer.market_leaderboard import (
    fetch_nse_daily_leaderboard,
    format_daily_leaderboard_answer,
    is_daily_leaderboard_question,
)


def test_detects_daily_winner_and_loser_questions():
    assert is_daily_leaderboard_question("which was the the winner stock for today")
    assert is_daily_leaderboard_question("which stock is winner of today")
    assert is_daily_leaderboard_question("Which stock is the winner today?")
    assert is_daily_leaderboard_question("Show me today's top gainers")
    assert is_daily_leaderboard_question("Which was the biggest loser this session?")
    assert is_daily_leaderboard_question("which stock is looser of the day")
    assert is_daily_leaderboard_question("Which are the top 10 losing active stocks today?")
    assert is_daily_leaderboard_question("show today's top decliners")
    assert is_daily_leaderboard_question("Which shares performed best today?")
    assert is_daily_leaderboard_question("Which stocks performed worst today?")
    assert is_daily_leaderboard_question("Which shares are the strongest performers today?")
    assert is_daily_leaderboard_question("Which stocks are the top performers today?")
    assert is_daily_leaderboard_question("Which shares are underperforming today?")
    assert is_daily_leaderboard_question("Which stocks are outperforming today?")
    assert is_daily_leaderboard_question("Show the worst performing shares today")
    # Short follow-up prompts inherit the current-session default.
    assert is_daily_leaderboard_question("give only for top gainers")
    assert is_daily_leaderboard_question("show top gainers")



def test_deterministic_renderer_uses_laggards_for_top_losers():
    data = {
        "status": "COMPLETED",
        "market_date": "2026-11-30",
        "as_of": "2026-11-30T15:30:00+05:30",
        "source": "Zerodha Kite quote snapshots",
        "universe_count": 2000,
        "quoted_count": 2000,
        "coverage_complete": True,
        "excluded_count": 12,
        "leaders": [
            {"symbol": "WINNER", "last_price": 120, "previous_close": 100,
             "change_pct": 20.0, "volume": 10000, "quote_date": "2026-11-30"},
        ],
        "laggards": [
            {"symbol": "LOSER1", "last_price": 80, "previous_close": 100,
             "change_pct": -20.0, "volume": 5000, "quote_date": "2026-11-30"},
            {"symbol": "LOSER2", "last_price": 90, "previous_close": 100,
             "change_pct": -10.0, "volume": 3000, "quote_date": "2026-11-30"},
        ],
        "anomalies_requiring_review": [],
    }

    answer = format_daily_leaderboard_answer(data, "top 10 losers", limit=10)

    assert "Top NSE active-stock losers" in answer
    assert "LOSER1" in answer and "LOSER2" in answer
    assert "WINNER" not in answer
    assert "-20.00%" in answer
    assert "2,000/2,000 eligible symbols quoted" in answer


def test_deterministic_renderer_marks_partial_coverage_provisional():
    data = {
        "status": "PARTIAL",
        "market_date": "2026-11-30",
        "as_of": "2026-11-30T15:30:00+05:30",
        "universe_count": 2000,
        "quoted_count": 1500,
        "coverage_complete": False,
        "laggards": [],
        "leaders": [],
    }

    answer = format_daily_leaderboard_answer(data, "top losers")

    assert "Partial — provisional ranking" in answer
    assert "not a definitive market-wide ranking" in answer



def test_does_not_route_general_stock_questions_to_leaderboard():
    assert not is_daily_leaderboard_question("Explain how RSI works")
    assert not is_daily_leaderboard_question("Find swing trading stocks for next week")


def test_fetches_and_ranks_nse_quote_snapshots(monkeypatch):
    monkeypatch.setattr(
        "ai_layer.market_leaderboard.require_capabilities",
        lambda *args, **kwargs: None,
    )

    class Instrument:
        def __init__(self, symbol):
            self.provider_symbol = symbol
            self.symbol = symbol

    class Store:
        def list_instruments(self, **kwargs):
            return [Instrument("AAA"), Instrument("BBB"), Instrument("CCC")]

    class Provider:
        def get_quotes_batched(self, symbols, **kwargs):
            assert symbols == ["AAA", "BBB", "CCC"]
            return {
                "complete": True,
                "batch_errors": [],
                "quotes": {
                    "NSE:AAA": {"last_price": 110, "change": 10, "ohlc": {"close": 100}, "volume": 1000, "timestamp": "2026-11-30T15:29:00+05:30"},
                    "NSE:BBB": {"last_price": 95, "change": -5, "ohlc": {"close": 100}, "volume": 2000, "timestamp": "2026-11-30T15:29:00+05:30"},
                    "NSE:CCC": {"last_price": 104, "change": 4, "ohlc": {"close": 100}, "volume": 1500, "timestamp": "2026-11-30T15:29:00+05:30"},
                },
            }

    result = fetch_nse_daily_leaderboard(
        instrument_store=Store(),
        provider=Provider(),
        now=datetime(2026, 11, 30, 15, 30, tzinfo=ZoneInfo("Asia/Kolkata")),
    )

    assert result["status"] == "COMPLETED"
    assert result["coverage_complete"] is True
    assert [item["symbol"] for item in result["leaders"]] == ["AAA", "CCC", "BBB"]
    assert result["leaders"][0]["change_pct"] == 10
    assert result["research_only"] is True
    assert result["execution_authority"] is False




def test_leaderboard_excludes_inav_etf_and_rights_entitlement_rows(monkeypatch):
    monkeypatch.setattr(
        "ai_layer.market_leaderboard.require_capabilities",
        lambda *args, **kwargs: None,
    )

    class Instrument:
        def __init__(self, symbol, company_name=None):
            self.provider_symbol = symbol
            self.symbol = symbol
            self.company_name = company_name

    class Store:
        def list_instruments(self, **kwargs):
            return [
                Instrument("INFY", "INFOSYS LIMITED"),
                Instrument("SETFGOINAV", "SETF GOLD"),
                Instrument("NIFTYBEES", "NIPPON INDIA ETF NIFTY 50"),
                Instrument("PRAXIS-RE3-BE", "PRAXIS HOME RETAIL LIMITED"),
                Instrument("815TACA29-N0", "TATA CAPITAL LIMITED NCD"),
            ]

    class Provider:
        def get_quotes_batched(self, symbols, **kwargs):
            assert symbols == ["INFY"]
            return {
                "complete": True,
                "batch_errors": [],
                "quotes": {
                    "NSE:INFY": {
                        "last_price": 110, "ohlc": {"close": 100},
                        "volume": 1000, "timestamp": "2026-11-30T15:29:00+05:30",
                    },
                },
            }

    result = fetch_nse_daily_leaderboard(
        instrument_store=Store(),
        provider=Provider(),
        now=datetime(2026, 11, 30, 15, 30, tzinfo=ZoneInfo("Asia/Kolkata")),
    )

    assert [row["symbol"] for row in result["leaders"]] == ["INFY"]
    assert result["universe_count"] == 1
    assert result["eligible_stock_count"] == 1
    assert result["excluded_count"] == 4
    assert {row["reason"] for row in result["excluded_instruments"]} == {
        "inav_ticker", "fund_or_etf_name", "rights_entitlement",
        "debt_security_series",
    }


def test_extreme_daily_move_is_flagged_not_named_as_market_winner(monkeypatch):
    monkeypatch.setattr(
        "ai_layer.market_leaderboard.require_capabilities",
        lambda *args, **kwargs: None,
    )

    class Instrument:
        def __init__(self, symbol):
            self.provider_symbol = symbol
            self.symbol = symbol

    class Store:
        def list_instruments(self, **kwargs):
            return [Instrument("NORMAL"), Instrument("OUTLIER")]

    class Provider:
        def get_quotes_batched(self, symbols, **kwargs):
            return {
                "complete": True,
                "batch_errors": [],
                "quotes": {
                    "NSE:NORMAL": {
                        "last_price": 120, "ohlc": {"close": 100},
                        "volume": 10000, "timestamp": "2026-11-30T15:29:00+05:30",
                    },
                    "NSE:OUTLIER": {
                        "last_price": 289, "ohlc": {"close": 10},
                        "volume": 100, "timestamp": "2026-11-30T15:29:00+05:30",
                    },
                },
            }

    result = fetch_nse_daily_leaderboard(
        instrument_store=Store(),
        provider=Provider(),
        now=datetime(2026, 11, 30, 15, 30, tzinfo=ZoneInfo("Asia/Kolkata")),
    )

    assert [row["symbol"] for row in result["leaders"]] == ["NORMAL"]
    assert result["anomalies_requiring_review"][0]["symbol"] == "OUTLIER"
    assert result["anomalies_requiring_review"][0]["change_pct"] == 2790.0


def test_partial_quote_coverage_is_never_called_complete(monkeypatch):
    monkeypatch.setattr(
        "ai_layer.market_leaderboard.require_capabilities",
        lambda *args, **kwargs: None,
    )

    class Instrument:
        def __init__(self, symbol):
            self.provider_symbol = symbol
            self.symbol = symbol

    class Store:
        def list_instruments(self, **kwargs):
            return [Instrument("AAA"), Instrument("BBB")]

    class Provider:
        def get_quotes_batched(self, symbols, **kwargs):
            return {
                "complete": False,
                "batch_errors": [{"batch": 1, "error": "timeout"}],
                "quotes": {
                    "NSE:AAA": {"last_price": 110, "change": 10, "ohlc": {"close": 100}},
                },
            }

    result = fetch_nse_daily_leaderboard(
        instrument_store=Store(), provider=Provider()
    )

    assert result["status"] == "PARTIAL"
    assert result["coverage_complete"] is False
    assert result["quoted_count"] == 1
    assert result["universe_count"] == 2
    assert "Partial" in result["note"]
