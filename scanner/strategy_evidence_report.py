"""Human-readable, deterministic rendering for Strategy Lab evidence reports."""
from __future__ import annotations

from datetime import date, datetime
from typing import Any


def _fmt(value: Any, suffix: str = "") -> str:
    if value is None:
        return "N/A"
    if isinstance(value, (date, datetime)):
        return value.isoformat()
    if isinstance(value, float):
        return f"{value:,.3f}{suffix}"
    return f"{value}{suffix}"


def _metric_lines(label: str, metrics: dict) -> list[str]:
    fields = (
        ("trades", "Trades", ""),
        ("win_rate_pct", "Win rate", "%"),
        ("expectancy_per_trade_pct", "Expectancy / trade", "%"),
        ("profit_factor", "Profit factor", ""),
        ("compounded_trade_return_pct", "Compounded trade return", "%"),
        ("max_trade_sequence_drawdown_pct", "Trade-sequence drawdown", "%"),
    )
    lines = [f"#### {label}"]
    for key, title, suffix in fields:
        if key in metrics:
            lines.append(f"- {title}: {_fmt(metrics[key], suffix)}")
    return lines


def render_strategy_evidence_report(report: dict) -> str:
    """Render an assembled Strategy Lab report as Markdown without inventing data."""
    if not isinstance(report, dict):
        raise TypeError("report must be a dictionary.")
    proposal = report.get("proposal") or {}
    experiment = report.get("experiment") or {}
    lines = [
        f"# Strategy Evidence Report: {proposal.get('name', 'Unnamed strategy')}",
        "",
        f"- Status: **{report.get('status', experiment.get('status', 'UNKNOWN'))}**",
        f"- Strategy version: {_fmt(proposal.get('version_id'))}",
        f"- Family / timeframe / universe: {_fmt(proposal.get('family'))} / "
        f"{_fmt(proposal.get('timeframe'))} / {_fmt(proposal.get('universe'))}",
        f"- Research only: {_fmt(report.get('research_only'))}",
        f"- Live trading approved: {_fmt(report.get('live_trading_approved'))}",
        f"- Execution performed: {_fmt(report.get('execution_performed'))}",
        "",
        "## Hypothesis",
        "",
        _fmt(proposal.get("hypothesis")),
        "",
    ]

    comparison = report.get("comparison_contract") or {}
    if comparison:
        lines.extend(["## Backtest assumptions", ""])
        for key in (
            "symbols", "start_date", "end_date", "execution_model",
            "round_trip_cost_bps", "holding_sessions", "universe", "timeframe",
        ):
            if key in comparison:
                value = ", ".join(comparison[key]) if key == "symbols" else comparison[key]
                lines.append(f"- {key.replace('_', ' ').title()}: {_fmt(value)}")
        lines.append("")

    lines.extend(["## Trade-ledger evidence", ""])
    periods = experiment.get("periods") or {}
    for period in ("train", "validation", "test"):
        metrics = periods.get(period)
        if not metrics:
            continue
        lines.append(f"### {period.title()} period")
        lines.extend(_metric_lines("Candidate", metrics.get("candidate") or {}))
        lines.extend(_metric_lines("Baseline", metrics.get("baseline") or {}))
        lines.append("")

    checks = experiment.get("promotion_checks") or {}
    if checks:
        lines.extend(["## Promotion checks", ""])
        for key, passed in checks.items():
            lines.append(f"- {'PASS' if passed else 'FAIL'} — {key.replace('_', ' ')}")
        lines.append("")

    portfolio = report.get("portfolio_level_comparison")
    if portfolio:
        lines.extend(["## Portfolio-level comparison", ""])
        for label in ("candidate", "baseline", "benchmark"):
            metrics = portfolio.get(label)
            if metrics:
                lines.append(
                    f"- {label.title()}: total return {_fmt(metrics.get('total_return_pct'), '%')}; "
                    f"CAGR {_fmt(metrics.get('cagr_pct'), '%')}; "
                    f"maximum drawdown {_fmt(metrics.get('max_drawdown_pct'), '%')}; "
                    f"final equity {_fmt(metrics.get('final_equity'))}"
                )
        lines.append("")

    benchmark = report.get("nifty_benchmark") or {}
    if benchmark:
        lines.extend(["## NIFTY benchmark by period", ""])
        for period in ("train", "validation", "test"):
            item = benchmark.get(period) or {}
            if item:
                lines.append(
                    f"- {period.title()}: return {_fmt(item.get('return_pct'), '%')}; "
                    f"observations {_fmt(item.get('observations'))}"
                )
        lines.append("")

    limitations = experiment.get("limitations") or []
    if limitations:
        lines.extend(["## Limitations", ""])
        lines.extend(f"- {item}" for item in limitations)
        lines.append("")

    if portfolio and portfolio.get("interpretation_warning"):
        lines.extend(["## Portfolio comparison caveat", "", portfolio["interpretation_warning"], ""])
    if report.get("required_next_step"):
        lines.extend(["## Required next step", "", report["required_next_step"], ""])
    lines.extend([
        "---",
        "This report is historical research evidence only. It is not a recommendation, "
        "trade instruction, or approval for live trading.",
    ])
    return "\n".join(lines)
