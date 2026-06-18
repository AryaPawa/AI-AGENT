"""Tools for the Reporter specialist agent.

Uses a module-level _reporter_state to avoid passing large pricing datasets through
the LLM's tool call arguments. The reporter_node populates _reporter_state before
handing off to the create_react_agent; tools only need the output paths.
"""

from __future__ import annotations

import os

from langchain_core.tools import tool

from io_handlers.excel_writer import write_results
from io_handlers.ipv_report import generate_ipv_report as _generate_ipv
from io_handlers.pdf_report import generate_pdf_report as _generate_pdf
from pricing_lib.curves import Curve

_reporter_state: dict = {}


def set_reporter_state(
    instruments: list[dict],
    pricing_results: dict,
    greeks: dict,
    validation_log: dict,
    curve: Curve,
    skipped_instruments: list[dict] | None = None,
    yfinance_audit_log: list | None = None,
    counterparty: str = "—",
    valuation_date: str | None = None,
) -> None:
    """Populate the reporter state before running the reporter node."""
    _reporter_state.clear()
    _reporter_state["instruments"] = instruments
    _reporter_state["pricing_results"] = pricing_results
    _reporter_state["greeks"] = greeks
    _reporter_state["validation_log"] = validation_log
    _reporter_state["curve"] = curve
    _reporter_state["skipped_instruments"] = skipped_instruments or []
    _reporter_state["yfinance_audit_log"] = yfinance_audit_log or []
    _reporter_state["counterparty"] = counterparty
    _reporter_state["valuation_date"] = valuation_date


@tool
def write_excel_output(output_path: str) -> dict:
    """Write all pricing results to an Excel file. Call this first.

    Args:
        output_path: Destination path for the .xlsx file, e.g. 'outputs/results.xlsx'.

    Returns a dict with 'path' (str) on success, or 'error' on failure.
    """
    try:
        instruments = _reporter_state["instruments"]
        pricing_results = _reporter_state["pricing_results"]
        greeks = _reporter_state["greeks"]
        validation_log = _reporter_state["validation_log"]
        curve = _reporter_state["curve"]

        results_list = [pricing_results.get(i["id"], {}) for i in instruments]
        greeks_list = [greeks.get(i["id"], {}) for i in instruments]
        warnings_list = [validation_log.get(i["id"], []) for i in instruments]
        os.makedirs(os.path.dirname(os.path.abspath(output_path)), exist_ok=True)
        path = write_results(output_path, instruments, results_list, greeks_list, warnings_list, curve)
        return {"status": "ok", "path": path}
    except Exception as e:
        return {"error": f"write_excel_output failed: {e}"}


@tool
def generate_pdf_report(output_path: str) -> dict:
    """Generate a PDF pricing report including a market data audit section. Call after write_excel_output.

    Args:
        output_path: Destination path for the .pdf file, e.g. 'outputs/report.pdf'.

    Returns a dict with 'path' (str) on success, or 'error' on failure.
    The PDF will include a Market Data (yfinance) audit section showing tickers,
    raw values fetched, rates used, and proxy notes for every curve tenor.
    """
    try:
        instruments = _reporter_state["instruments"]
        pricing_results = _reporter_state["pricing_results"]
        greeks = _reporter_state["greeks"]
        validation_log = _reporter_state["validation_log"]
        curve = _reporter_state["curve"]
        skipped = _reporter_state.get("skipped_instruments", [])
        audit_log = _reporter_state.get("yfinance_audit_log", [])

        results_list = [pricing_results.get(i["id"], {}) for i in instruments]
        greeks_list = [greeks.get(i["id"], {}) for i in instruments]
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
            yfinance_audit_log=audit_log,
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
    The docx includes a header block, per-instrument trade-details tables,
    per-risk-measure comparison tables (EY Value populated; Bank Value columns
    left blank), and a filtered methodology appendix.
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
