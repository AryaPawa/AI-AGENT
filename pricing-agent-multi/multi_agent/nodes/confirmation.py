"""Confirmation node — records human approval in handoff log.

LangGraph pauses BEFORE this node via interrupt_before=["confirmation"].
By the time this node executes, confirmed_models has already been injected
by the caller via graph.update_state().
"""

from __future__ import annotations

import datetime

from multi_agent.state import PricingState


def confirmation_node(state: PricingState) -> dict:
    return {
        "handoff_log": state["handoff_log"] + [{
            "node": "confirmation",
            "timestamp": datetime.datetime.utcnow().isoformat(),
            "summary": f"User confirmed {len(state['confirmed_models'])} models",
        }],
    }
