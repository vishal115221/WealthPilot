from datetime import datetime
from zoneinfo import ZoneInfo

import pytest

from trading_modes.execution_gateway import ExecutionRequest
from trading_modes.paper_proposal_adapter import PaperProposalAdapter


NOW = datetime(2026, 11, 23, 10, 0, tzinfo=ZoneInfo("Asia/Kolkata"))


class FakeProvider:
    kite = object()

    def __init__(self, quote=None):
        self.quote = quote or {
            "depth": {"buy": [{"price": 99.9}], "sell": [{"price": 100.0}]},
            "timestamp": "2026-11-23T10:00:00+05:30",
        }
        self.calls = []

    def get_quote(self, symbols, **kwargs):
        self.calls.append((symbols, kwargs))
        return {symbols[0]: self.quote}


def make_request(asset_class, provider=None):
    return ExecutionRequest(
        proposal_id="a" * 64,
        asset_class=asset_class,
        context={"provider": provider or FakeProvider(), "now": NOW},
    )


def test_cash_proposal_delegates_to_existing_paper_service(monkeypatch):
    from config import settings as settings_module
    from paper_trading import safe_execution

    called = {}
    monkeypatch.setattr(settings_module, "settings", type("S", (), {"operating_mode": "SEMI_AUTOMATED"})())
    def execute(proposal_id, quote_client, now):
        called.update(proposal_id=proposal_id, quote_client=quote_client, now=now)
        return {"status": "FILLED", "order_id": 7}

    monkeypatch.setattr(safe_execution, "execute_approved_proposal_paper_order", execute)
    provider = FakeProvider()
    result = PaperProposalAdapter().execute(make_request("CASH", provider))

    assert result["order_id"] == 7
    assert called == {"proposal_id": "a" * 64, "quote_client": provider.kite, "now": NOW}


def test_cash_proposal_requires_semi_automated_mode(monkeypatch):
    from config import settings as settings_module

    monkeypatch.setattr(settings_module, "settings", type("S", (), {"operating_mode": "MANUAL"})())
    with pytest.raises(RuntimeError, match="SEMI_AUTOMATED"):
        PaperProposalAdapter().execute(make_request("CASH"))


def test_derivative_proposal_fetches_depth_and_delegates(monkeypatch):
    from trading_modes import derivative_trade_approval as approvals

    proposal = {
        "proposal_id": "a" * 64,
        "proposal": {"instrument_kind": "OPTION", "symbol": "NIFTY26DEC25000CE"},
    }
    monkeypatch.setattr(approvals, "list_derivative_trade_proposals", lambda **kwargs: [proposal])
    captured = {}
    def execute(proposal_id, *, quote, now):
        captured.update(proposal_id=proposal_id, quote=quote, now=now)
        return {"status": "FILLED", "order_id": 9}

    monkeypatch.setattr(approvals, "execute_approved_derivative_paper_proposal", execute)
    provider = FakeProvider()
    result = PaperProposalAdapter().execute(make_request("DERIVATIVE", provider))

    assert result["order_id"] == 9
    assert captured == {
        "proposal_id": "a" * 64,
        "quote": {
            "bid": 99.9, "ask": 100.0,
            "timestamp": "2026-11-23T10:00:00+05:30",
        },
        "now": NOW,
    }
    assert provider.calls == [(["NFO:NIFTY26DEC25000CE"], {
        "exchange": "NFO", "segment_id": "segment.nfo_options",
    })]


@pytest.mark.parametrize("asset_class", ["", "LIVE", "FUTURE"])
def test_unsupported_asset_class_fails_closed(asset_class):
    with pytest.raises(ValueError, match="Unsupported proposal asset class"):
        PaperProposalAdapter().execute(make_request(asset_class))
