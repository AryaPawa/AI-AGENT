"""Tool definitions: bridges between the LLM and the pricing library.

Each public function here is exposed to the LLM as a callable tool.
TOOL_DEFINITIONS is the list of JSON-schema descriptions Ollama receives.
dispatch_tool() routes a tool call by name to the correct function.
"""

from __future__ import annotations

import json
import os
from datetime import datetime

from io_handlers.excel_reader import read_input_file
from io_handlers.excel_writer import write_results
from io_handlers.pdf_report import generate_pdf_report
from pricing_lib.curves import Curve, bootstrap_yield_curve
from pricing_lib.greeks import compute_dv01, compute_key_rate_durations
from pricing_lib.pricers import price_irs
from pricing_lib.validation import validate_irs_result

# In-memory state for the current agent session.
# The orchestrator passes this state object through so tools can share data.
# Tools that need curve/instruments read from _STATE; tools that produce
# results write into it.  (Simple; no concurrency needed for prototype.)
_STATE: dict = {}


def _set_state(state: dict) -> None:
    _STATE.clear()
    _STATE.update(state)


# ---------------------------------------------------------------------------
# Tool implementations
# ---------------------------------------------------------------------------

def tool_parse_excel_file(path: str) -> dict:
    """Parse an IRS input Excel file and store instruments and market data.

    Args:
        path: Path to the .xlsx file.

    Returns:
        dict summarising what was loaded (instrument IDs, number of market data points).
    """
    data = read_input_file(path)
    _STATE["instruments"] = data["instruments"]
    _STATE["market_data"] = data["market_data"]
    ids = [i["id"] for i in data["instruments"]]
    return {
        "status": "ok",
        "instrument_ids": ids,
        "instrument_count": len(ids),
        "market_data_tenors": sorted(data["market_data"].keys()),
    }


def tool_bootstrap_curve(par_rates: dict) -> dict:
    """Bootstrap a discount curve from par swap rates.

    Args:
        par_rates: dict mapping tenor (str or float, in years) to par rate (float).
                   E.g. {"1": 0.045, "5": 0.039}.

    Returns:
        dict summarising the curve (tenors and corresponding discount factors).
    """
    float_rates = {float(k): float(v) for k, v in par_rates.items()}
    curve = bootstrap_yield_curve(float_rates)
    _STATE["curve"] = curve
    return {
        "status": "ok",
        "tenors": curve.tenors,
        "discount_factors": curve.discount_factors,
        "zero_rates": [round(curve.zero_rate(t), 6) for t in curve.tenors],
    }


def tool_price_irs(instrument_id: str) -> dict:
    """Price an IRS instrument by its ID.

    The instrument must have been loaded via parse_excel_file.
    The curve must have been bootstrapped via bootstrap_curve.

    Args:
        instrument_id: The 'id' field of the instrument to price.

    Returns:
        Pricing result dict (npv, fixed_leg_pv, floating_leg_pv, par_rate).
    """
    inst = _get_instrument(instrument_id)
    curve: Curve = _get_curve()

    result = price_irs(
        notional=inst["notional"],
        fixed_rate=inst["fixed_rate"],
        tenor_years=inst["tenor_years"],
        fixed_frequency=inst["fixed_frequency"],
        floating_frequency=inst["floating_frequency"],
        curve=curve,
        pay_fixed=inst.get("pay_fixed", True),
    )
    _STATE.setdefault("results", {})[instrument_id] = result
    # Return a summary without the full cashflow list (too verbose for LLM context).
    return {
        "status": "ok",
        "instrument_id": instrument_id,
        "npv": round(result["npv"], 2),
        "fixed_leg_pv": round(result["fixed_leg_pv"], 2),
        "floating_leg_pv": round(result["floating_leg_pv"], 2),
        "par_rate": round(result["par_rate"], 6),
    }


def tool_compute_dv01(instrument_id: str) -> dict:
    """Compute DV01 for an instrument (1bp parallel shift).

    Args:
        instrument_id: The 'id' field of the instrument.

    Returns:
        dict with dv01 value.
    """
    inst = _get_instrument(instrument_id)
    curve = _get_curve()
    dv01 = compute_dv01(inst, curve)
    _STATE.setdefault("greeks", {}).setdefault(instrument_id, {})["dv01"] = dv01
    return {"status": "ok", "instrument_id": instrument_id, "dv01": round(dv01, 2)}


