"""Parser node — reads the input file and classifies instruments.

Calls tools directly: the execution order is always fixed (parse → identify),
so an LLM react loop adds no value here.
"""

from __future__ import annotations

import datetime

from multi_agent.state import PricingState
from multi_agent.tools.parser_tools import identify_instruments, parse_excel_file


def parser_node(state: PricingState) -> dict:
    parse_result = parse_excel_file.invoke({"path": state["file_path"]})
    if "error" in parse_result:
        return {
            "error": parse_result["error"],
            "handoff_log": state["handoff_log"] + [{
                "node": "parser",
                "timestamp": datetime.datetime.utcnow().isoformat(),
                "summary": f"Parse failed: {parse_result['error']}",
            }],
        }

    instruments = parse_result.get("instruments", [])

    identify_result = identify_instruments.invoke({"instruments": instruments})
    proposed_models = identify_result.get("proposed_models", {})

    return {
        "instruments": instruments,
        "proposed_models": proposed_models,
        "handoff_log": state["handoff_log"] + [{
            "node": "parser",
            "timestamp": datetime.datetime.utcnow().isoformat(),
            "summary": f"Parsed {len(instruments)} instruments, proposed {len(proposed_models)} models",
        }],
    }
