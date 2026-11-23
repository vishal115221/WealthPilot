import pytest

from trading_modes.execution_gateway import (
    ExecutionGateway,
    ExecutionGatewayError,
    ExecutionMode,
    ExecutionRequest,
    LiveExecutionDisabledError,
)


class FakePaperAdapter:
    def __init__(self):
        self.requests = []

    def execute(self, request):
        self.requests.append(request)
        return {"status": "FILLED", "mode": "PAPER"}


def make_request():
    return ExecutionRequest(
        proposal_id="a" * 64,
        asset_class="CASH",
        context={"quote_client": object()},
    )


def test_gateway_routes_paper_to_registered_adapter():
    adapter = FakePaperAdapter()
    gateway = ExecutionGateway(paper_adapter=adapter)

    result = gateway.execute(ExecutionMode.PAPER, make_request())

    assert result == {"status": "FILLED", "mode": "PAPER"}
    assert len(adapter.requests) == 1


def test_gateway_accepts_string_paper_mode():
    gateway = ExecutionGateway(paper_adapter=FakePaperAdapter())

    assert gateway.execute("paper", make_request())["mode"] == "PAPER"


@pytest.mark.parametrize("mode", ["LIVE", "live", ExecutionMode.LIVE])
def test_live_execution_is_blocked_even_when_paper_adapter_exists(mode):
    gateway = ExecutionGateway(paper_adapter=FakePaperAdapter())

    with pytest.raises(LiveExecutionDisabledError, match="disabled"):
        gateway.execute(mode, make_request())


@pytest.mark.parametrize("mode", ["", "SIMULATION", None])
def test_unknown_execution_mode_fails_closed(mode):
    gateway = ExecutionGateway(paper_adapter=FakePaperAdapter())

    with pytest.raises(ExecutionGatewayError, match="Unknown execution mode"):
        gateway.execute(mode, make_request())


def test_gateway_requires_paper_adapter():
    with pytest.raises(ValueError, match="Paper execution adapter"):
        ExecutionGateway(paper_adapter=None)
