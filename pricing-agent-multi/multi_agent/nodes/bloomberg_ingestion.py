"""Bloomberg market data ingestion node.

Reads an analyst-supplied Excel file (any layout) and uses one LLM call to
normalise whatever market data it finds into a fixed internal schema.  Stores
the result in PricingState["bloomberg_market_data"].

This node is a no-op when bloomberg_file_path is None — the existing IRS
pricing path is completely unaffected.
"""

from __future__ import annotations

import datetime

from multi_agent.state import PricingState
from multi_agent.tools.bloomberg_tools import extract_market_data_llm, read_excel_raw


def bloomberg_ingestion_node(state: PricingState) -> dict:
    path = state.get("bloomberg_file_path")
    if not path:
        # No file provided — skip silently, leave bloomberg_market_data as {}
        return {}

    now = datetime.datetime.now(datetime.timezone.utc).isoformat()

    raw = read_excel_raw(path)
    if "error" in raw:
        return {
            "bloomberg_market_data": {},
            "handoff_log": state["handoff_log"] + [{
                "node": "bloomberg_ingestion",
                "timestamp": now,
                "summary": f"File read failed: {raw['error']}",
            }],
        }

    result = extract_market_data_llm(raw)
    extracted = result.get("extracted", {})
    audit_log = result.get("audit_log", [])
    llm_error = result.get("llm_error")

    n_types = len(extracted)
    summary_parts = [
        f"Extracted {n_types} instrument type(s) from {path}: {list(extracted.keys())}",
        f"{len(audit_log)} audit entries",
    ]
    if llm_error:
        summary_parts.append(f"LLM error: {llm_error[:120]}")

    return {
        "bloomberg_market_data": {
            "extracted": extracted,
            "audit_log": audit_log,
            "source_file": path,
            "llm_error": llm_error,
        },
        "handoff_log": state["handoff_log"] + [{
            "node": "bloomberg_ingestion",
            "timestamp": now,
            "summary": " | ".join(summary_parts),
        }],
    }
