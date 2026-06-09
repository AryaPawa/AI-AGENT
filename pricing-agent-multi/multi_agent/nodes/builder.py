"""Builder node — generates, tests, and gets human review for a missing model.

Handles one model per invocation. The graph loops back to library_check
after each build, so the builder is re-entered if more models remain.
"""

from __future__ import annotations

import datetime

from multi_agent.state import PricingState

MAX_SELF_TEST_ATTEMPTS = 3
MAX_REVIEW_ATTEMPTS = 3


def builder_node(state: PricingState) -> dict:
    from multi_agent.tools.builder_tools import (
        escalate_to_human,
        generate_model_package,
        request_human_review,
        run_sandbox_test,
        save_to_library,
    )

    if not state.get("missing_models"):
        return {}

    model_name = state["missing_models"][0]
    instrument = _find_instrument_for_model(state["instruments"], state["proposed_models"], model_name)

    self_test_attempts = 0
    last_failure: str | None = None
    pkg: dict = {}

    while self_test_attempts < MAX_SELF_TEST_ATTEMPTS:
        pkg = generate_model_package.invoke({
            "model_name": model_name,
            "instrument_type": instrument.get("type", "UNKNOWN"),
            "description": f"Pricing model for {instrument.get('type', 'UNKNOWN')}",
            "prior_failure": last_failure,
        })
        if "error" in pkg:
            return _skip_model(state, model_name, f"generation_failed: {pkg['error']}")

        test_result = run_sandbox_test.invoke({
            "function_code": pkg["function_code"],
            "unit_tests": pkg["unit_tests"],
            "model_name": model_name,
        })
        if test_result.get("passed"):
            break
        self_test_attempts += 1
        last_failure = test_result.get("output", "")
    else:
        escalate_to_human.invoke({
            "reason": f"{model_name} failed self-test {MAX_SELF_TEST_ATTEMPTS} times",
            "model_name": model_name,
        })
        return _skip_model(state, model_name, "self_test_failed")

    review_attempts = 0
    while review_attempts < MAX_REVIEW_ATTEMPTS:
        review = request_human_review.invoke({
            "model_name": model_name,
            "function_code": pkg["function_code"],
            "unit_tests": pkg["unit_tests"],
            "math_summary": pkg.get("math_summary", ""),
            "test_output": test_result.get("output", ""),
        })
        if review.get("approved") or review.get("decision") == "approved":
            save_to_library.invoke({
                "model_name": model_name,
                "function_code": pkg["function_code"],
                "review_id": review.get("review_id", ""),
            })
            break
        review_attempts += 1
        last_failure = f"Reviewer rejected: {review.get('reason', '')}"
        pkg = generate_model_package.invoke({
            "model_name": model_name,
            "instrument_type": instrument.get("type", "UNKNOWN"),
            "description": f"Pricing model for {instrument.get('type', 'UNKNOWN')}",
            "prior_failure": last_failure,
        })
    else:
        escalate_to_human.invoke({
            "reason": f"{model_name} rejected by reviewer {MAX_REVIEW_ATTEMPTS} times",
            "model_name": model_name,
        })
        return _skip_model(state, model_name, "review_rejected")

    updated_missing = [m for m in state["missing_models"] if m != model_name]
    return {
        "missing_models": updated_missing,
        "build_jobs": state["build_jobs"] + [{
            "model_name": model_name,
            "status": "approved",
            "attempts": self_test_attempts + 1,
        }],
        "handoff_log": state["handoff_log"] + [{
            "node": "builder",
            "timestamp": datetime.datetime.utcnow().isoformat(),
            "summary": f"Built and approved {model_name}",
        }],
    }


def _find_instrument_for_model(
    instruments: list, proposed_models: dict, model_name: str
) -> dict:
    for inst in instruments:
        if proposed_models.get(inst["id"]) == model_name:
            return inst
    return {"type": "UNKNOWN", "id": "unknown"}


def _skip_model(state: PricingState, model_name: str, reason: str) -> dict:
    affected = [
        i["id"] for i in state["instruments"]
        if state["proposed_models"].get(i["id"]) == model_name
    ]
    return {
        "missing_models": [m for m in state["missing_models"] if m != model_name],
        "skipped_instruments": state["skipped_instruments"] + affected,
        "build_jobs": state["build_jobs"] + [{"model_name": model_name, "status": reason}],
        "handoff_log": state["handoff_log"] + [{
            "node": "builder",
            "timestamp": datetime.datetime.utcnow().isoformat(),
            "summary": f"Skipped {model_name}: {reason}",
        }],
    }
