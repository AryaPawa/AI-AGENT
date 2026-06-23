"""Builder node — generates, tests, and gets human review for a missing pricing model.

Handles one model per invocation. The graph loops back to library_check after each
build, so the builder is re-entered until no missing models remain.

Build lifecycle per model:
  1. generate_model_package  — LLM writes Python code + tests + math summary
  2. run_sandbox_test        — pytest in isolated subprocess (up to MAX_SELF_TEST_ATTEMPTS)
  3. request_human_review    — blocks until approved/rejected via HTTP or file poll
  4. save_to_library         — writes to pricing_lib/generated/ and updates registry.json

If any stage exhausts its retries, escalate_to_human() is called and the model is
skipped (instruments that need it are added to skipped_instruments).
"""

from __future__ import annotations

import datetime
import fcntl
import json
import logging
import os
import shutil
import subprocess
import tempfile
import threading
import time
import uuid
from datetime import datetime as _dt
from http.server import BaseHTTPRequestHandler, HTTPServer
from typing import Any

from langchain_core.tools import tool

from multi_agent.state import PricingState

_log = logging.getLogger(__name__)

MAX_SELF_TEST_ATTEMPTS = 3   # LLM retries before escalating to human
MAX_REVIEW_ATTEMPTS    = 3   # Human rejections before escalating


# ── Internal helpers ──────────────────────────────────────────────────────────

def _project_root() -> str:
    """Return the pricing-agent-multi project root (3 levels up from this file)."""
    return os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _read_pricers_context() -> str:
    """Read pricing_lib/pricers.py for LLM context (first 80 lines only)."""
    path = os.path.join(_project_root(), "pricing_lib", "pricers.py")
    try:
        with open(path) as f:
            lines = f.readlines()
        return "".join(lines[:80])
    except Exception:
        return "# pricing_lib/pricers.py not readable"


def _parse_json_response(content: str, model_name: str) -> dict:
    """Extract a JSON object with the three required keys from an LLM response.

    Handles markdown code fences, bare JSON objects, and partial responses.
    """
    import re

    required = {"function_code", "unit_tests", "math_summary"}

    def _try(text: str) -> dict | None:
        text = text.strip()
        if not text:
            return None
        try:
            obj = json.loads(text)
            if required.issubset(obj):
                return obj
        except json.JSONDecodeError:
            pass
        return None

    for block in re.findall(r"```(?:json)?\s*(.*?)```", content, re.DOTALL):
        result = _try(block)
        if result:
            return result

    result = _try(content)
    if result:
        return result

    try:
        start = content.index("{")
        end = content.rindex("}") + 1
        result = _try(content[start:end])
        if result:
            return result
    except ValueError:
        pass

    _log.warning("[builder] Could not parse JSON from LLM response for %s", model_name)
    return {
        "error": "Failed to parse model package from LLM response",
        "function_code": (
            f"# Auto-generation failed for {model_name}\n"
            f"def {model_name}(**kwargs) -> dict:\n"
            f"    raise NotImplementedError('{model_name} not yet implemented')\n"
        ),
        "unit_tests": f"# Tests could not be generated for {model_name}\n",
        "math_summary": "Code generation failed — response did not contain valid JSON.",
        "raw_response": content[:500],
    }


# ── Tools ─────────────────────────────────────────────────────────────────────

