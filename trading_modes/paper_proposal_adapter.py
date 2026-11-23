"""Paper proposal adapter for the shared execution gateway.

This adapter dispatches approved cash and derivative proposals to their
existing Paper execution services. It does not place broker orders.
"""
from trading_modes.execution_gateway import ExecutionRequest


class PaperProposalAdapter:
    """Route proposal requests to the existing risk-validated Paper services."""

    def execute(self, request: ExecutionRequest) -> dict:
        if not isinstance(request, ExecutionRequest):
            raise TypeError("Paper proposal adapter requires an ExecutionRequest.")

        proposal_id = request.proposal_id
        provider = request.context.get("provider")
        now = request.context.get("now")
        if not isinstance(proposal_id, str) or len(proposal_id) != 64:
            raise ValueError("A valid proposal ID is required.")
        if provider is None or now is None:
            raise ValueError("A market-data provider and execution timestamp are required.")

        if request.asset_class == "CASH":
            from config.settings import settings
            from paper_trading.safe_execution import execute_approved_proposal_paper_order

            if settings.operating_mode != "SEMI_AUTOMATED":
                raise RuntimeError(
                    "Cash proposal execution requires OPERATING_MODE=SEMI_AUTOMATED "
                    "in .env and SEMI_AUTOMATED in WealthPilot runtime settings."
                )
            return execute_approved_proposal_paper_order(
                proposal_id, provider.kite, now=now
            )

        if request.asset_class == "DERIVATIVE":
            from trading_modes.derivative_trade_approval import (
                execute_approved_derivative_paper_proposal,
                list_derivative_trade_proposals,
            )

            rows = list_derivative_trade_proposals(state="APPROVED", limit=500)
            item = next(
                (row for row in rows if row["proposal_id"] == proposal_id), None
            )
            if item is None:
                raise RuntimeError("Approved derivative proposal was not found.")
            proposal = item["proposal"]
            segment = (
                "segment.nfo_futures"
                if proposal["instrument_kind"] == "FUTURE"
                else "segment.nfo_options"
            )
            symbol = f"NFO:{proposal['symbol']}"
            raw = provider.get_quote(
                [symbol], exchange="NFO", segment_id=segment
            ).get(symbol)
            if not isinstance(raw, dict):
                raise RuntimeError(f"Fresh Zerodha quote unavailable for {symbol}.")
            depth = raw.get("depth") or {}
            buys, sells = depth.get("buy") or [], depth.get("sell") or []
            if not buys or not sells:
                raise RuntimeError("Derivative quote has no usable bid/ask depth.")
            stamp = raw.get("timestamp")
            if hasattr(stamp, "isoformat"):
                stamp = stamp.isoformat()
            if not stamp:
                raise RuntimeError("Derivative quote timestamp is missing.")
            return execute_approved_derivative_paper_proposal(
                proposal_id,
                quote={
                    "bid": buys[0].get("price"),
                    "ask": sells[0].get("price"),
                    "timestamp": stamp,
                },
                now=now,
            )

        raise ValueError("Unsupported proposal asset class; Paper execution blocked.")
