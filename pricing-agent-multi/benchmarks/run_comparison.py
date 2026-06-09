"""
Comparison benchmark: runs single-agent and multi-agent, measures and compares.

Usage (from pricing-agent-multi/ directory):
    python benchmarks/run_comparison.py

Outputs:
    benchmarks/comparison_results.json — full metrics in JSON

Prerequisites:
    Both pricing-agent/ and pricing-agent-multi/ must be set up.
    Ollama must be running with qwen2.5-coder:7b pulled.
"""

from __future__ import annotations

import json
import logging
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
# Also add single-agent to path for imports
_SINGLE_AGENT_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "..", "pricing-agent")
sys.path.insert(1, _SINGLE_AGENT_DIR)

logging.basicConfig(
    level=logging.WARNING,  # suppress INFO noise during benchmark
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    datefmt="%H:%M:%S",
)

from benchmarks.metrics import compare_npvs, summarise_tokens

FIXTURE_PATH = "tests/fixtures/sample_irs.xlsx"
OUTPUT_PATH = "benchmarks/comparison_results.json"


def run_single_agent() -> dict:
    """Run the single-agent prototype and return a metrics dict."""
    print("\n[1/2] Running single-agent prototype...")
    # Import single-agent components from the adjacent directory.
    # We import here (not at module level) to avoid polluting the namespace.
    from agent.orchestrator import run_agent  # type: ignore

    # The single-agent asks the user for confirmation via tool. We mock stdin.
    import unittest.mock as mock

    start = time.perf_counter()
    with mock.patch("builtins.input", return_value="yes"):
        result = run_agent(input_file=FIXTURE_PATH, model="qwen2.5-coder:7b")
    elapsed = time.perf_counter() - start

    # Extract pricing results from the agent's internal state.
    # The single-agent stores results in agent.tools._STATE.
    from agent.tools import _STATE as single_state  # type: ignore

    pricing_results = single_state.get("results", {})
    greeks = single_state.get("greeks", {})
    warnings = single_state.get("warnings", {})

    # Count tool calls from history
    tool_calls = sum(
        1 for msg in result.get("history", []) if msg.get("role") == "tool"
    )

    return {
        "approach": "single_agent",
        "elapsed_seconds": round(elapsed, 1),
        "pricing_results": {
            iid: {"npv": r.get("npv"), "par_rate": r.get("par_rate")}
            for iid, r in pricing_results.items()
        },
        "greeks": {
            iid: {"dv01": g.get("dv01")}
            for iid, g in greeks.items()
        },
        "validation_warnings": warnings,
        "llm_tool_calls": tool_calls,
        "llm_iterations": len([m for m in result.get("history", []) if m.get("role") == "assistant"]),
        "token_usage": None,  # single-agent doesn't track tokens
        "final_message_length": len(result.get("final_message", "")),
    }


def run_multi_agent() -> dict:
    """Run the multi-agent prototype and return a metrics dict."""
    print("\n[2/2] Running multi-agent prototype...")
    import unittest.mock as mock

    from multi_agent.orchestrator import run_orchestrator

    start = time.perf_counter()
    with mock.patch("builtins.input", return_value="yes"):
        result = run_orchestrator(
            file_path=FIXTURE_PATH,
            log_path="benchmarks/handoff_log.json",
        )
    elapsed = time.perf_counter() - start

    tokens = summarise_tokens(result.token_usage)

    return {
        "approach": "multi_agent",
        "elapsed_seconds": round(elapsed, 1),
        "pricing_results": {
            iid: {"npv": r.get("npv"), "par_rate": r.get("par_rate")}
            for iid, r in result.pricing_results.items()
        },
        "greeks": {
            iid: {"dv01": g.get("dv01")}
            for iid, g in result.greeks.items()
        },
        "validation_warnings": {
            iid: w for iid, w in result.validation_log.items()
        },
        "handoff_count": len(result.handoff_log),
        "token_usage": tokens,
        "output_files": result.output_files,
        "state": result.state.value,
    }


def print_comparison(single: dict, multi: dict, npv_comparison: dict) -> None:
    w = 60
    print("\n" + "=" * w)
    print("COMPARISON RESULTS")
    print("=" * w)

    print(f"\n{'Metric':<30} {'Single-Agent':>13} {'Multi-Agent':>13}")
    print("-" * w)
    print(f"{'Elapsed time (s)':<30} {single['elapsed_seconds']:>13.1f} {multi['elapsed_seconds']:>13.1f}")
    print(f"{'LLM tool calls':<30} {single.get('llm_tool_calls', 'N/A'):>13} {'(tracked per agent)':>13}")
    if multi["token_usage"]:
        t = multi["token_usage"]
        print(f"{'Total tokens (multi)':<30} {'N/A':>13} {t['total']:>13}")
        print(f"{'  prompt tokens':<30} {'N/A':>13} {t['total_prompt']:>13}")
        print(f"{'  completion tokens':<30} {'N/A':>13} {t['total_completion']:>13}")
    print(f"{'Handoff records':<30} {'N/A':>13} {multi['handoff_count']:>13}")

    print(f"\n{'NPV Accuracy':<30}")
    print("-" * w)
    for iid, cmp in npv_comparison["per_instrument"].items():
        s_npv = f"{cmp['single_npv']:,.2f}" if cmp.get("single_npv") is not None else "N/A"
        m_npv = f"{cmp['multi_npv']:,.2f}" if cmp.get("multi_npv") is not None else "N/A"
        match = "✓ MATCH" if cmp.get("match") else "✗ MISMATCH"
        print(f"  {iid}: single={s_npv}  multi={m_npv}  [{match}]")

    print(f"\n{'Overall NPV match:':<30} {'YES' if npv_comparison['match'] else 'NO — see differences above'}")

    print(f"\n{'Validation warnings (single):':<35} {sum(len(w) for w in single['validation_warnings'].values())}")
    print(f"{'Validation warnings (multi):':<35} {sum(len(w) for w in multi['validation_warnings'].values())}")

    print("\n" + "=" * w)


def main():
    print("=" * 60)
    print("IRS Pricing — Single vs Multi-Agent Benchmark")
    print("=" * 60)
    print(f"Input: {FIXTURE_PATH}")

    single_metrics = run_single_agent()
    multi_metrics = run_multi_agent()

    npv_comparison = compare_npvs(
        single_metrics["pricing_results"],
        multi_metrics["pricing_results"],
    )

    print_comparison(single_metrics, multi_metrics, npv_comparison)

    # Write JSON results
    output = {
        "single_agent": single_metrics,
        "multi_agent": multi_metrics,
        "npv_comparison": npv_comparison,
    }
    os.makedirs(os.path.dirname(os.path.abspath(OUTPUT_PATH)), exist_ok=True)
    with open(OUTPUT_PATH, "w") as f:
        json.dump(output, f, indent=2, default=str)
    print(f"\nFull results written to: {OUTPUT_PATH}")


if __name__ == "__main__":
    main()
