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
    # {id, type, notional, fixed_rate, tenor_years, pay_fixed, ticker(optional)}
    instruments: list

    # ── market data ──────────────────────────────────────────────────
    # Populated by the market_data node via yfinance.
    # {curve_date, par_rates: {tenor: rate}, yfinance_audit_log: [...]}
    market_data: dict

    # ── model selection ──────────────────────────────────────────────
    proposed_models: dict          # {instrument_id: model_name}
    confirmed_models: dict         # set after user confirmation

    # ── library check ────────────────────────────────────────────────
    missing_models: list           # model names not found in library

    # ── builder ──────────────────────────────────────────────────────
    build_jobs: list               # [{model_name, status, attempts, review_id}]
    skipped_instruments: list

    # ── pricing ──────────────────────────────────────────────────────
    pricing_results: dict          # {instrument_id: {npv, fixed_leg_pv, ...}}
    greeks: dict                   # {instrument_id: {dv01, key_rate_durations}}
    validation_log: list

    # ── output ───────────────────────────────────────────────────────
    reports_written: list          # paths of files written

    # ── bloomberg market data ingestion (optional) ───────────────────
    # Path to an analyst-supplied Excel file with market data (any layout).
    # None if not provided — the ingestion node is a no-op in that case.
    bloomberg_file_path: Optional[str]
    # Normalised extraction result from the LLM ingestion node.
    # Schema: {instrument_type_key: {...}} — see bloomberg_tools.py.
    bloomberg_market_data: dict

    # ── control ──────────────────────────────────────────────────────
    error: Optional[str]

    # ── audit ────────────────────────────────────────────────────────
    handoff_log: list              # [{node, timestamp, summary}]
    token_usage: dict              # {node_name: {input, output, total}}

    # ── LangGraph messages ───────────────────────────────────────────
    messages: Annotated[list, add_messages]


def initial_state(
    file_path: str,
    excel_output: str = "outputs/results.xlsx",
    pdf_output: str = "outputs/report.pdf",
    bloomberg_file_path: str | None = None,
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
        bloomberg_file_path=bloomberg_file_path,
        bloomberg_market_data={},
        error=None,
        handoff_log=[],
        token_usage={},
        messages=[],
    )
