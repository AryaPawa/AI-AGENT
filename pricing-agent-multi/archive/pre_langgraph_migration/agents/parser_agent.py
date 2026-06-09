"""Parser specialist agent."""

from __future__ import annotations

import logging

from multi_agent.agents.base import BaseAgent
from multi_agent.prompts.parser_prompt import PARSER_SYSTEM_PROMPT
from multi_agent.tools.parser_tools import (
    PARSER_TOOL_SCHEMAS,
    identify_instruments,
    parse_excel_file,
)

_log = logging.getLogger(__name__)


class ParserAgent(BaseAgent):
    """Reads and classifies IRS instruments from an uploaded Excel file."""

    def __init__(self, model: str = "qwen2.5-coder:7b"):
        super().__init__(
            name="parser",
            system_prompt=PARSER_SYSTEM_PROMPT,
            tools=PARSER_TOOL_SCHEMAS,
            tool_dispatch={
                "parse_excel_file": parse_excel_file,
                "identify_instruments": identify_instruments,
            },
            model=model,
        )

    def run_parsing(self, file_path: str) -> dict:
        """Run the parser on a file, with deterministic fallbacks for skipped tool calls.

        qwen2.5-coder:7b sometimes calls parse_excel_file but skips identify_instruments,
        leaving proposed_models empty and causing the orchestrator to treat all instruments
        as unsupported. This method fills in any gaps after the LLM loop.

        Args:
            file_path: Absolute path to the input .xlsx file.

        Returns:
            Same structure as BaseAgent.run() with guaranteed 'instruments',
            'market_data', and 'proposed_models' keys under 'results'.
        """
        agent_result = self.run(f"Parse the file at: {file_path}")
        results = agent_result["results"]

        # Fallback: if LLM skipped parse_excel_file, call it directly.
        if "instruments" not in results:
            _log.warning("[parser] Fallback: LLM skipped parse_excel_file — calling directly")
            raw = parse_excel_file(path=file_path)
            if "error" not in raw:
                results["instruments"] = raw.get("instruments", [])
                results["market_data"] = raw.get("market_data", {})

        # Fallback: if LLM skipped identify_instruments, call it directly.
        if "proposed_models" not in results and results.get("instruments"):
            _log.warning("[parser] Fallback: LLM skipped identify_instruments — calling directly")
            ident = identify_instruments(instruments=results["instruments"])
            if "error" not in ident:
                results["proposed_models"] = ident.get("proposed_models", {})

        return agent_result

    def _absorb_result(self, tool_name: str, tool_result: dict, results: dict) -> None:
        """Extract structured data from parser tool results."""
        if tool_name == "parse_excel_file" and "error" not in tool_result:
            results["instruments"] = tool_result.get("instruments", [])
            results["market_data"] = tool_result.get("market_data", {})
        elif tool_name == "identify_instruments" and "error" not in tool_result:
            results["proposed_models"] = tool_result.get("proposed_models", {})
            results["instrument_ids"] = tool_result.get("ids", [])
            results["instrument_types"] = tool_result.get("types", [])
