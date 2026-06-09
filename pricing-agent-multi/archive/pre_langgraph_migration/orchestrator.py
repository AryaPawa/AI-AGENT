"""Hardcoded orchestrator: routes Parser → Builder → Pricer → Reporter in sequence.

Deterministic routing, no LLM in the orchestrator.
The orchestrator holds PricingRequest state, delegates to specialists,
logs every handoff, and tracks token usage per agent.
"""

from __future__ import annotations

import logging
from datetime import datetime

from multi_agent.agents.builder_agent import BuilderAgent
from multi_agent.agents.parser_agent import ParserAgent
from multi_agent.agents.pricer_agent import PricerAgent
from multi_agent.agents.reporter_agent import ReporterAgent
from multi_agent.logging_utils import log_handoff, merge_tokens, reset_log
from multi_agent.state import HandoffRecord, PricingRequest, RequestState, generate_request_id
from multi_agent.tools.builder_tools import check_library

logger = logging.getLogger(__name__)

# Models that the Pricer agent can handle in this prototype.
# Non-IRS instruments that have models built by the Builder will be
# tracked in build_jobs but skipped at pricing time.
_PRICEABLE_TYPES: frozenset[str] = frozenset({"IRS"})


def run_orchestrator(
    file_path: str,
    excel_output: str = "outputs/results.xlsx",
    pdf_output: str = "outputs/report.pdf",
    log_path: str = "handoff_log.json",
    model: str = "qwen2.5-coder:7b",
) -> PricingRequest:
    """Run the full multi-agent pricing workflow.

    Sequence:
      1. Parser   — reads file, classifies instruments, proposes models
      2. User confirmation (CLI)
      3. Check library — identify missing models
      4. Builder  — generates code for each missing model (one at a time)
      5. Pricer   — bootstraps curve, prices IRS, computes Greeks, validates
      6. Reporter — writes Excel + PDF

    Args:
        file_path: Path to the input .xlsx file.
        excel_output: Destination for the Excel report.
        pdf_output: Destination for the PDF report.
        log_path: Path for the JSON handoff log.
        model: Ollama model name.

    Returns:
        Completed PricingRequest.
    """
    reset_log(log_path)
    request = PricingRequest(
        id=generate_request_id(),
        uploaded_file=file_path,
    )
    logger.info("Orchestrator started. Request %s | file=%s", request.id, file_path)

    # ------------------------------------------------------------------
    # Phase 1: Parse
    # ------------------------------------------------------------------
    parser_result = _run_parser(request, file_path, model)
    if parser_result["error"] and not request.instruments:
        _fail(request, f"Parser failed: {parser_result['final_message']}")
        return request

    # ------------------------------------------------------------------
    # Phase 2: User confirmation
    # ------------------------------------------------------------------
    # All instruments with a proposed model are "supported" (builder can generate
    # missing ones). Only instruments with no known model type are truly unsupported.
    supported = [i for i in request.instruments if i["id"] in request.proposed_models]
    unsupported = [i for i in request.instruments if i["id"] not in request.proposed_models]

    # Identify which supported instruments need the builder vs. which are already
    # in the library, for display purposes only.
    in_library = [
        i for i in supported
        if check_library(request.proposed_models[i["id"]])
    ]
    needs_build = [
        i for i in supported
        if not check_library(request.proposed_models[i["id"]])
    ]

    request.state = RequestState.AWAITING_USER_CONFIRMATION
    print(f"\nFound {len(request.instruments)} instrument(s):")
    for inst in request.instruments:
        iid = inst["id"]
        model_name = request.proposed_models.get(iid, "—")
        lib_status = "in library" if check_library(model_name) else "needs build"
        print(
            f"  {iid}: {inst['type']} | "
            f"notional={inst['notional']:,.0f} | "
            f"fixed_rate={inst['fixed_rate']:.2%} | "
            f"tenor={inst['tenor_years']}Y | "
            f"model={model_name} [{lib_status}]"
        )
    if unsupported:
        unsupported_ids = [i["id"] for i in unsupported]
        print(f"\nNote: {len(unsupported)} instrument(s) have no known model type "
              f"(will be skipped): {unsupported_ids}")
    if needs_build:
        build_ids = [i["id"] for i in needs_build]
        print(f"\nNote: {len(needs_build)} instrument(s) require the Builder agent "
              f"to generate new model code: {build_ids}")

    irs_count = sum(1 for i in supported if i.get("type", "").upper() in _PRICEABLE_TYPES)
    print(f"\nWill price {irs_count} IRS instrument(s) in this run. "
          f"Non-IRS models will be built but not priced (prototype limitation).")
    print("Proceed? (yes/no): ", end="", flush=True)

    answer = input().strip().lower()
    request.user_confirmed = answer in ("yes", "y")
    if not request.user_confirmed:
        _fail(request, "User aborted at confirmation step.")
        return request

    request.skipped_instruments = unsupported
    request.instruments = supported

    # ------------------------------------------------------------------
    # Phase 3: Check library + run Builder for missing models
    # ------------------------------------------------------------------
    missing = _check_library_for_request(request)

    if missing:
        _emit_handoff(
            request, "orchestrator", "builder",
            RequestState.AWAITING_USER_CONFIRMATION, RequestState.CHECKING_LIBRARY,
            f"Checking library: {len(missing)} model(s) missing — "
            f"{[m for _, m, _ in missing]}",
        )

        for instrument_id, model_name, instrument_type in missing:
            build_ok = _run_builder(request, instrument_id, model_name, instrument_type, model)
            if not build_ok:
                # Move instrument out of the active list; it can't be priced
                failed_inst = next(
                    (i for i in request.instruments if i["id"] == instrument_id), None
                )
                if failed_inst:
                    request.instruments.remove(failed_inst)
                    request.skipped_instruments.append(failed_inst)
                logger.warning(
                    "Builder failed for %s (%s) — instrument skipped", instrument_id, model_name
                )

        _emit_handoff(
            request, "builder", "orchestrator",
            RequestState.BUILDING_MODELS, RequestState.PRICING,
            f"Builder phase complete. "
            f"Built: {[j['model_name'] for j in request.build_jobs if j['status'] == 'approved']}. "
            f"Failed: {[j['model_name'] for j in request.build_jobs if j['status'] == 'failed']}.",
        )
    else:
        _emit_handoff(
            request, "orchestrator", "orchestrator",
            RequestState.AWAITING_USER_CONFIRMATION, RequestState.PRICING,
            "Library check complete — all required models already present.",
        )
        logger.info("All required models found in library. Skipping Builder.")

    # ------------------------------------------------------------------
    # Phase 4: Price (IRS instruments only in this prototype)
    # ------------------------------------------------------------------
    # Filter to only the instrument types the Pricer can handle.
    priceable = [i for i in request.instruments if i.get("type", "").upper() in _PRICEABLE_TYPES]
    not_yet_priceable = [i for i in request.instruments if i.get("type", "").upper() not in _PRICEABLE_TYPES]

    if not_yet_priceable:
        ntp_ids = [i["id"] for i in not_yet_priceable]
        logger.info(
            "Skipping %d instrument(s) at pricer — model built but no pricer tool yet: %s",
            len(not_yet_priceable), ntp_ids,
        )
        request.skipped_instruments.extend(not_yet_priceable)

    request.instruments = priceable
    pricer_result = _run_pricer(request, model)
    if pricer_result["error"] and not request.pricing_results:
        _fail(request, f"Pricer failed: {pricer_result['final_message']}")
        return request

    # ------------------------------------------------------------------
    # Phase 5: Report
    # ------------------------------------------------------------------
    reporter_result = _run_reporter(request, excel_output, pdf_output, model)

    # ------------------------------------------------------------------
    # Done
    # ------------------------------------------------------------------
    request.state = RequestState.COMPLETE
    request.updated_at = datetime.now()
    logger.info("Complete. Request %s | outputs=%s", request.id, request.output_files)
    return request


