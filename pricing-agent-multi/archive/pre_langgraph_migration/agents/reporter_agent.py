"""Reporter specialist agent."""

from __future__ import annotations

from pricing_lib.curves import Curve

from multi_agent.agents.base import BaseAgent
from multi_agent.prompts.reporter_prompt import REPORTER_SYSTEM_PROMPT
from multi_agent.tools.reporter_tools import (
    REPORTER_TOOL_SCHEMAS,
    generate_pdf_report,
    set_reporter_state,
    write_excel_output,
)


class ReporterAgent(BaseAgent):
    """Generates Excel and PDF reports from completed pricing results."""

    def __init__(self, model: str = "qwen2.5-coder:7b"):
        super().__init__(
            name="reporter",
            system_prompt=REPORTER_SYSTEM_PROMPT,
            tools=REPORTER_TOOL_SCHEMAS,
            tool_dispatch={
                "write_excel_output": write_excel_output,
                "generate_pdf_report": generate_pdf_report,
            },
            model=model,
        )

    def run_reporting(
        self,
        instruments: list[dict],
        pricing_results: dict,
        greeks: dict,
        validation_log: dict,
        curve: Curve,
        skipped_instruments: list[dict] | None = None,
    ) -> dict:
        """Run the reporter.

        Pre-populates the reporter state so tools don't need data in their arguments,
        then runs the LLM loop which only decides the output paths.
        """
        set_reporter_state(instruments, pricing_results, greeks, validation_log, curve,
                           skipped_instruments=skipped_instruments or [])
        message = (
            "Call write_excel_output with output_path='outputs/results.xlsx', "
            "then call generate_pdf_report with output_path='outputs/report.pdf'."
        )
        return self.run(message, max_iterations=10)

    def _absorb_result(self, tool_name: str, tool_result: dict, results: dict) -> None:
        if "error" not in tool_result and "path" in tool_result:
            results.setdefault("output_files", {})[tool_name] = tool_result["path"]