@tool
def generate_model_package(
    model_name: str,
    instrument_type: str,
    description: str,
    prior_failure: str | None = None,
    rejection_reason: str | None = None,
) -> dict:
    """Generate Python pricing model code, unit tests, and a math summary via LLM.

    Makes exactly one LLM call per invocation. Retries are handled by builder_node.

    Args:
        model_name: Snake-case model identifier (e.g. "black_scholes_equity").
        instrument_type: Instrument category string (e.g. "EQUITY_OPTION").
        description: Human-readable description passed verbatim to the LLM.
        prior_failure: Pytest output from the previous failed self-test, if any.
        rejection_reason: Reviewer rejection feedback from the previous attempt.

    Returns dict with "function_code", "unit_tests", "math_summary"; or "error" on failure.
    """
    from langchain_core.messages import HumanMessage, SystemMessage
    from multi_agent.llm import get_llm

    system_prompt = f"""You are a quantitative finance engineer generating Python pricing model code
for a professional derivatives pricing library.

RULES:
1. The function signature must be: def {model_name}(**kwargs) -> dict
2. The return dict must always contain "value" (float) and "inputs" (dict of what was passed in). Include additional fields as appropriate (e.g. "delta", "gamma", "vega").
3. The docstring must contain: (a) model name and asset class, (b) the core mathematical formula in plain text (not LaTeX), (c) each parameter described, (d) assumptions and known limitations.
4. Use only Python standard library + numpy + scipy. No QuantLib, no pandas.
5. Include no file I/O, no network calls, no global state.
6. The unit test file must import the function with:
   from pricing_lib.generated.{model_name} import {model_name}
7. Tests must cover: (a) a known analytic result, (b) a put-call parity or equivalent consistency check, (c) boundary conditions.

Return ONLY a valid JSON object — no prose before or after — with exactly these three string keys:
{{
  "function_code": "<complete Python source as a single string>",
  "unit_tests": "<complete pytest file as a single string>",
  "math_summary": "<plain-English paragraph suitable for a quant reviewer>"
}}"""

    pricers_ctx = _read_pricers_context()
    user_parts = [
        f"Generate a pricing model package for:",
        f"  model_name:       {model_name}",
        f"  instrument_type:  {instrument_type}",
        f"  description:      {description or '(none provided)'}",
        "",
        "Reference return style from the existing library (match this dict structure):",
        pricers_ctx,
    ]
    if prior_failure:
        user_parts += ["", f"PREVIOUS SELF-TEST FAILURE — fix these issues:\n{prior_failure[:1500]}"]
    if rejection_reason:
        user_parts += ["", f"REVIEWER REJECTION REASON — address this in the new version:\n{rejection_reason[:800]}"]

    user_message = "\n".join(user_parts)

    try:
        llm = get_llm()
        response = llm.invoke([
            SystemMessage(content=system_prompt),
            HumanMessage(content=user_message),
        ])
        return _parse_json_response(response.content, model_name)
    except Exception as e:
        return {"error": f"generate_model_package LLM call failed: {e}"}


@tool
def run_sandbox_test(
    function_code: str,
    unit_tests: str,
    model_name: str | None = None,
) -> dict:
    """Run unit tests in a sandboxed subprocess with a 30-second timeout.

    Writes function_code to a temp directory, then runs pytest. The temp directory
    is always cleaned up in the finally block.

    Args:
        function_code: Complete Python source for the model function.
        unit_tests: Complete pytest source file.
        model_name: If provided, sets up the pricing_lib.generated.{model_name}
                    import path that generated tests expect.

    Returns dict with "passed" (bool), "output" (str), "error" (str).
    """
    sandbox_id = uuid.uuid4().hex[:8]
    temp_dir = os.path.join(tempfile.gettempdir(), f"pricing_sandbox_{sandbox_id}")

    try:
        os.makedirs(temp_dir, exist_ok=True)
        with open(os.path.join(temp_dir, "tmp_model.py"), "w") as f:
            f.write(function_code)

        if model_name:
            gen_dir = os.path.join(temp_dir, "pricing_lib", "generated")
            os.makedirs(gen_dir, exist_ok=True)
            for init_path in (
                os.path.join(temp_dir, "pricing_lib", "__init__.py"),
                os.path.join(gen_dir, "__init__.py"),
            ):
                open(init_path, "w").close()
            with open(os.path.join(gen_dir, f"{model_name}.py"), "w") as f:
                f.write(function_code)

        test_path = os.path.join(temp_dir, "test_model.py")
        with open(test_path, "w") as f:
            f.write(unit_tests)

        proc = subprocess.run(
            ["python", "-m", "pytest", test_path, "-v", "--tb=short", "-q"],
            capture_output=True,
            text=True,
            timeout=30,
            env={"PATH": os.environ.get("PATH", ""), "PYTHONPATH": temp_dir},
            cwd=temp_dir,
        )
        output = proc.stdout + proc.stderr
        passed = proc.returncode == 0
        return {"passed": passed, "output": output, "error": proc.stderr if not passed else ""}

    except subprocess.TimeoutExpired:
        return {"passed": False, "output": "", "error": "Test timed out after 30 seconds"}
    except Exception as e:
        return {"passed": False, "output": "", "error": str(e)}
    finally:
        shutil.rmtree(temp_dir, ignore_errors=True)


