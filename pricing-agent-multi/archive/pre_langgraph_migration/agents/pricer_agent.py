"""Pricer specialist agent."""

from __future__ import annotations

import json
import logging

from multi_agent.agents.base import BaseAgent

_log = logging.getLogger(__name__)
from multi_agent.prompts.pricer_prompt import PRICER_SYSTEM_PROMPT
from multi_agent.tools.pricer_tools import (
    PRICER_TOOL_SCHEMAS,
    bootstrap_curve,
    compute_dv01_tool,
    compute_key_rate_durations_tool,
    get_pricer_state,
    price_irs_tool,
    reset_pricer_state,
    validate_result_tool,
)


def _build_pricer_message(instruments: list[dict], market_data: dict) -> str:
    """Format instruments and market data as the initial user message for the Pricer."""
    return (
        "Price the following instruments using the market data provided.\n\n"
        f"MARKET DATA (par rates):\n{json.dumps(market_data, indent=2)}\n\n"
        f"INSTRUMENTS ({len(instruments)} total):\n{json.dumps(instruments, indent=2)}\n\n"
        "Follow your workflow: bootstrap_curve first, then for each instrument: "
        "price_irs_tool → compute_dv01_tool → compute_key_rate_durations_tool → validate_result_tool."
    )


class PricerAgent(BaseAgent):
    """Prices IRS instruments and computes Greeks via bump-and-reprice."""

    def __init__(self, model: str = "qwen2.5-coder:7b"):
        super().__init__(
            name="pricer",
            system_prompt=PRICER_SYSTEM_PROMPT,
            tools=PRICER_TOOL_SCHEMAS,
            tool_dispatch={
                "bootstrap_curve": bootstrap_curve,
                "price_irs_tool": price_irs_tool,
                "compute_dv01_tool": compute_dv01_tool,
                "compute_key_rate_durations_tool": compute_key_rate_durations_tool,
                "validate_result_tool": validate_result_tool,
            },
            model=model,
        )

    def run_pricing(self, instruments: list[dict], market_data: dict) -> dict:
        """Run the pricer on a set of instruments.

        Resets module-level state, formats the initial message, runs the LLM loop,
        then extracts structured results from the accumulated tool state.

        After the LLM loop, a deterministic fallback prices any instruments the LLM
        skipped — qwen2.5-coder:7b sometimes omits price_irs_tool despite explicit
        prompting, which leaves pricing_results empty and breaks the reporter.

        Args:
            instruments: List of instrument dicts from the Parser.
            market_data: Dict of tenor→rate from the Parser.

        Returns:
            Same structure as BaseAgent.run() plus structured results under 'results'.
        """
        reset_pricer_state()
        message = _build_pricer_message(instruments, market_data)
        agent_result = self.run(message, max_iterations=30)

        state = get_pricer_state()

        # Guarantee the curve exists even if the LLM skipped bootstrap_curve.
        if state["curve"] is None:
            _log.warning("[pricer] Fallback: LLM skipped bootstrap_curve — calling directly")
            bootstrap_curve(par_rates=market_data)
            state = get_pricer_state()

        # Price any instruments the LLM skipped, in the required order.
        for inst in instruments:
            iid = inst["id"]
            if iid not in state["pricing_results"]:
                _log.warning("[pricer] Fallback: LLM skipped price_irs_tool for %s — calling directly", iid)
                price_irs_tool(instrument_id=iid, instrument_data=inst)
            if iid not in state["greeks"]:
                compute_dv01_tool(instrument_id=iid, instrument_data=inst)
                compute_key_rate_durations_tool(instrument_id=iid, instrument_data=inst)
            if iid not in state["validation_log"]:
                validate_result_tool(instrument_id=iid, instrument_data=inst)

        state = get_pricer_state()
        agent_result["results"].update({
            "pricing_results": state["pricing_results"],
            "greeks": state["greeks"],
            "validation_log": state["validation_log"],
            "curve": state["curve"],
        })
        return agent_result

    def _absorb_result(self, tool_name: str, tool_result: dict, results: dict) -> None:
        # Results are accumulated in _pricer_state by the tool functions themselves.
        # We pull them all out at the end in run_pricing() via get_pricer_state().
        pass
