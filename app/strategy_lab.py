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

    records = load_registry(REGISTRY_PATH)
    st.subheader("Research proposal catalogue")
    seed_versions = {proposal.to_record()["version_id"] for proposal in SEED_PROPOSALS}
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
    st.subheader("Registered execution strategies")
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
        "Only NSE cash Intraday and Swing are registered execution-facing research adapters. "
        "Proposal records above are descriptive metadata and are never loaded as executable code. "
        "Futures, options, BSE, MCX and US strategies remain unavailable until their data, "
        "research, simulator and risk requirements are validated."
    )
    st.caption(
        "Change strategy availability in Settings. Disabling a strategy blocks its scanner "
        "and research dispatch without disabling the other strategy. Live trading remains disabled."
    )
