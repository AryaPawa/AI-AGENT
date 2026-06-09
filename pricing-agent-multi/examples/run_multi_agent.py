"""
End-to-end demo: runs the multi-agent IRS pricing workflow.

Usage (from pricing-agent-multi/ directory):
    python examples/run_multi_agent.py [path/to/input.xlsx]

Prerequisites:
    1. Install Ollama and pull the model:  ollama pull qwen2.5-coder:7b
    2. Start Ollama:                       ollama serve
    3. Install Python deps:                pip install -r requirements.txt

Outputs:
    outputs/results.xlsx    — Excel pricing report
    outputs/report.pdf      — PDF pricing report
    handoff_log.json        — Structured handoff log (JSON)
"""

import logging
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    datefmt="%H:%M:%S",
)

from multi_agent.orchestrator import run_orchestrator

_SCRIPT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def main():
    file_path = sys.argv[1] if len(sys.argv) > 1 else os.path.join(_SCRIPT_DIR, "tests/fixtures/sample_irs.xlsx")

    print("=" * 60)
    print("IRS Pricing Agent — Multi-Agent Demo")
    print("=" * 60)
    print(f"Input file: {file_path}\n")

    try:
        result = run_orchestrator(
            file_path,
            excel_output=os.path.join(_SCRIPT_DIR, "outputs", "results.xlsx"),
            pdf_output=os.path.join(_SCRIPT_DIR, "outputs", "report.pdf"),
            log_path=os.path.join(_SCRIPT_DIR, "handoff_log.json"),
        )
    except ConnectionError as e:
        print(f"\nERROR: {e}")
        sys.exit(1)
    except Exception as e:
        print(f"\nUnexpected error: {e}")
        raise

    print("\n" + "=" * 60)
    print(f"Request {result.id}: {result.state.value}")
    print("=" * 60)

    if result.output_files:
        print("\nOutput files:")
        for tool_name, path in result.output_files.items():
            print(f"  {path}")

    print("\nToken usage by agent:")
    by_agent = result.token_usage.get("by_agent", {})
    for agent, usage in by_agent.items():
        print(
            f"  {agent:10s}: {usage['prompt']:5d} prompt + {usage['completion']:5d} completion "
            f"({usage['calls']} call(s))"
        )
    print(
        f"  {'TOTAL':10s}: {result.token_usage['total_prompt']:5d} prompt + "
        f"{result.token_usage['total_completion']:5d} completion"
    )

    print("\nHandoff log:")
    for h in result.handoff_log:
        print(
            f"  [{h.timestamp.strftime('%H:%M:%S')}] "
            f"{h.from_agent} → {h.to_agent}: {h.payload_summary}"
        )

    if result.pricing_results:
        print("\nPricing summary:")
        for iid, r in result.pricing_results.items():
            warns = result.validation_log.get(iid, [])
            dv01 = result.greeks.get(iid, {}).get("dv01", "N/A")
            status = "OK" if not warns else f"{len(warns)} warning(s)"
            print(
                f"  {iid}: NPV={r['npv']:>12,.2f}  DV01={dv01:>8.2f}  [{status}]"
            )
        if any(result.validation_log.values()):
            print("\nValidation warnings:")
            for iid, warns in result.validation_log.items():
                for w in warns:
                    print(f"  [{iid}] {w}")


if __name__ == "__main__":
    main()