def tool_compute_key_rate_durations(instrument_id: str) -> dict:
    """Compute key rate DV01s for an instrument.

    Args:
        instrument_id: The 'id' field of the instrument.

    Returns:
        dict mapping each key tenor to its key rate DV01.
    """
    inst = _get_instrument(instrument_id)
    curve = _get_curve()
    krd = compute_key_rate_durations(inst, curve)
    _STATE.setdefault("greeks", {}).setdefault(instrument_id, {})["key_rate_durations"] = krd
    rounded = {str(k): round(v, 2) for k, v in krd.items()}
    return {"status": "ok", "instrument_id": instrument_id, "key_rate_durations": rounded}


def tool_validate_result(instrument_id: str) -> dict:
    """Run validation checks on a priced instrument.

    Args:
        instrument_id: The 'id' field of the instrument.

    Returns:
        dict with validation_passed (bool) and warnings (list of strings).
    """
    inst = _get_instrument(instrument_id)
    result = _STATE.get("results", {}).get(instrument_id)
    if result is None:
        raise ValueError(f"No pricing result for {instrument_id}. Call price_irs first.")
    greeks = _STATE.get("greeks", {}).get(instrument_id, {})
    warnings = validate_irs_result(inst, result, greeks)
    _STATE.setdefault("warnings", {})[instrument_id] = warnings
    return {
        "status": "ok",
        "instrument_id": instrument_id,
        "validation_passed": len(warnings) == 0,
        "warnings": warnings,
    }


def tool_write_excel_output(output_path: str) -> dict:
    """Write pricing results to an Excel file.

    Args:
        output_path: Path for the output .xlsx file.

    Returns:
        dict with the confirmed output path.
    """
    instruments, results_list, greeks_list, warnings_list, curve = _gather_output_data()
    os.makedirs(os.path.dirname(os.path.abspath(output_path)), exist_ok=True)
    path = write_results(output_path, instruments, results_list, greeks_list, warnings_list, curve)
    return {"status": "ok", "output_path": path}


def tool_generate_pdf_report(output_path: str) -> dict:
    """Generate a PDF pricing report.

    Args:
        output_path: Path for the output .pdf file.

    Returns:
        dict with the confirmed output path.
    """
    instruments, results_list, greeks_list, warnings_list, curve = _gather_output_data()
    os.makedirs(os.path.dirname(os.path.abspath(output_path)), exist_ok=True)
    path = generate_pdf_report(output_path, instruments, results_list, greeks_list, warnings_list, curve)
    return {"status": "ok", "output_path": path}


def tool_ask_user_confirmation(question: str) -> dict:
    """Prompt the user for a yes/no confirmation and return their answer.

    Args:
        question: The question to display to the user.

    Returns:
        dict with confirmed (bool) and response (str).
    """
    print(f"\n[Agent] {question}")
    print("Enter 'yes' to confirm or 'no' to abort: ", end="", flush=True)
    response = input().strip().lower()
    confirmed = response in ("yes", "y")
    return {"confirmed": confirmed, "response": response}


# ---------------------------------------------------------------------------
# Internal helpers
# ---------------------------------------------------------------------------

def _get_instrument(instrument_id: str) -> dict:
    instruments = _STATE.get("instruments")
    if not instruments:
        raise ValueError("No instruments loaded. Call parse_excel_file first.")
    for inst in instruments:
        if inst["id"] == instrument_id:
            return inst
    raise ValueError(f"Instrument '{instrument_id}' not found. Available: {[i['id'] for i in instruments]}")


def _get_curve() -> Curve:
    curve = _STATE.get("curve")
    if curve is None:
        raise ValueError("No curve available. Call bootstrap_curve first.")
    return curve


def _gather_output_data():
    instruments = _STATE.get("instruments", [])
    results_map = _STATE.get("results", {})
    greeks_map = _STATE.get("greeks", {})
    warnings_map = _STATE.get("warnings", {})
    curve = _get_curve()

    results_list = [results_map.get(i["id"], {}) for i in instruments]
    greeks_list = [greeks_map.get(i["id"], {}) for i in instruments]
    warnings_list = [warnings_map.get(i["id"], []) for i in instruments]
    return instruments, results_list, greeks_list, warnings_list, curve


# ---------------------------------------------------------------------------
# Tool dispatch
# ---------------------------------------------------------------------------

_TOOL_MAP = {
    "parse_excel_file": tool_parse_excel_file,
    "bootstrap_curve": tool_bootstrap_curve,
    "price_irs": tool_price_irs,
    "compute_dv01": tool_compute_dv01,
    "compute_key_rate_durations": tool_compute_key_rate_durations,
    "validate_result": tool_validate_result,
    "write_excel_output": tool_write_excel_output,
    "generate_pdf_report": tool_generate_pdf_report,
    "ask_user_confirmation": tool_ask_user_confirmation,
}


