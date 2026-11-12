
from brokers.zerodha.portfolio import get_portfolio_snapshot


class FakeKiteClient:
    def profile(self):
        return {"user_name": "Test User"}

    def holdings(self):
        return [{"tradingsymbol": "INFY", "quantity": 2}]

    def positions(self):
        return {
            "net": [{"tradingsymbol": "TCS"}],
            "day": [],
        }

    def margins(self):
        return {
            "equity": {
                "available": {"live_balance": 10000}
            }
        }

    def orders(self):
        return []

    def trades(self):
        return []


def test_portfolio_snapshot_returns_all_sections():
    result = get_portfolio_snapshot(FakeKiteClient())

    assert result["profile"]["user_name"] == "Test User"
    assert len(result["holdings"]) == 1
    assert len(result["positions"]["net"]) == 1
    assert result["positions"]["day"] == []
    assert "equity" in result["margins"]
    assert result["orders"] == []
    assert result["trades"] == []


def test_portfolio_snapshot_uses_injected_client():
    client = FakeKiteClient()

    result = get_portfolio_snapshot(client)

    assert result["profile"] == client.profile()
