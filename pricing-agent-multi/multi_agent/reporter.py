"""Reporter node — writes Excel, PDF, and IPV docx output files.

Calls tools directly in a fixed order: write_excel_output → generate_pdf_report
→ generate_ipv_report. No LLM reasoning needed for a fixed three-step write workflow.

Module-level _reporter_state holds pricing data between tool calls (too large to
pass through tool args). Populated by set_reporter_state() before node execution.
"""

from __future__ import annotations

import datetime
import os

from langchain_core.tools import tool

from io_handlers.excel_writer import write_results
from io_handlers.ipv_report import generate_ipv_report as _generate_ipv
from io_handlers.pdf_report import generate_pdf_report as _generate_pdf
from pricing_lib.curves import Curve, bootstrap_yield_curve

from multi_agent.state import PricingState


_IPV_OUTPUT_PATH = "outputs/ipv_validation_report.docx"

# ── Module-level state ────────────────────────────────────────────────────────

_reporter_state: dict = {}


def set_reporter_state(
    instruments: list[dict],
    pricing_results: dict,
    greeks: dict,
    validation_log: dict,
    curve: Curve,
    skipped_instruments: list[dict] | None = None,
    counterparty: str = "—",
    valuation_date: str | None = None,
) -> None:
    """Populate reporter state before running the reporter node."""
    _reporter_state.clear()
    _reporter_state["instruments"]        = instruments
    _reporter_state["pricing_results"]    = pricing_results
    _reporter_state["greeks"]             = greeks
    _reporter_state["validation_log"]     = validation_log
    _reporter_state["curve"]              = curve
    _reporter_state["skipped_instruments"] = skipped_instruments or []
    _reporter_state["counterparty"]       = counterparty
    _reporter_state["valuation_date"]     = valuation_date


# ── Tools ─────────────────────────────────────────────────────────────────────

@tool
def write_excel_output(output_path: str) -> dict:
    """Write all pricing results to an Excel file. Call this first.

    Args:
        output_path: Destination path for the .xlsx file, e.g. 'outputs/results.xlsx'.

    Returns a dict with 'path' (str) on success, or 'error' on failure.
    """
    try:
        instruments    = _reporter_state["instruments"]
        pricing_results = _reporter_state["pricing_results"]
        greeks         = _reporter_state["greeks"]
        validation_log = _reporter_state["validation_log"]
        curve          = _reporter_state["curve"]

        results_list  = [pricing_results.get(i["id"], {}) for i in instruments]
        greeks_list   = [greeks.get(i["id"], {}) for i in instruments]
        warnings_list = [validation_log.get(i["id"], []) for i in instruments]
        os.makedirs(os.path.dirname(os.path.abspath(output_path)), exist_ok=True)
        path = write_results(output_path, instruments, results_list, greeks_list, warnings_list, curve)
        return {"status": "ok", "path": path}
    except Exception as e:
        return {"error": f"write_excel_output failed: {e}"}


@tool
def generate_pdf_report(output_path: str) -> dict:
    """Generate a PDF pricing report. Call after write_excel_output.

    Args:
        output_path: Destination path for the .pdf file, e.g. 'outputs/report.pdf'.

    Returns a dict with 'path' (str) on success, or 'error' on failure.
    """
    try:
        instruments    = _reporter_state["instruments"]
        pricing_results = _reporter_state["pricing_results"]
        greeks         = _reporter_state["greeks"]
        validation_log = _reporter_state["validation_log"]
        curve          = _reporter_state["curve"]
        skipped        = _reporter_state.get("skipped_instruments", [])

        results_list  = [pricing_results.get(i["id"], {}) for i in instruments]
        greeks_list   = [greeks.get(i["id"], {}) for i in instruments]
        warnings_list = [validation_log.get(i["id"], []) for i in instruments]
        os.makedirs(os.path.dirname(os.path.abspath(output_path)), exist_ok=True)
        path = _generate_pdf(
            output_path,
            instruments,
            results_list,
            greeks_list,
            warnings_list,
            curve,
            skipped_instruments=skipped,
        )
        return {"status": "ok", "path": path}
    except Exception as e:
        return {"error": f"generate_pdf_report failed: {e}"}


@tool
def generate_ipv_report(output_path: str) -> dict:
    """Generate an EY-style IPV validation report (.docx). Call after write_excel_output.

    Args:
        output_path: Destination path for the .docx file,
                     e.g. 'outputs/ipv_validation_report.docx'.

    Returns a dict with 'path' (str) on success, or 'error' on failure.
    """
    try:
        path = _generate_ipv(
            output_path=output_path,
            instruments=_reporter_state["instruments"],
            pricing_results=_reporter_state["pricing_results"],
            greeks=_reporter_state["greeks"],
            counterparty=_reporter_state.get("counterparty", "—"),
            valuation_date=_reporter_state.get("valuation_date"),
        )
        return {"status": "ok", "path": path}
    except Exception as e:
        return {"error": f"generate_ipv_report failed: {e}"}


# ── Node ──────────────────────────────────────────────────────────────────────

def _parse_tenor(key) -> float:
    s = str(key).upper().strip()
    if s.endswith("Y"):
        s = s[:-1]
    return float(s)


def reporter_node(state: PricingState) -> dict:
    """Write Excel, PDF, and IPV reports from accumulated pricing state."""
    par_rates_raw = state["market_data"]["par_rates"]
    par_rates_float = {_parse_tenor(k): float(v) for k, v in par_rates_raw.items()}
    curve = bootstrap_yield_curve(par_rates_float)

    # validation_log in state is a list of (id, warnings) tuples from pricer_node
    validation_dict = dict(state.get("validation_log") or [])

    set_reporter_state(
        instruments=state["instruments"],
        pricing_results=state["pricing_results"],
        greeks=state["greeks"],
        validation_log=validation_dict,
        curve=curve,
        skipped_instruments=state.get("skipped_instruments", []),
        valuation_date=state["market_data"].get("curve_date"),
    )

    reports: list[str] = []
    now = datetime.datetime.now(datetime.timezone.utc).isoformat()

    excel_result = write_excel_output.invoke({"output_path": state["excel_output_path"]})
    if "path" in excel_result:
        reports.append(excel_result["path"])
    elif "error" in excel_result:
        return {
            "error": excel_result["error"],
            "handoff_log": state["handoff_log"] + [{
                "node": "reporter",
                "timestamp": now,
                "summary": f"Excel write failed: {excel_result['error']}",
            }],
        }

    pdf_result = generate_pdf_report.invoke({"output_path": state["pdf_output_path"]})
    if "path" in pdf_result:
        reports.append(pdf_result["path"])
    elif "error" in pdf_result:
        return {
            "error": pdf_result["error"],
            "reports_written": reports,
            "handoff_log": state["handoff_log"] + [{
                "node": "reporter",
                "timestamp": now,
                "summary": f"PDF write failed: {pdf_result['error']}",
            }],
        }

    ipv_result = generate_ipv_report.invoke({"output_path": _IPV_OUTPUT_PATH})
    if "path" in ipv_result:
        reports.append(ipv_result["path"])
    # IPV failure is non-fatal: log it but don't abort the run
    ipv_summary = (
        f"IPV docx failed: {ipv_result['error']}"
        if "error" in ipv_result
        else f"Wrote {len(reports)} report files: {reports}"
    )

    return {
        "reports_written": reports,
        "handoff_log": state["handoff_log"] + [{
            "node": "reporter",
            "timestamp": now,
            "summary": ipv_summary,
        }],
    }
