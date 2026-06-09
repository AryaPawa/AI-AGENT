"""Pricer node — bootstraps curve, prices instruments, computes Greeks.

Calls tools directly in a fixed order per instrument: the IRS workflow is
fully deterministic (bootstrap → price → dv01 → krd → validate), so a
react agent adds no value.
"""

from __future__ import annotations

import datetime

from multi_agent.state import PricingState
from multi_agent.tools.pricer_tools import (
    bootstrap_curve,
    compute_dv01_tool,
    compute_key_rate_durations_tool,
    get_pricer_state,
    price_irs_tool,
    reset_pricer_state,
    validate_result_tool,
)


def pricer_node(state: PricingState) -> dict:
    reset_pricer_state()

    par_rates = state["market_data"]["par_rates"]
    curve_result = bootstrap_curve.invoke({"par_rates": par_rates})
    if "error" in curve_result:
        return {
            "error": curve_result["error"],
            "handoff_log": state["handoff_log"] + [{
                "node": "pricer",
                "timestamp": datetime.datetime.utcnow().isoformat(),
                "summary": f"Curve bootstrap failed: {curve_result['error']}",
            }],
        }

    irs_instruments = [
        i for i in state["instruments"]
        if i.get("type", "").upper() == "IRS"
    ]

    errors: list[str] = []
    for inst in irs_instruments:
        iid = inst["id"]

        r = price_irs_tool.invoke({"instrument_id": iid, "instrument_data": inst})
        if "error" in r:
            errors.append(r["error"])
            continue

        compute_dv01_tool.invoke({"instrument_id": iid, "instrument_data": inst})
        compute_key_rate_durations_tool.invoke({"instrument_id": iid, "instrument_data": inst})
        validate_result_tool.invoke({"instrument_id": iid, "instrument_data": inst})

    pricer_data = get_pricer_state()

    summary = f"Priced {len(pricer_data['pricing_results'])} instruments"
    if errors:
        summary += f"; {len(errors)} errors: {errors}"

    return {
        "pricing_results": pricer_data["pricing_results"],
        "greeks": pricer_data["greeks"],
        "validation_log": list(pricer_data["validation_log"].items()),
        "handoff_log": state["handoff_log"] + [{
            "node": "pricer",
            "timestamp": datetime.datetime.utcnow().isoformat(),
            "summary": summary,
        }],
    }
