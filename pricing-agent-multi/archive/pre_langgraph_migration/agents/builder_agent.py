"""Builder specialist agent.

Generates pricing model code for missing instrument types, self-tests it in a
sandbox, waits for human review, and saves approved code to pricing_lib/generated/.

Design note: run_build() implements the retry/review logic deterministically in
Python rather than relying on the LLM to decide retry counts — this is more
reliable given the 7B local model's tendency to skip tool calls. The class still
subclasses BaseAgent so it can be driven via the standard LLM loop in the future.
"""

from __future__ import annotations

import logging

from multi_agent.agents.base import BaseAgent
from multi_agent.tools.builder_tools import (
    BUILDER_TOOL_SCHEMAS,
    check_library,
    escalate_to_human,
    generate_model_package,
    request_human_review,
    run_sandbox_test,
    save_to_library,
)

_log = logging.getLogger(__name__)

_BUILDER_SYSTEM_PROMPT = """You are the Builder Agent — a code generation specialist for the derivatives pricing library.

When asked to build a model, call tools in this exact order:
1. generate_model_package — generate the Python function, unit tests, and math summary.
2. run_sandbox_test — run the tests in an isolated subprocess.
3. If tests fail and attempts < 3, call generate_model_package again with the failure output.
4. request_human_review — block until a human approves or rejects.
5. If approved, call save_to_library. If rejected and attempts < 3, regenerate from step 1.
6. If any retry limit is reached, call escalate_to_human.

Never skip a step. Never fabricate test results."""