@tool
def request_human_review(
    model_name: str,
    function_code: str,
    unit_tests: str,
    math_summary: str,
    test_output: str,
    review_dir: str | None = None,
    http_port: int = 8765,
) -> dict:
    """Write a review request file and block until a human approves or rejects.

    Starts a background HTTP thread on port 8765. Falls back to file-polling if
    the port is already in use (write {filename}_decision.json with
    {"decision": "approved"} or {"decision": "rejected", "reason": "..."}).

    Polls every 5 seconds with a 48-hour timeout.

    Args:
        model_name: Model being reviewed.
        function_code: Generated Python source.
        unit_tests: Generated pytest source.
        math_summary: Plain-English model explanation.
        test_output: Output from the passing self-test run.
        review_dir: Directory for review files (default: project_root/review_queue).
        http_port: Port for the HTTP review listener.

    Returns dict with "review_id", "decision" ("approved"/"rejected"), "reason" (str).
    """
    review_id = str(uuid.uuid4())
    timestamp = _dt.now().strftime("%Y%m%d_%H%M%S")
    filename = f"{model_name}_{timestamp}.json"

    if review_dir is None:
        review_dir = os.path.join(_project_root(), "review_queue")
    os.makedirs(review_dir, exist_ok=True)

    review_path = os.path.join(review_dir, filename)
    with open(review_path, "w") as f:
        json.dump({
            "review_id":    review_id,
            "model_name":   model_name,
            "function_code": function_code,
            "unit_tests":   unit_tests,
            "math_summary": math_summary,
            "test_output":  test_output,
            "created_at":   _dt.now().isoformat(),
        }, f, indent=2)

    decision_event = threading.Event()
    review_result: dict[str, Any] = {"decision": None, "reason": ""}

    class _ReviewHandler(BaseHTTPRequestHandler):
        def do_POST(self) -> None:
            if f"/review/{review_id}/approve" in self.path:
                review_result["decision"] = "approved"
                decision_event.set()
                self._respond(200, "Approved — thank you.")
            elif f"/review/{review_id}/reject" in self.path:
                length = int(self.headers.get("Content-Length", 0))
                body = self.rfile.read(length) if length else b"{}"
                try:
                    review_result["reason"] = json.loads(body).get("reason", "")
                except Exception:
                    review_result["reason"] = body.decode(errors="replace")
                review_result["decision"] = "rejected"
                decision_event.set()
                self._respond(200, "Rejected — feedback recorded.")
            else:
                self._respond(404, "Unknown endpoint.")

        def _respond(self, code: int, msg: str) -> None:
            self.send_response(code)
            self.end_headers()
            self.wfile.write(msg.encode())

        def log_message(self, fmt: str, *args: Any) -> None:
            pass  # suppress default HTTP logging

    server: HTTPServer | None = None
    try:
        server = HTTPServer(("", http_port), _ReviewHandler)
        threading.Thread(target=server.serve_forever, daemon=True).start()
    except OSError:
        _log.warning("[builder] Port %d in use — falling back to file-poll for review", http_port)

    border = "═" * 50
    print(f"\n{border}")
    print(f"REVIEW REQUIRED: {model_name}")
    print(f"Review ID : {review_id}")
    print(f"File      : {review_path}")
    print()
    print(f"To APPROVE: POST http://localhost:{http_port}/review/{review_id}/approve")
    print(f"To REJECT:  POST http://localhost:{http_port}/review/{review_id}/reject")
    print('            Body: {"reason": "your feedback here"}')
    print(f"{border}\n")

    decision_file = review_path.replace(".json", "_decision.json")
    start = time.time()
    timeout = 48 * 3600  # 48-hour window for human review

    while True:
        if decision_event.wait(timeout=5):
            break
        if os.path.exists(decision_file):
            try:
                with open(decision_file) as f:
                    data = json.load(f)
                review_result["decision"] = data.get("decision", "rejected")
                review_result["reason"]   = data.get("reason", "")
                break
            except Exception:
                pass
        if time.time() - start > timeout:
            raise TimeoutError(f"Human review for {model_name} timed out after 48 hours")

    if server:
        server.shutdown()

    return {
        "review_id": review_id,
        "decision":  review_result["decision"],
        "reason":    review_result["reason"],
    }