# ---------------------------------------------------------------------------
# Library check + builder dispatch
# ---------------------------------------------------------------------------

def _check_library_for_request(
    request: PricingRequest,
) -> list[tuple[str, str, str]]:
    """Return (instrument_id, model_name, instrument_type) for each missing model.

    Only instruments currently in request.instruments are checked. Models that
    are already in the library (built-in or generated) are skipped.

    Args:
        request: Live PricingRequest with instruments and proposed_models populated.

    Returns:
        List of (instrument_id, model_name, instrument_type) tuples that need building.
        Models are de-duped: if two instruments share a model, the model is built once.
    """
    seen_models: set[str] = set()
    missing: list[tuple[str, str, str]] = []

    for inst in request.instruments:
        iid = inst["id"]
        model_name = request.proposed_models.get(iid)
        if not model_name:
            continue
        if model_name in seen_models:
            continue
        seen_models.add(model_name)

        if check_library(model_name):
            logger.info("Library check: %s (%s) — found in library", iid, model_name)
        else:
            logger.info("Library check: %s (%s) — NOT found, queuing builder", iid, model_name)
            missing.append((iid, model_name, inst.get("type", "UNKNOWN")))

    return missing


def _run_builder(
    request: PricingRequest,
    instrument_id: str,
    model_name: str,
    instrument_type: str,
    model: str,
) -> bool:
    """Instantiate BuilderAgent and run the full generate→test→review→save workflow.

    Logs a build_job entry on request regardless of outcome.

    Args:
        request: Live PricingRequest (mutated in place).
        instrument_id: ID of the first instrument that triggered this build.
        model_name: Model to build (e.g. "black_scholes_equity").
        instrument_type: Instrument type string (e.g. "EQUITY_OPTION").
        model: Ollama model name for the builder's LLM calls.

    Returns:
        True if the model was successfully built and saved; False otherwise.
    """
    _emit_handoff(
        request, "orchestrator", "builder",
        RequestState.CHECKING_LIBRARY, RequestState.BUILDING_MODELS,
        f"Building model '{model_name}' for {instrument_id} ({instrument_type})",
    )

    builder = BuilderAgent(model=model)
    result = builder.run_build(
        model_name=model_name,
        instrument_type=instrument_type,
        description=f"Pricing model for {instrument_type} instrument {instrument_id}.",
    )

    success = result.get("success", False)
    job_record = {
        "instrument_id": instrument_id,
        "model_name": model_name,
        "status": "approved" if success else "failed",
        "review_id": result.get("review_id", ""),
        "file_path": result.get("file_path", ""),
        "error": result.get("error", ""),
        "built_at": datetime.now().isoformat(),
    }
    request.build_jobs.append(job_record)

    summary = (
        f"Built and approved '{model_name}' → {result.get('file_path', '')}"
        if success
        else f"Build FAILED for '{model_name}': {result.get('error', 'unknown error')}"
    )
    _emit_handoff(
        request, "builder", "orchestrator",
        RequestState.BUILDING_MODELS, RequestState.AWAITING_REVIEW if success else RequestState.BUILDING_MODELS,
        summary,
    )
    return success