class BuilderAgent(BaseAgent):
    """Generates, tests, reviews, and saves pricing model code for missing instruments."""

    MAX_SELF_TEST_ATTEMPTS: int = 3
    MAX_REVIEW_ATTEMPTS: int = 3

    def __init__(self, model: str = "qwen2.5-coder:7b"):
        super().__init__(
            name="builder",
            system_prompt=_BUILDER_SYSTEM_PROMPT,
            tools=BUILDER_TOOL_SCHEMAS,
            tool_dispatch={
                "generate_model_package": generate_model_package,
                "run_sandbox_test": run_sandbox_test,
                "request_human_review": request_human_review,
                "save_to_library": save_to_library,
                "escalate_to_human": escalate_to_human,
            },
            model=model,
        )

    # ------------------------------------------------------------------
    # Public entry points
    # ------------------------------------------------------------------

    def run_build(
        self,
        model_name: str,
        instrument_type: str,
        description: str = "",
    ) -> dict:
        """Run the full generate → test → review → save workflow.

        The retry logic is deterministic Python (not LLM-driven) for reliability.

        Args:
            model_name: Snake-case model identifier (e.g. "black_scholes_equity").
            instrument_type: Instrument category (e.g. "EQUITY_OPTION").
            description: Optional human-readable description for the LLM prompt.

        Returns:
            dict with "success" (bool), "model_name", and optional "review_id",
            "file_path", "error".
        """
        description = description or f"Pricing model for {instrument_type} instruments."
        rejection_reason: str | None = None

        for review_attempt in range(self.MAX_REVIEW_ATTEMPTS):
            # ── Step A + B: generate and self-test (with retries) ──────────
            pkg, test_result = self._generate_and_test(
                model_name, instrument_type, description,
                rejection_reason=rejection_reason,
            )
            if pkg is None:
                # escalate_to_human already called inside _generate_and_test
                return {
                    "success": False,
                    "model_name": model_name,
                    "error": f"Self-tests failed after {self.MAX_SELF_TEST_ATTEMPTS} attempts",
                }

            # ── Step C: request human review ────────────────────────────────
            _log.info("[builder] Requesting review for %s (review attempt %d/%d)",
                      model_name, review_attempt + 1, self.MAX_REVIEW_ATTEMPTS)
            review = request_human_review(
                model_name=model_name,
                function_code=pkg["function_code"],
                unit_tests=pkg["unit_tests"],
                math_summary=pkg.get("math_summary", ""),
                test_output=test_result.get("output", ""),
            )

            # ── Step D: handle review outcome ────────────────────────────────
            if review["decision"] == "approved":
                _log.info("[builder] %s approved (review_id=%s). Saving to library.",
                          model_name, review["review_id"])
                save_result = save_to_library(
                    model_name=model_name,
                    function_code=pkg["function_code"],
                    review_id=review["review_id"],
                )
                return {
                    "success": True,
                    "model_name": model_name,
                    "review_id": review["review_id"],
                    "file_path": save_result.get("file_path", ""),
                }

            # Rejected — feed reason back into next generate call
            rejection_reason = review.get("reason") or "No reason provided"
            _log.warning("[builder] %s rejected (attempt %d): %s",
                         model_name, review_attempt + 1, rejection_reason)

        # Exhausted review attempts
        escalate_to_human(
            reason=f"Rejected {self.MAX_REVIEW_ATTEMPTS} times. Last reason: {rejection_reason}",
            model_name=model_name,
        )
        return {
            "success": False,
            "model_name": model_name,
            "error": f"Rejected {self.MAX_REVIEW_ATTEMPTS} times without approval",
        }

    def _generate_only(
        self,
        model_name: str,
        instrument_type: str,
        description: str = "",
    ) -> dict:
        """Call generate_model_package directly without testing or review.

        Used in verification test 2 and for interactive debugging.

        Args:
            model_name: Model identifier.
            instrument_type: Instrument category.
            description: Optional description for the LLM.

        Returns:
            Package dict with "function_code", "unit_tests", "math_summary".
        """
        return generate_model_package(
            model_name=model_name,
            instrument_type=instrument_type,
            description=description or f"Pricing model for {instrument_type} instruments.",
        )

    # ------------------------------------------------------------------
    # Private helpers
    # ------------------------------------------------------------------

    def _generate_and_test(
        self,
        model_name: str,
        instrument_type: str,
        description: str,
        rejection_reason: str | None = None,
    ) -> tuple[dict | None, dict]:
        """Generate code and run sandbox tests, retrying up to MAX_SELF_TEST_ATTEMPTS.

        Args:
            model_name: Model to generate.
            instrument_type: Instrument category.
            description: LLM prompt description.
            rejection_reason: If set, passed to the first generate call.

        Returns:
            Tuple of (package_dict, test_result_dict), or (None, {}) on exhausted retries.
        """
        prior_failure: str | None = None
        current_rejection = rejection_reason  # only used on the first attempt

        for attempt in range(self.MAX_SELF_TEST_ATTEMPTS):
            _log.info("[builder] Generating %s (attempt %d/%d)",
                      model_name, attempt + 1, self.MAX_SELF_TEST_ATTEMPTS)

            pkg = generate_model_package(
                model_name=model_name,
                instrument_type=instrument_type,
                description=description,
                prior_failure=prior_failure,
                rejection_reason=current_rejection,
            )
            current_rejection = None  # only pass rejection reason on the first generate after a rejection

            if "error" in pkg and "function_code" not in pkg:
                _log.error("[builder] Code generation error on attempt %d: %s",
                           attempt + 1, pkg["error"])
                prior_failure = pkg["error"]
                continue

            _log.info("[builder] Running sandbox tests for %s (attempt %d)", model_name, attempt + 1)
            test_result = run_sandbox_test(
                function_code=pkg["function_code"],
                unit_tests=pkg["unit_tests"],
                model_name=model_name,
            )

            if test_result["passed"]:
                _log.info("[builder] Sandbox passed for %s on attempt %d", model_name, attempt + 1)
                return pkg, test_result

            _log.warning(
                "[builder] Sandbox FAILED for %s (attempt %d): %s",
                model_name, attempt + 1,
                (test_result.get("error") or test_result.get("output", ""))[:300],
            )
            prior_failure = test_result["output"] + "\n" + test_result.get("error", "")

        # All self-test attempts exhausted
        escalate_to_human(
            reason=(
                f"Self-tests failed after {self.MAX_SELF_TEST_ATTEMPTS} attempts. "
                f"Last error: {(prior_failure or '')[:500]}"
            ),
            model_name=model_name,
        )
        return None, {}
