"""Parser node — reads the uploaded file, extracts instruments and market data.

Calls tools directly: the execution order is always fixed (parse → identify),
so an LLM react loop adds no value here.

Market data (par rates) comes entirely from the uploaded Excel file — no live
data fetching. The MarketData sheet must contain tenor_years and par_rate columns.
"""

from __future__ import annotations

import datetime

from langchain_core.tools import tool

from io_handlers.excel_reader import read_input_file
from multi_agent.state import PricingState


# ── Tools ─────────────────────────────────────────────────────────────────────

@tool
def parse_excel_file(path: str) -> dict:
    """Parse an Excel file containing instrument definitions and market data.

    Call this first with the file path provided by the user.
    Returns keys: 'status', 'instruments' (list of instrument dicts),
    and 'market_data' (dict mapping tenor string to decimal rate).
    Each instrument dict contains: id, type, notional, fixed_rate, tenor_years,
    fixed_frequency, floating_frequency, pay_fixed.
    On failure returns {'error': '<message>'}.
    """
    try:
        data = read_input_file(path)
        return {
            "status": "ok",
            "instruments": data["instruments"],
            "market_data": {str(k): v for k, v in data["market_data"].items()},
        }
    except Exception as e:
        return {"error": f"parse_excel_file failed: {e}"}


# Maps instrument type → model name.
# Built-in: "single_curve_irs" ships in pricing_lib/ and never needs building.
# All others trigger the Builder agent to generate them on first use.
_INSTRUMENT_MODEL_MAP: dict[str, str] = {
    "IRS":           "single_curve_irs",
    "FX_FORWARD":    "fx_forward_pricer",
    "EQUITY_OPTION": "black_scholes_equity",
    "CDS":           "credit_default_swap",
    "BOND":          "fixed_rate_bond",
    "SWAPTION":      "black_swaption",
    "CAP":           "black_cap_floor",
    "FLOOR":         "black_cap_floor",
}


@tool
def identify_instruments(instruments: list) -> dict:
    """Classify a list of parsed instruments and propose pricing models for each.

    Call this after parse_excel_file, passing the 'instruments' list from its result.
    IRS instruments map to the built-in 'single_curve_irs' model. All other known
    types map to a model name that the Builder agent will generate if not already
    in pricing_lib/generated/. Unknown types are flagged in 'warnings'.

    Args:
        instruments: List of instrument dicts from parse_excel_file.
            Each dict has at minimum: id (str), type (str).

    Returns a dict with keys: status, count, types, ids, proposed_models
    (mapping instrument_id → model_name), and optionally 'warnings'.
    """
    ids = [inst["id"] for inst in instruments]
    types = list({inst.get("type", "UNKNOWN") for inst in instruments})

    proposed_models: dict[str, str] = {}
    truly_unsupported: list[str] = []

    for inst in instruments:
        itype = inst.get("type", "UNKNOWN").upper()
        model = _INSTRUMENT_MODEL_MAP.get(itype)
        if model:
            proposed_models[inst["id"]] = model
        else:
            truly_unsupported.append(inst["id"])

    result: dict = {
        "status": "ok",
        "count": len(instruments),
        "types": types,
        "ids": ids,
        "proposed_models": proposed_models,
    }
    if truly_unsupported:
        result["warnings"] = [f"Unknown instrument types (no model available): {truly_unsupported}"]
    return result


# ── Node ──────────────────────────────────────────────────────────────────────

def parser_node(state: PricingState) -> dict:
    """Parse the uploaded file and extract both instruments and market data into state."""
    parse_result = parse_excel_file.invoke({"path": state["file_path"]})
    if "error" in parse_result:
        return {
            "error": parse_result["error"],
            "handoff_log": state["handoff_log"] + [{
                "node": "parser",
                "timestamp": datetime.datetime.now(datetime.timezone.utc).isoformat(),
                "summary": f"Parse failed: {parse_result['error']}",
            }],
        }

    instruments = parse_result.get("instruments", [])
    raw_market_data = parse_result.get("market_data", {})

    identify_result = identify_instruments.invoke({"instruments": instruments})
    proposed_models = identify_result.get("proposed_models", {})

    return {
        "instruments": instruments,
        # Store par_rates directly from the uploaded file — no live data fetching.
        "market_data": {
            "curve_date": datetime.date.today().isoformat(),
            "par_rates": raw_market_data,
        },
        "proposed_models": proposed_models,
        "handoff_log": state["handoff_log"] + [{
            "node": "parser",
            "timestamp": datetime.datetime.now(datetime.timezone.utc).isoformat(),
            "summary": (
                f"Parsed {len(instruments)} instruments, "
                f"{len(raw_market_data)} market data points, "
                f"proposed {len(proposed_models)} models"
            ),
        }],
    }
