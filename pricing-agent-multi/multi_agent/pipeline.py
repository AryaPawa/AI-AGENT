"""Lightweight pipeline control nodes: confirmation and library_check.

Neither node uses an LLM — both are pure state operations.

confirmation_node:
    LangGraph pauses BEFORE this node via interrupt_before=["confirmation"].
    By the time it executes, confirmed_models has already been injected
    by the caller via graph.update_state().

library_check_node:
    Checks which confirmed models are missing from pricing_lib/ and
    pricing_lib/generated/. Missing models are queued for the Builder.
"""

from __future__ import annotations

import datetime
import json
from pathlib import Path

from multi_agent.state import PricingState


# ── Confirmation ──────────────────────────────────────────────────────────────

def confirmation_node(state: PricingState) -> dict:
    return {
        "handoff_log": state["handoff_log"] + [{
            "node": "confirmation",
            "timestamp": datetime.datetime.now(datetime.timezone.utc).isoformat(),
            "summary": f"User confirmed {len(state['confirmed_models'])} models",
        }],
    }


# ── Library check ─────────────────────────────────────────────────────────────

_REGISTRY_PATH = Path("pricing_lib/generated/registry.json")
_PRICING_LIB_PATH = Path("pricing_lib")

# Models shipped with the base library — never need building.
# Must stay in sync with _INSTRUMENT_MODEL_MAP in parser.py.
_BUILT_IN_MODELS: frozenset[str] = frozenset({
    "single_curve_irs",
    "bootstrap_yield_curve",
})


def library_check_node(state: PricingState) -> dict:
    available = _get_available_models()
    missing = [
        model for model in state["confirmed_models"].values()
        if model not in available
    ]
    return {
        "missing_models": missing,
        "handoff_log": state["handoff_log"] + [{
            "node": "library_check",
            "timestamp": datetime.datetime.now(datetime.timezone.utc).isoformat(),
            "summary": f"{len(missing)} missing models: {missing}" if missing else "All models available",
        }],
    }


def _get_available_models() -> set[str]:
    available: set[str] = set(_BUILT_IN_MODELS)

    if _REGISTRY_PATH.exists():
        try:
            registry = json.loads(_REGISTRY_PATH.read_text())
            available.update(
                r["model_name"] for r in registry if r.get("status") == "approved"
            )
        except (json.JSONDecodeError, KeyError):
            pass

    for f in _PRICING_LIB_PATH.glob("*.py"):
        if f.stem != "__init__":
            available.add(f.stem)

    return available
