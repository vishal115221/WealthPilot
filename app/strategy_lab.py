"""Dashboard view for the governed, non-executable Strategy Lab."""
from pathlib import Path

import pandas as pd
import streamlit as st

from scanner.strategy_research_engine import (
    SEED_PROPOSALS,
    load_registry,
    register_proposal,
    set_human_review_state,
)

REGISTRY_PATH = Path(__file__).resolve().parents[1] / "data" / "strategy_research.jsonl"
APPROVAL_DB_PATH = Path(__file__).resolve().parents[1] / "data" / "trade_approval.db"


def render_strategy_lab() -> None:
    st.title("AI Strategies")
    st.caption(
        "Governed research proposals and human-reviewed lifecycle history. "
        "This page does not run orders or enable live trading."
    )
    st.warning(
        "A strategy marked SHADOW_PAPER here is only approved for a future "
        "monitored paper-validation workflow. This status does not start a "
        "paper worker, submit orders, or enable live trading."
    )

    st.divider()
    st.subheader("Individual strategy controls")
    st.caption("Turn each research strategy on or off independently. These switches control scanning only; they do not enable trading.")
    from scanner.strategy_preferences import (
        list_strategy_preferences,
        set_strategy_enabled,
    )
    from config.capabilities import get_capability
    preference_rows = list_strategy_preferences()
    parent_capabilities = {
        "SWING": get_capability("strategy.swing"),
        "INTRADAY": get_capability("strategy.intraday"),
    }
    for horizon, heading in (("SWING", "Swing strategies"), ("INTRADAY", "Intraday strategies")):
        st.markdown(f"**{heading}**")
        for preference in (item for item in preference_rows if item["horizon"] == horizon):
            key = f"wp_strategy_enabled_{preference['strategy_id']}"
            selected = st.checkbox(
                preference["strategy_id"].replace(".", " · ").replace("_", " ").title(),
                value=preference["enabled"],
                key=key,
                disabled=not parent_capabilities[horizon]["effective_enabled"],
                help=parent_capabilities[horizon]["effective_blocked_reason"],
            )
            if selected != preference["enabled"]:
                try:
                    set_strategy_enabled(preference["strategy_id"], selected)
                    st.success(f"{preference['strategy_id']} {'enabled' if selected else 'disabled'} for scanning.")
                    st.rerun()
                except (RuntimeError, ValueError, KeyError) as exc:
                    st.error(str(exc))
                    st.rerun()

    st.divider()
    st.subheader("Run a strategy scan")
    st.caption("Scans up to 25 NSE symbols using Zerodha historical candles. AI comparison is optional and remains advisory.")
    scan_symbols_text = st.text_input(
        "NSE symbols (comma-separated, up to 25)",
        value="RELIANCE, TCS, INFY",
        key="wp_strategy_scan_symbols",
    )
    scan_horizon = st.selectbox(
        "Scan horizon", ["SWING", "INTRADAY"], key="wp_strategy_scan_horizon"
    )
    if st.button("Run enabled strategies", type="primary", key="wp_run_strategy_scan"):
        symbols = [item.strip().upper() for item in scan_symbols_text.split(",") if item.strip()]
        try:
            from scanner.opportunity_pipeline import scan_zerodha_strategy_universe
            from config.settings import settings
            ai_service = None
            if settings.ai_enabled:
                from ai_layer.factory import build_ai_research_service
                ai_service = build_ai_research_service()
            result = scan_zerodha_strategy_universe(
                symbols,
                horizon=scan_horizon,
                ai_service=ai_service,
                estimated_ai_cost_inr=0.0,
            )
            st.session_state["wp_last_strategy_scan"] = result
        except Exception as exc:
            st.error(f"Strategy scan failed: {exc}")

    last_scan = st.session_state.get("wp_last_strategy_scan")
    if last_scan:
        st.write(
            f"**{last_scan.get('horizon')} scan:** "
            f"{last_scan.get('candidate_count', 0)} long candidates from "
            f"{last_scan.get('symbols_fetched', last_scan.get('symbols_received', 0))} fetched symbols"
        )
        if last_scan.get("candidates"):
            st.dataframe(pd.DataFrame([{
                "Symbol": item["signal"].symbol,
                "Strategy": item["strategy_id"],
                "Score": item["signal"].score,
                "Entry reference": item["signal"].entry_price,
                "Stop reference": item["signal"].stop_loss,
                "Target reference": item["signal"].target_1,
                "As of": item["signal"].as_of,
                "Risk sizing": item["risk_sizing_status"],
            } for item in last_scan["candidates"]]), use_container_width=True, hide_index=True)
        else:
            st.info("No enabled strategy produced a qualifying long candidate.")
        if last_scan.get("ai_analysis_performed"):
            st.markdown("**AI comparison**")
            st.write(last_scan.get("ai_summary", ""))
            if last_scan.get("ai_risks"):
                st.warning("AI-noted risks: " + "; ".join(last_scan["ai_risks"]))
            if last_scan.get("ai_uncertainties"):
                st.caption("Uncertainties: " + "; ".join(last_scan["ai_uncertainties"]))
        else:
            st.caption("AI comparison was not run. Set AI_ENABLED=true in .env and configure Gemini or local Ollama to enable it.")
        if last_scan.get("errors"):
            with st.expander(f"Data/strategy issues ({len(last_scan['errors'])})"):
                st.json(last_scan["errors"])
        st.warning(
            "These are research candidates only. Proposal sizing below is preliminary; "
            "fresh quote, daily-loss, portfolio and kill-switch checks are repeated before Paper execution."
        )
        if st.button(
            "Create risk-sized approval proposals",
            key="wp_create_trade_proposals",
            disabled=not bool(last_scan.get("candidates")),
        ):
            try:
                from scanner.opportunity_pipeline import create_proposals_from_scan
                generated = create_proposals_from_scan(
                    last_scan,
                    approval_db_path=APPROVAL_DB_PATH,
                )
                st.session_state["wp_last_proposal_generation"] = generated
                st.success(
                    f"Added {generated['created_count']} proposal(s) to the approval inbox. "
                    "No order was placed."
                )
                if generated["skipped"]:
                    st.warning(f"Skipped {len(generated['skipped'])} candidate(s) during sizing.")
                st.rerun()
            except Exception as exc:
                st.error(f"Proposal generation failed: {exc}")
        generated = st.session_state.get("wp_last_proposal_generation")
        if generated:
            st.caption(
                f"Last sizing used ₹{generated['sizing_capital_inr']:,.2f} available Paper cash "
                f"and {generated['risk_fraction']:.2%} configured risk per trade. "
                "This is not an execution-time risk approval."
            )
            if generated["skipped"]:
                with st.expander("Candidates skipped during proposal sizing"):
                    st.json(generated["skipped"])

    records = load_registry(REGISTRY_PATH)
    st.subheader("Research proposal catalogue")
    registered_versions = {item["version_id"] for item in records}
    pending_seeds = [
        proposal for proposal in SEED_PROPOSALS
        if proposal.to_record()["version_id"] not in registered_versions
    ]
    if pending_seeds and st.button(
        f"Register {len(pending_seeds)} baseline research proposals",
        key="wp_register_seed_proposals",
    ):
        for proposal in pending_seeds:
            register_proposal(proposal, REGISTRY_PATH)
        st.success("Baseline proposals registered as non-executable research specifications.")
        st.rerun()

    if not records:
        st.info("No proposals have been registered yet. Register the baseline proposals to begin.")
    else:
        rows = []
        for item in records:
            rows.append({
                "Strategy": item.get("name", "Unnamed"),
                "Version": item["version_id"][:12],
                "Family": item.get("family", "—"),
                "Timeframe": item.get("timeframe", "—"),
                "Universe": item.get("universe", "—"),
                "Lifecycle": item.get("state", "UNKNOWN"),
                "Evidence runs": len(item.get("evidence", [])),
                "Human review": "Required" if item.get("human_approval_required", True) else "—",
                "Execution": "Not executable",
            })
        st.dataframe(pd.DataFrame(rows), use_container_width=True, hide_index=True)

        st.subheader("Proposal details")
        labels = {
            f"{item.get('name', 'Unnamed')} · {item['version_id'][:12]} · {item.get('state', 'UNKNOWN')}": item
            for item in records
        }
        selected_label = st.selectbox(
            "Select a proposal",
            list(labels),
            key="wp_strategy_lab_selected",
        )
        selected = labels[selected_label]
        st.write("**Hypothesis**")
        st.write(selected.get("hypothesis", "—"))
        st.write("**Parameters**")
        st.json(selected.get("parameters", {}))
        st.caption(f"Version ID: {selected['version_id']}")
        if selected.get("evidence"):
            st.write("**Recorded evidence**")
            st.json(selected["evidence"])
        else:
            st.info(
                "No experiment evidence is attached. Do not promote this proposal "
                "based on its hypothesis or metadata alone."
            )

        current_state = selected.get("state")
        transitions = {
            "PAPER_REVIEW_REQUIRED": ["SHADOW_PAPER", "REJECTED", "ARCHIVED"],
            "SHADOW_PAPER": ["REJECTED", "ARCHIVED"],
            "PROPOSED": ["ARCHIVED"],
            "BACKTESTED": ["ARCHIVED"],
        }
        allowed = transitions.get(current_state, [])
        if allowed:
            st.subheader("Human lifecycle decision")
            target = st.selectbox(
                "Decision",
                allowed,
                key=f"wp_strategy_lab_target_{selected['version_id']}",
            )
            reviewer = st.text_input(
                "Reviewer identifier",
                key=f"wp_strategy_lab_reviewer_{selected['version_id']}",
            )
            reason = st.text_area(
                "Decision reason",
                key=f"wp_strategy_lab_reason_{selected['version_id']}",
            )
            if st.button(
                "Record human decision",
                type="primary",
                key=f"wp_strategy_lab_decide_{selected['version_id']}",
            ):
                try:
                    set_human_review_state(
                        selected["version_id"],
                        target,
                        REGISTRY_PATH,
                        approved_by=reviewer,
                        reason=reason,
                    )
                    st.success(f"Recorded lifecycle decision: {target}")
                    st.rerun()
                except (KeyError, ValueError, OSError) as exc:
                    st.error(str(exc))

    st.divider()
    st.subheader("Trade proposals — approval inbox")
    st.caption(
        "AI/scanner proposals require your decision. Approving records consent only; "
        "it does not place an order. Any future paper execution must repeat fresh risk checks."
    )
    from trading_modes.trade_approval import (
        decide_trade_proposal,
        list_trade_proposals,
    )
    try:
        pending = list_trade_proposals(state="PENDING", db_path=APPROVAL_DB_PATH)
        if not pending:
            st.info("No trade proposals are waiting for approval.")
        for item in pending:
            proposal = item["proposal"]
            with st.container(border=True):
                st.markdown(
                    f"**{proposal['symbol']} · {proposal['strategy_id']} · "
                    f"Score {proposal['score']}/100**"
                )
                left, right = st.columns(2)
                left.metric("Entry reference", f"₹{proposal['entry']:,.2f}")
                right.metric("Stop-loss reference", f"₹{proposal['stop_loss']:,.2f}")
                left.metric("Target reference", f"₹{proposal['target']:,.2f}")
                right.metric("Estimated max loss", f"₹{proposal['max_loss_inr']:,.2f}")
                st.write("**Rationale**")
                for reason in proposal.get("rationale", []):
                    st.write(f"• {reason}")
                if proposal.get("risk_flags"):
                    st.warning("Risk flags: " + ", ".join(proposal["risk_flags"]))
                st.caption(
                    f"Data: {proposal['data_source']} · As of: {proposal['data_as_of']} · "
                    f"Instrument: {proposal['instrument_type']}"
                )
                reviewer = st.text_input(
                    "Your reviewer ID",
                    key=f"wp_proposal_reviewer_{item['proposal_id']}",
                )
                reason = st.text_input(
                    "Decision note (optional)",
                    key=f"wp_proposal_reason_{item['proposal_id']}",
                )
                approve_col, reject_col = st.columns(2)
                with approve_col:
                    if st.button(
                        "Approve proposal",
                        type="primary",
                        key=f"wp_proposal_approve_{item['proposal_id']}",
                        disabled=not reviewer.strip(),
                    ):
                        decide_trade_proposal(
                            item["proposal_id"], "APPROVE",
                            decided_by=reviewer, reason=reason,
                            db_path=APPROVAL_DB_PATH,
                        )
                        st.success("Approval recorded. No order was placed.")
                        st.rerun()
                with reject_col:
                    if st.button(
                        "Reject proposal",
                        key=f"wp_proposal_reject_{item['proposal_id']}",
                        disabled=not reviewer.strip(),
                    ):
                        decide_trade_proposal(
                            item["proposal_id"], "REJECT",
                            decided_by=reviewer, reason=reason,
                            db_path=APPROVAL_DB_PATH,
                        )
                        st.info("Proposal rejected. No order was placed.")
                        st.rerun()
        with st.expander("Recently decided proposals"):
            history = list_trade_proposals(state=None, limit=100, db_path=APPROVAL_DB_PATH)
            decided = [item for item in history if item["state"] != "PENDING"]
            if decided:
                st.dataframe(pd.DataFrame([{
                    "Symbol": item["proposal"]["symbol"],
                    "Strategy": item["proposal"]["strategy_id"],
                    "Decision": item["state"],
                    "Decided by": item["decided_by"] or "—",
                    "Decision note": item["decision_reason"] or "—",
                    "Updated": item["updated_at"],
                } for item in decided]), use_container_width=True, hide_index=True)
            else:
                st.caption("No decisions recorded yet.")
    except Exception as exc:
        st.error(f"Approval inbox could not be loaded: {exc}")

    st.divider()
    st.subheader("Registered strategy adapters")
    from scanner.signal_adapters import list_strategy_adapters

    adapters = list_strategy_adapters()
    if adapters:
        st.dataframe(pd.DataFrame([{
            "Strategy": item["name"],
            "Timeframe": item["timeframe"],
            "Universe": item["universe"],
            "Readiness": item["readiness"],
            "User enabled": "Yes" if item["enabled"] else "No",
            "Effective status": "Available" if item["available"] else "Blocked",
            "Block reason": item["blocked_reason"] or "—",
            "Research only": "Yes",
        } for item in adapters]), use_container_width=True, hide_index=True)
    st.info(
        "Only NSE cash Intraday and Swing are currently registered scanner adapters. "
        "Futures and options proposals require dedicated contract/chain data, strategy "
        "simulation, margin/payoff modelling and instrument-specific risk controls. "
        "Live trading remains disabled."
    )
    st.caption(
        "Change strategy availability in Settings. Disabling a strategy blocks its scanner "
        "and research dispatch without disabling the other strategy."
    )
