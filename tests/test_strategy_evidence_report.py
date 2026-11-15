from scanner.strategy_evidence_report import render_strategy_evidence_report


def test_renderer_includes_proposal_gates_and_safety_status():
    report = {
        "proposal": {
            "name": "Volume Breakout",
            "version_id": "abc123",
            "family": "breakout",
            "timeframe": "daily",
            "universe": "NSE_EQUITY",
            "hypothesis": "Volume expansion may confirm breakouts.",
        },
        "status": "REJECTED_OR_MORE_EVIDENCE_REQUIRED",
        "research_only": True,
        "live_trading_approved": False,
        "execution_performed": False,
        "comparison_contract": {
            "symbols": ["RELIANCE", "TCS"],
            "round_trip_cost_bps": 20.0,
        },
        "experiment": {
            "periods": {
                "validation": {
                    "candidate": {"trades": 12, "win_rate_pct": 50.0},
                    "baseline": {"trades": 14, "win_rate_pct": 45.0},
                }
            },
            "promotion_checks": {
                "sufficient_out_of_sample_trades": False,
                "positive_out_of_sample_expectancy": True,
            },
            "limitations": ["Synthetic test data is not evidence of live performance."],
        },
        "required_next_step": "Human review and paper trading trial.",
    }
    rendered = render_strategy_evidence_report(report)
    assert "# Strategy Evidence Report: Volume Breakout" in rendered
    assert "REJECTED_OR_MORE_EVIDENCE_REQUIRED" in rendered
    assert "RELIANCE, TCS" in rendered
    assert "FAIL — sufficient out of sample trades" in rendered
    assert "Live trading approved: False" in rendered
    assert "Human review and paper trading trial." in rendered


def test_renderer_handles_missing_optional_sections():
    rendered = render_strategy_evidence_report({
        "proposal": {"name": "Test"},
        "research_only": True,
        "live_trading_approved": False,
        "execution_performed": False,
    })
    assert "Strategy Evidence Report: Test" in rendered
    assert "Hypothesis" in rendered
    assert "N/A" in rendered


def test_renderer_rejects_non_dictionary_input():
    import pytest
    with pytest.raises(TypeError, match="report must be a dictionary"):
        render_strategy_evidence_report(None)
