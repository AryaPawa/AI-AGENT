"""Reporter node — writes Excel, PDF, and IPV docx output files.

Calls tools directly in a fixed order: write_excel_output → generate_pdf_report
→ generate_ipv_report. No LLM reasoning needed for a fixed three-step write workflow.
"""

from __future__ import annotations

import datetime

from pricing_lib.curves import bootstrap_yield_curve

from multi_agent.state import PricingState
from multi_agent.tools.reporter_tools import (
    generate_ipv_report,
    generate_pdf_report,
    set_reporter_state,
    write_excel_output,
)

_IPV_OUTPUT_PATH = "outputs/ipv_validation_report.docx"


def reporter_node(state: PricingState) -> dict:
    # Reconstruct curve from market data par_rates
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
        yfinance_audit_log=state["market_data"].get("yfinance_audit_log", []),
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


def _parse_tenor(key) -> float:
    s = str(key).upper().strip()
    if s.endswith("Y"):
        s = s[:-1]
    return float(s)
