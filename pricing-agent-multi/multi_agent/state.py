"""LangGraph state definition for the pricing pipeline."""

from __future__ import annotations

from typing import Annotated, Optional, TypedDict

from langgraph.graph.message import add_messages


class PricingState(TypedDict):
    # ── input ────────────────────────────────────────────────────────
    file_path: str
    excel_output_path: str
    pdf_output_path: str

    # ── parsed instruments ───────────────────────────────────────────
    # List of dicts, one per instrument. Each dict has at minimum:
    # {id, type, notional, fixed_rate, tenor_years, fixed_frequency,
    #  floating_frequency, pay_fixed}
    instruments: list

    # ── market data ──────────────────────────────────────────────────
    # Populated by the parser node from the uploaded Excel file.
    # {curve_date: str, par_rates: {tenor_str: rate_float}}
    market_data: dict

    # ── model selection ──────────────────────────────────────────────
    proposed_models: dict   # {instrument_id: model_name}
    confirmed_models: dict  # set after user confirmation

    # ── library check ────────────────────────────────────────────────
    missing_models: list    # model names not found in pricing_lib/

    # ── builder ──────────────────────────────────────────────────────
    build_jobs: list        # [{model_name, status, attempts}]
    skipped_instruments: list

    # ── pricing ──────────────────────────────────────────────────────
    pricing_results: dict   # {instrument_id: {npv, fixed_leg_pv, ...}}
    greeks: dict            # {instrument_id: {dv01, key_rate_durations}}
    validation_log: list    # [(instrument_id, [warning_str, ...])]

    # ── output ───────────────────────────────────────────────────────
    reports_written: list   # paths of files written

    # ── control ──────────────────────────────────────────────────────
    error: Optional[str]

    # ── audit ────────────────────────────────────────────────────────
    handoff_log: list       # [{node, timestamp, summary}]

    # ── LangGraph messages ───────────────────────────────────────────
    messages: Annotated[list, add_messages]


def initial_state(
    file_path: str,
    excel_output: str = "outputs/results.xlsx",
    pdf_output: str = "outputs/report.pdf",
) -> PricingState:
    return PricingState(
        file_path=file_path,
        excel_output_path=excel_output,
        pdf_output_path=pdf_output,
        instruments=[],
        market_data={},
        proposed_models={},
        confirmed_models={},
        missing_models=[],
        build_jobs=[],
        skipped_instruments=[],
        pricing_results={},
        greeks={},
        validation_log=[],
        reports_written=[],
        error=None,
        handoff_log=[],
        messages=[],
    )