def dispatch_tool(name: str, arguments: dict | str) -> dict:
    """Execute a tool by name with the given arguments.

    Args:
        name: Tool function name (as returned by the LLM).
        arguments: Tool arguments — either a dict or a JSON string.

    Returns:
        Tool result dict.

    Raises:
        ValueError: If the tool name is unknown.
    """
    if isinstance(arguments, str):
        try:
            arguments = json.loads(arguments)
        except json.JSONDecodeError as e:
            return {"error": f"Invalid JSON arguments for {name}: {e}"}

    fn = _TOOL_MAP.get(name)
    if fn is None:
        return {"error": f"Unknown tool: {name!r}. Available: {list(_TOOL_MAP)}"}

    try:
        return fn(**arguments)
    except Exception as e:
        return {"error": f"Tool '{name}' raised {type(e).__name__}: {e}"}


# ---------------------------------------------------------------------------
# Tool definitions (JSON schema for Ollama)
# ---------------------------------------------------------------------------

TOOL_DEFINITIONS: list[dict] = [
    {
        "type": "function",
        "function": {
            "name": "parse_excel_file",
            "description": (
                "Parse an IRS input Excel file to load the list of instruments and "
                "market data (par swap rates). Must be called first before any pricing."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {
                        "type": "string",
                        "description": "Absolute or relative path to the .xlsx input file.",
                    }
                },
                "required": ["path"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "bootstrap_curve",
            "description": (
                "Build a discount curve by bootstrapping from par swap rates. "
                "Call this after parse_excel_file using the market_data_tenors returned. "
                "The par_rates dict keys are tenors in years (e.g. '1', '5', '10')."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "par_rates": {
                        "type": "object",
                        "description": (
                            "Mapping of tenor (years, as string keys) to par swap rate (decimal). "
                            "Example: {\"1\": 0.045, \"5\": 0.039, \"10\": 0.038}."
                        ),
                        "additionalProperties": {"type": "number"},
                    }
                },
                "required": ["par_rates"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "price_irs",
            "description": (
                "Price an interest rate swap instrument by its ID. "
                "Returns NPV, leg PVs, and par rate. "
                "Requires bootstrap_curve to have been called first."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "instrument_id": {
                        "type": "string",
                        "description": "The 'id' field of the instrument to price.",
                    }
                },
                "required": ["instrument_id"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "compute_dv01",
            "description": (
                "Compute the DV01 (change in NPV for a 1bp parallel rate shift) "
                "for a priced instrument. Positive for pay-fixed swaps."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "instrument_id": {
                        "type": "string",
                        "description": "The 'id' field of the instrument.",
                    }
                },
                "required": ["instrument_id"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "compute_key_rate_durations",
            "description": (
                "Compute key rate DV01s — the change in NPV for a 1bp shift at each "
                "individual curve tenor. Useful for understanding which part of the "
                "curve drives the swap's risk."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "instrument_id": {
                        "type": "string",
                        "description": "The 'id' field of the instrument.",
                    }
                },
                "required": ["instrument_id"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "validate_result",
            "description": (
                "Run sanity checks on the pricing result for an instrument. "
                "Returns a list of warning strings (empty = clean). "
                "Always call this after pricing and computing Greeks."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "instrument_id": {
                        "type": "string",
                        "description": "The 'id' field of the instrument.",
                    }
                },
                "required": ["instrument_id"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "write_excel_output",
            "description": "Write all pricing results to an Excel file.",
            "parameters": {
                "type": "object",
                "properties": {
                    "output_path": {
                        "type": "string",
                        "description": "Path for the output .xlsx file (e.g. 'outputs/results.xlsx').",
                    }
                },
                "required": ["output_path"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "generate_pdf_report",
            "description": "Generate a PDF pricing report for all instruments.",
            "parameters": {
                "type": "object",
                "properties": {
                    "output_path": {
                        "type": "string",
                        "description": "Path for the output .pdf file (e.g. 'outputs/report.pdf').",
                    }
                },
                "required": ["output_path"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "ask_user_confirmation",
            "description": (
                "Ask the user to confirm an action before proceeding. "
                "Use this to confirm instrument identification and model selection "
                "before pricing."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "question": {
                        "type": "string",
                        "description": "The yes/no question to present to the user.",
                    }
                },
                "required": ["question"],
            },
        },
    },
]
