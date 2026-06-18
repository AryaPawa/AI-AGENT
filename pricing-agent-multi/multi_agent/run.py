"""Entry point for running a pricing job from the command line.

Usage:
    python -m multi_agent.run <path_to_excel_file>

For web/API use (Phase 3), import run_pricing_job and call it with a thread_id.
Resume a paused job via POST /jobs/{thread_id}/confirm.
"""

from __future__ import annotations

import sys
import uuid

from multi_agent.graph import build_graph
from multi_agent.state import initial_state


def run_pricing_job(
    file_path: str,
    excel_output: str = "outputs/results.xlsx",
    pdf_output: str = "outputs/report.pdf",
    thread_id: str | None = None,
    auto_confirm: bool = False,
    bloomberg_file_path: str | None = None,
) -> dict:
    graph = build_graph()
    thread_id = thread_id or str(uuid.uuid4())
    config = {"configurable": {"thread_id": thread_id}}

    # ── Phase 1: run until confirmation interrupt ──────────────────
    state = initial_state(file_path, excel_output, pdf_output,
                          bloomberg_file_path=bloomberg_file_path)
    events = list(graph.stream(state, config, stream_mode="values"))
    pre_confirm_state = events[-1]

    # ── Show proposed models ───────────────────────────────────────
    print("\n══════════════════════════════════════════════")
    print("PROPOSED PRICING MODELS")
    for inst_id, model in pre_confirm_state.get("proposed_models", {}).items():
        print(f"  {inst_id:12s}  →  {model}")
    print("══════════════════════════════════════════════")

    if auto_confirm:
        confirmed = pre_confirm_state.get("proposed_models", {})
    else:
        choice = input("Confirm? [Y/n]: ").strip().lower()
        if choice == "n":
            print("Run cancelled.")
            return {"success": False, "reason": "user_cancelled", "thread_id": thread_id}
        confirmed = pre_confirm_state.get("proposed_models", {})

    # ── Phase 2: inject confirmed models and resume ────────────────
    graph.update_state(config, {"confirmed_models": confirmed})
    resume_events = list(graph.stream(None, config, stream_mode="values"))
    final_state = resume_events[-1] if resume_events else pre_confirm_state

    # ── Result ─────────────────────────────────────────────────────
    success = not bool(final_state.get("error"))
    if success:
        print(f"\nDone. Reports written:")
        for path in final_state.get("reports_written", []):
            print(f"  {path}")
    else:
        print(f"\nFailed: {final_state.get('error')}")

    # ── Bloomberg ingestion summary ────────────────────────────────
    bbg = final_state.get("bloomberg_market_data", {})
    if bbg:
        extracted = bbg.get("extracted", {})
        audit_log = bbg.get("audit_log", [])
        llm_error = bbg.get("llm_error")
        print("\n── Bloomberg Ingestion ──────────────────────────────────────")
        if llm_error:
            print(f"  LLM error (graceful): {llm_error[:100]}")
        if extracted:
            for itype, data in extracted.items():
                print(f"  {itype}:")
                for k, v in data.items():
                    if isinstance(v, list):
                        print(f"    {k}: {len(v)} point(s)")
                    elif isinstance(v, dict):
                        print(f"    {k}: {v}")
                    else:
                        print(f"    {k}: {v}")
        else:
            print("  No data extracted (LLM unavailable or returned no results)")
        print(f"  Audit entries: {len(audit_log)}")
        print("────────────────────────────────────────────────────────────")

    return {
        "success": success,
        "thread_id": thread_id,
        "reports": final_state.get("reports_written", []),
        "pricing_results": final_state.get("pricing_results", {}),
        "token_usage": final_state.get("token_usage", {}),
        "handoff_log": final_state.get("handoff_log", []),
        "market_data_audit": final_state.get("market_data", {}).get("yfinance_audit_log"),
        "bloomberg_market_data": bbg,
        "error": final_state.get("error"),
    }


if __name__ == "__main__":
    file = sys.argv[1] if len(sys.argv) > 1 else "tests/fixtures/sample_irs.xlsx"
    bbg = sys.argv[2] if len(sys.argv) > 2 else None
    run_pricing_job(file, bloomberg_file_path=bbg)
