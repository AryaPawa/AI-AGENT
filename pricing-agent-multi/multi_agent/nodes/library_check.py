"""Library check node — determines which models need to be built (no LLM)."""

from __future__ import annotations

import datetime
import json
from pathlib import Path

from multi_agent.state import PricingState

_REGISTRY_PATH = Path("pricing_lib/generated/registry.json")
_PRICING_LIB_PATH = Path("pricing_lib")

# Models shipped with the base library — never need building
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
            "timestamp": datetime.datetime.utcnow().isoformat(),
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