# ---------------------------------------------------------------------------
# Phase helpers
# ---------------------------------------------------------------------------

def _run_parser(request: PricingRequest, file_path: str, model: str) -> dict:
    _emit_handoff(request, "orchestrator", "parser",
                  RequestState.FILE_UPLOADED, RequestState.PARSING,
                  f"Parsing file: {file_path}")

    parser = ParserAgent(model=model)
    result = parser.run_parsing(file_path)
    merge_tokens(request, "parser", result["token_usage"])

    request.instruments = result["results"].get("instruments", [])
    request.market_data = result["results"].get("market_data", {})
    request.proposed_models = result["results"].get("proposed_models", {})

    _emit_handoff(request, "parser", "orchestrator",
                  RequestState.PARSING, RequestState.AWAITING_USER_CONFIRMATION,
                  f"Returned {len(request.instruments)} instruments, "
                  f"{len(request.market_data)} market data points",
                  result["token_usage"])
    return result


def _run_pricer(request: PricingRequest, model: str) -> dict:
    state_before = request.state
    _emit_handoff(request, "orchestrator", "pricer",
                  state_before, RequestState.PRICING,
                  f"Pricing {len(request.instruments)} instruments")

    pricer = PricerAgent(model=model)
    result = pricer.run_pricing(request.instruments, request.market_data)
    merge_tokens(request, "pricer", result["token_usage"])

    request.pricing_results = result["results"].get("pricing_results", {})
    request.greeks = result["results"].get("greeks", {})
    request.validation_log = result["results"].get("validation_log", {})
    request.curve = result["results"].get("curve")

    warnings_summary = {iid: w for iid, w in request.validation_log.items() if w}
    summary = (
        f"Priced {len(request.pricing_results)} instruments. "
        f"Warnings: {warnings_summary if warnings_summary else 'none'}"
    )
    _emit_handoff(request, "pricer", "orchestrator",
                  RequestState.PRICING, RequestState.BUILDING_REPORT,
                  summary, result["token_usage"])
    return result


def _run_reporter(request: PricingRequest, excel_output: str, pdf_output: str, model: str) -> dict:
    _emit_handoff(request, "orchestrator", "reporter",
                  RequestState.BUILDING_REPORT, RequestState.BUILDING_REPORT,
                  "Sending completed pricing results for report generation")

    reporter = ReporterAgent(model=model)
    result = reporter.run_reporting(
        instruments=request.instruments,
        pricing_results=request.pricing_results,
        greeks=request.greeks,
        validation_log=request.validation_log,
        curve=request.curve,
        skipped_instruments=request.skipped_instruments,
    )
    merge_tokens(request, "reporter", result["token_usage"])

    request.output_files = result["results"].get("output_files", {})

    _emit_handoff(request, "reporter", "orchestrator",
                  RequestState.BUILDING_REPORT, RequestState.COMPLETE,
                  f"Generated files: {list(request.output_files.values())}",
                  result["token_usage"])
    return result


def _emit_handoff(
    request: PricingRequest,
    from_agent: str,
    to_agent: str,
    state_before: RequestState,
    state_after: RequestState,
    summary: str,
    token_usage: dict | None = None,
) -> None:
    record = HandoffRecord(
        timestamp=datetime.now(),
        from_agent=from_agent,
        to_agent=to_agent,
        state_before=state_before,
        state_after=state_after,
        payload_summary=summary,
    )
    request.handoff_log.append(record)
    request.state = state_after
    request.updated_at = datetime.now()
    log_handoff(record, token_usage)


def _fail(request: PricingRequest, reason: str) -> None:
    request.state = RequestState.FAILED
    request.updated_at = datetime.now()
    logger.error("Request %s FAILED: %s", request.id, reason)
    print(f"\nERROR: {reason}")