@tool
def save_to_library(
    model_name: str,
    function_code: str,
    review_id: str = "",
) -> dict:
    """Write approved model code to pricing_lib/generated/ and update registry.json.

    Uses fcntl.flock to prevent registry corruption if two build jobs run concurrently.

    Args:
        model_name: Name of the model (used as filename stem).
        function_code: Approved Python source.
        review_id: Review ID to record in the registry.

    Returns dict with "status", "model_name", "file_path".
    """
    gen_dir = os.path.join(_project_root(), "pricing_lib", "generated")
    os.makedirs(gen_dir, exist_ok=True)

    init_path = os.path.join(gen_dir, "__init__.py")
    if not os.path.exists(init_path):
        open(init_path, "w").close()

    model_path = os.path.join(gen_dir, f"{model_name}.py")
    with open(model_path, "w") as f:
        f.write(function_code)
    _log.info("[builder] Saved %s → %s", model_name, model_path)

    registry_path = os.path.join(gen_dir, "registry.json")
    with open(registry_path, "a+") as f:
        fcntl.flock(f, fcntl.LOCK_EX)
        try:
            f.seek(0)
            raw = f.read().strip()
            registry: list[dict] = json.loads(raw) if raw else []
            registry = [e for e in registry if e.get("model_name") != model_name]
            registry.append({
                "model_name":  model_name,
                "approved_at": _dt.now().isoformat(),
                "review_id":   review_id or str(uuid.uuid4()),
                "file_path":   model_path,
            })
            f.seek(0)
            f.truncate()
            json.dump(registry, f, indent=2)
        finally:
            fcntl.flock(f, fcntl.LOCK_UN)

    return {"status": "ok", "model_name": model_name, "file_path": model_path}


@tool
def escalate_to_human(reason: str, model_name: str = "unknown") -> dict:
    """Write an escalation record and print an alert when automated attempts are exhausted.

    Args:
        reason: Description of why escalation is needed.
        model_name: Name of the model that failed.

    Returns dict with "status", "model_name", "path".
    """
    esc_dir = os.path.join(_project_root(), "escalations")
    os.makedirs(esc_dir, exist_ok=True)

    timestamp = _dt.now().strftime("%Y%m%d_%H%M%S")
    esc_path = os.path.join(esc_dir, f"{model_name}_{timestamp}.json")
    with open(esc_path, "w") as f:
        json.dump({
            "model_name":   model_name,
            "reason":       reason,
            "escalated_at": _dt.now().isoformat(),
        }, f, indent=2)

    print(f"\n{'!' * 50}")
    print(f"ESCALATION: {model_name}")
    print(f"Reason  : {reason}")
    print(f"Written : {esc_path}")
    print(f"{'!' * 50}\n")

    _log.error("[builder] Escalated %s: %s", model_name, reason)
    return {"status": "escalated", "model_name": model_name, "path": esc_path}


# ── Node ──────────────────────────────────────────────────────────────────────

