"""Reporter node — writes Excel and PDF output files.

Calls tools directly: always write_excel_output then generate_pdf_report.
No LLM reasoning needed for a fixed two-step write workflow.
"""

from __future__ import annotations

import datetime

from pricing_lib.curves import bootstrap_yield_curve

from multi_agent.state import PricingState
from multi_agent.tools.reporter_tools import (
    generate_pdf_report,
    set_reporter_state,
    write_excel_output,
)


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
    )

    reports: list[str] = []

    excel_result = write_excel_output.invoke({"output_path": state["excel_output_path"]})
    if "path" in excel_result:
        reports.append(excel_result["path"])
    elif "error" in excel_result:
        return {
            "error": excel_result["error"],
            "handoff_log": state["handoff_log"] + [{
                "node": "reporter",
                "timestamp": datetime.datetime.utcnow().isoformat(),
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
                "timestamp": datetime.datetime.utcnow().isoformat(),
                "summary": f"PDF write failed: {pdf_result['error']}",
            }],
        }

    return {
        "reports_written": reports,
        "handoff_log": state["handoff_log"] + [{
            "node": "reporter",
            "timestamp": datetime.datetime.utcnow().isoformat(),
            "summary": f"Wrote {len(reports)} report files: {reports}",
        }],
    }


def _parse_tenor(key) -> float:
    s = str(key).upper().strip()
    if s.endswith("Y"):
        s = s[:-1]
    return float(s)
