"""
End-to-end demo: generates the sample Excel, runs the agent, prints results.

Usage (from pricing-agent/ directory):
    python examples/run_sample.py

Prerequisites:
    1. Install Ollama and pull the model:  ollama pull qwen2.5-coder:7b
    2. Start Ollama:                       ollama serve
    3. Install Python deps:                pip install -r requirements.txt

Outputs:
    outputs/results.xlsx  — Excel pricing report
    outputs/report.pdf    — PDF pricing report
"""

import logging
import os
import sys

# Ensure the project root is on the path when running from any directory.
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    datefmt="%H:%M:%S",
)

from tests.fixtures.build_sample import build_sample
from agent.orchestrator import run_agent


def main():
    print("=" * 60)
    print("IRS Pricing Agent — End-to-End Demo")
    print("=" * 60)

    # Generate the sample input file.
    print("\n[1/2] Generating sample input file...")
    sample_path = build_sample()
    print(f"      Input file: /Users/ahaanshah/Downloads/test_mixed_instruments.xlsx")

    # Run the agent.
    print("\n[2/2] Running agent...\n")
    try:
        result = run_agent(input_file=sample_path)
    except ConnectionError as e:
        print(f"\nERROR: {e}")
        sys.exit(1)
    except Exception as e:
        print(f"\nUnexpected error: {e}")
        raise

    print("\n" + "=" * 60)
    print("AGENT FINAL MESSAGE")
    print("=" * 60)
    print(result["final_message"])

    print("\n" + "=" * 60)
    print(f"Total LLM iterations: {len([m for m in result['history'] if m.get('role') == 'tool'])}")
    print("Check outputs/results.xlsx and outputs/report.pdf for the full report.")


if __name__ == "__main__":
    main()