def builder_node(state: PricingState) -> dict:
    """Build one missing model per invocation. Graph loops back until all are built."""
    if not state.get("missing_models"):
        return {}

    model_name = state["missing_models"][0]
    instrument = _find_instrument_for_model(
        state["instruments"], state["proposed_models"], model_name
    )

    # Phase 1: generate + self-test (up to MAX_SELF_TEST_ATTEMPTS)
    self_test_attempts = 0
    last_failure: str | None = None
    pkg: dict = {}

    while self_test_attempts < MAX_SELF_TEST_ATTEMPTS:
        pkg = generate_model_package.invoke({
            "model_name":      model_name,
            "instrument_type": instrument.get("type", "UNKNOWN"),
            "description":     f"Pricing model for {instrument.get('type', 'UNKNOWN')}",
            "prior_failure":   last_failure,
        })
        if "error" in pkg:
            return _skip_model(state, model_name, f"generation_failed: {pkg['error']}")

        test_result = run_sandbox_test.invoke({
            "function_code": pkg["function_code"],
            "unit_tests":    pkg["unit_tests"],
            "model_name":    model_name,
        })
        if test_result.get("passed"):
            break
        self_test_attempts += 1
        last_failure = test_result.get("output", "")
    else:
        # else clause: loop completed without break → all attempts failed
        escalate_to_human.invoke({
            "reason":     f"{model_name} failed self-test {MAX_SELF_TEST_ATTEMPTS} times",
            "model_name": model_name,
        })
        return _skip_model(state, model_name, "self_test_failed")

    # Phase 2: human review (up to MAX_REVIEW_ATTEMPTS)
    review_attempts = 0
    while review_attempts < MAX_REVIEW_ATTEMPTS:
        review = request_human_review.invoke({
            "model_name":    model_name,
            "function_code": pkg["function_code"],
            "unit_tests":    pkg["unit_tests"],
            "math_summary":  pkg.get("math_summary", ""),
            "test_output":   test_result.get("output", ""),
        })
        if review.get("approved") or review.get("decision") == "approved":
            save_to_library.invoke({
                "model_name":    model_name,
                "function_code": pkg["function_code"],
                "review_id":     review.get("review_id", ""),
            })
            break
        review_attempts += 1
        last_failure = f"Reviewer rejected: {review.get('reason', '')}"
        pkg = generate_model_package.invoke({
            "model_name":       model_name,
            "instrument_type":  instrument.get("type", "UNKNOWN"),
            "description":      f"Pricing model for {instrument.get('type', 'UNKNOWN')}",
            "prior_failure":    last_failure,
        })
    else:
        # else clause: loop completed without break → all review attempts rejected
        escalate_to_human.invoke({
            "reason":     f"{model_name} rejected by reviewer {MAX_REVIEW_ATTEMPTS} times",
            "model_name": model_name,
        })
        return _skip_model(state, model_name, "review_rejected")

    updated_missing = [m for m in state["missing_models"] if m != model_name]
    return {
        "missing_models": updated_missing,
        "build_jobs": state["build_jobs"] + [{
            "model_name": model_name,
            "status":     "approved",
            "attempts":   self_test_attempts + 1,
        }],
        "handoff_log": state["handoff_log"] + [{
            "node":      "builder",
            "timestamp": datetime.datetime.now(datetime.timezone.utc).isoformat(),
            "summary":   f"Built and approved {model_name}",
        }],
    }


def _find_instrument_for_model(
    instruments: list[dict], proposed_models: dict[str, str], model_name: str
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
        "missing_models":      [m for m in state["missing_models"] if m != model_name],
        "skipped_instruments": state["skipped_instruments"] + affected,
        "build_jobs": state["build_jobs"] + [{"model_name": model_name, "status": reason}],
        "handoff_log": state["handoff_log"] + [{
            "node":      "builder",
            "timestamp": datetime.datetime.now(datetime.timezone.utc).isoformat(),
            "summary":   f"Skipped {model_name}: {reason}",
        }],
    }
